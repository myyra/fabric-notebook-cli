"""Shared CLI plumbing for notebook resolution, runtime bootstrap, and output."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import aiohttp
import httpx

from fabric_notebook.auth.aad_auth import AADAuthError, acquire_aad_token
from fabric_notebook.auth.environment import resolve_auth_profile
from fabric_notebook.cli.config import DEFAULT_CONFIG_PATH, ConfigError, load_config, load_workspace_root
from fabric_notebook.cli.errors import CLIError
from fabric_notebook.fabric.fabric_api import FabricAPI, FabricAPIError, TokenExchangeError
from fabric_notebook.notebooks import ResolvedNotebook, SourceFormat, resolve_notebook_path
from fabric_notebook.runtime.execution import NotebookExecutionError
from fabric_notebook.runtime.session_manager import NotebookSessionError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Sequence

    from fabric_notebook.fabric.state import WorkspaceContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RuntimeContext:
    """Resolved CLI runtime dependencies for one command invocation."""

    workspace_root: Path
    fabric_api: FabricAPI
    workspace: WorkspaceContext


def configure_logging(*, debug: bool) -> None:
    """Enables verbose CLI logging when requested by the user."""
    if not debug:
        return
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(levelname)s %(name)s: %(message)s",
        force=True,
    )


def runtime_environment_value() -> str | None:
    """Returns the optional Fabric environment override from `ENV`."""
    return os.getenv("ENV")


def runtime_aad_token() -> str:
    """Returns the `AAD` environment token without an optional `Bearer ` prefix."""
    raw = os.getenv("AAD", "")
    if raw.lower().startswith("bearer "):
        return raw[7:]
    return raw


def resolve_cli_notebook(*, notebook_path: str, source_format: SourceFormat | None) -> ResolvedNotebook:
    """Resolves one CLI notebook argument using the configured workspace root."""
    return resolve_notebook_path(
        notebook_path=notebook_path,
        repository_root=load_workspace_root(Path.cwd().resolve()),
        source_format=source_format,
    )


@asynccontextmanager
async def open_runtime(*, command_name: str) -> AsyncGenerator[RuntimeContext]:
    """Builds the shared runtime context used by execution-oriented commands."""
    repository_root = Path.cwd().resolve()
    config_path = repository_root / DEFAULT_CONFIG_PATH
    try:
        config = load_config(config_path)
        workspace_root = load_workspace_root(repository_root)
    except ConfigError as exc:
        raise CLIError(f"{command_name} failed: {exc}") from exc

    aad_token = runtime_aad_token()
    env_value = runtime_environment_value()
    if not aad_token:
        try:
            aad_token = acquire_aad_token(env_value=env_value, interactive=False)
        except AADAuthError as exc:
            logger.debug("AAD acquisition error: %s", exc)
            raise CLIError(
                f"{command_name} failed: no AAD token found. "
                "Run `fabric-notebook auth login` or set the `AAD` environment variable."
            ) from exc

    auth_profile = resolve_auth_profile(env_value)
    async with (
        httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as http_client,
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60.0)) as ws_client,
    ):
        fabric_api = FabricAPI(
            aad_token=aad_token,
            auth_profile=auth_profile,
            http_client=http_client,
            ws_client=ws_client,
        )
        try:
            workspace = await fabric_api.resolve_workspace_by_name(config.workspace_name)
            yield RuntimeContext(
                workspace_root=workspace_root,
                fabric_api=fabric_api,
                workspace=workspace,
            )
        except (NotebookSessionError, TokenExchangeError, FabricAPIError, NotebookExecutionError) as exc:
            raise CLIError(f"{command_name} failed: {exc}") from exc


def print_table(rows: Sequence[tuple[str, ...]]) -> None:
    """Prints a simple aligned text table with a separator after the header row."""
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    for row_index, row in enumerate(rows):
        print("  ".join(value.ljust(widths[index]) for index, value in enumerate(row)).rstrip())
        if row_index == 0 and len(rows) > 1:
            print("  ".join("-" * width for width in widths))
