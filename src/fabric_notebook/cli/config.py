"""CLI configuration loading for workspace-scoped command execution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

import yaml
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

if TYPE_CHECKING:
    from pathlib import Path


class ConfigError(ValueError):
    """Raised when .fabric-notebook.yml is missing or invalid."""


@dataclass(frozen=True, slots=True)
class NotebookConfig:
    """CLI configuration loaded from `.fabric-notebook.yml`."""

    workspace_name: str
    workspace_dir: str | None = None


type NonEmptyString = Annotated[str, StringConstraints(min_length=1)]


class _NotebookConfigModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    workspace_name: NonEmptyString
    workspace_dir: NonEmptyString | None = None


DEFAULT_CONFIG_PATH = ".fabric-notebook.yml"


def load_config(path: Path) -> NotebookConfig:
    """Loads and validates the CLI config file from disk.

    The config schema is intentionally narrow: only the workspace name needed
    to bind CLI commands to one Fabric workspace is accepted here.
    """
    if not path.exists():
        raise ConfigError(f"Config file not found: {path}")

    raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("Config root must be a YAML mapping")
    try:
        parsed = _NotebookConfigModel.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(str(exc)) from exc
    return NotebookConfig(workspace_name=parsed.workspace_name, workspace_dir=parsed.workspace_dir)


def resolve_workspace_root(*, repository_root: Path, config: NotebookConfig) -> Path:
    """Resolves and validates the local workspace root used for notebook discovery."""
    resolved_repository_root = repository_root.resolve()
    if config.workspace_dir is None:
        return resolved_repository_root

    workspace_root = (resolved_repository_root / config.workspace_dir).resolve()
    try:
        workspace_root.relative_to(resolved_repository_root)
    except ValueError as exc:
        raise ConfigError(
            f"workspace_dir '{config.workspace_dir}' resolves outside the repository root '{resolved_repository_root}'"
        ) from exc
    if not workspace_root.exists():
        raise ConfigError(f"workspace_dir '{config.workspace_dir}' does not exist under '{resolved_repository_root}'")
    if not workspace_root.is_dir():
        raise ConfigError(f"workspace_dir '{config.workspace_dir}' is not a directory")
    return workspace_root


def load_workspace_root(repository_root: Path) -> Path:
    """Loads CLI config from one repository root and resolves its workspace root."""
    config = load_config(repository_root / DEFAULT_CONFIG_PATH)
    return resolve_workspace_root(repository_root=repository_root, config=config)
