"""CLI commands for creating, inspecting, and closing Fabric notebook sessions."""

from __future__ import annotations

from typing import Annotated

from cyclopts import App, Parameter

from fabric_notebook.cli.errors import CLIError
from fabric_notebook.cli.shared import open_runtime, print_table, resolve_cli_notebook
from fabric_notebook.notebooks import SourceFormat  # noqa: TC001
from fabric_notebook.runtime.fabric_kernel_manager import open_session_kernel_client
from fabric_notebook.runtime.session_manager import (
    close_sessions_for_notebook,
    get_session_for_notebook,
    list_workspace_sessions,
    start_or_reuse_session,
)

session_app = App(name="session", help="Manage Fabric sessions for local notebooks.")


@session_app.command(name="start", help="Create or reuse the Fabric session for a local notebook.")
async def session_start(
    notebook_path: Annotated[
        str,
        Parameter(help="Path to a local Fabric notebook artifact or notebook source file."),
    ],
    /,
    *,
    source_format: Annotated[
        SourceFormat | None,
        Parameter(help="Force the source format when both notebook-content.ipynb and notebook-content.py exist."),
    ] = None,
    wait: Annotated[
        bool,
        Parameter(help="Wait for full execution readiness; use --no-wait for a cheaper kernel-ready check."),
    ] = True,
) -> None:
    """Create or reuse the Fabric session for a local notebook.

    Args:
        notebook_path: Local notebook path or notebook artifact directory.
        source_format: Optional source-format override when both Fabric source
            variants exist locally.
        wait: Whether to wait for full execution readiness instead of only
            kernel readiness.
    """
    notebook = resolve_cli_notebook(notebook_path=notebook_path, source_format=source_format)
    async with open_runtime(command_name="Session") as context:
        session = await start_or_reuse_session(
            notebook=notebook,
            workspace=context.workspace,
            fabric_api=context.fabric_api,
        )
        async with open_session_kernel_client(session=session, fabric_api=context.fabric_api) as client:
            if wait:
                await client.wait_for_execution_ready()
            else:
                await client.wait_for_kernel_ready()
        print(
            f"Connected session for '{session.local_source_path or notebook.source_path}' "
            f"(session_id={session.session_id}, kernel_id={session.kernel_id})"
        )


@session_app.command(name="status", help="Show the active Fabric session mapped to a local notebook.")
async def session_status(
    notebook_path: Annotated[
        str,
        Parameter(help="Path to a local Fabric notebook artifact or notebook source file."),
    ],
    /,
    *,
    source_format: Annotated[
        SourceFormat | None,
        Parameter(help="Force the source format when both notebook-content.ipynb and notebook-content.py exist."),
    ] = None,
) -> None:
    """Show the active Fabric session mapped to a local notebook path.

    Args:
        notebook_path: Local notebook path or notebook artifact directory.
        source_format: Optional source-format override when both Fabric source
            variants exist locally.
    """
    notebook = resolve_cli_notebook(notebook_path=notebook_path, source_format=source_format)
    async with open_runtime(command_name="Session") as context:
        session = await get_session_for_notebook(
            notebook=notebook,
            workspace=context.workspace,
            fabric_api=context.fabric_api,
        )
        if session is None:
            raise CLIError(f"No active session for '{notebook.source_path}'")
        print(
            f"Session running for '{session.local_source_path or notebook.source_path}' "
            f"(session_id={session.session_id}, kernel_id={session.kernel_id}, execution_state={session.execution_state})"
        )


@session_app.command(name="close", help="Close all active Fabric sessions for a local notebook.")
async def session_close(
    notebook_path: Annotated[
        str,
        Parameter(help="Path to a local Fabric notebook artifact or notebook source file."),
    ],
    /,
    *,
    source_format: Annotated[
        SourceFormat | None,
        Parameter(help="Force the source format when both notebook-content.ipynb and notebook-content.py exist."),
    ] = None,
) -> None:
    """Close all active Fabric sessions associated with a local notebook path.

    Args:
        notebook_path: Local notebook path or notebook artifact directory.
        source_format: Optional source-format override when both Fabric source
            variants exist locally.
    """
    notebook = resolve_cli_notebook(notebook_path=notebook_path, source_format=source_format)
    async with open_runtime(command_name="Session") as context:
        sessions = await close_sessions_for_notebook(
            notebook=notebook,
            workspace=context.workspace,
            fabric_api=context.fabric_api,
        )
        if not sessions:
            print(f"No active sessions for '{notebook.source_path}'")
            return
        session_ids = ", ".join(session.session_id for session in sessions)
        print(f"Closed {len(sessions)} session(s) for '{notebook.source_path}' (session_ids={session_ids})")


@session_app.command(name="list", help="List notebook sessions visible in the configured workspace.")
async def session_list() -> None:
    """List Fabric notebook sessions visible in the configured workspace."""
    async with open_runtime(command_name="Session") as context:
        sessions = await list_workspace_sessions(
            workspace_root=context.workspace_root,
            workspace=context.workspace,
            fabric_api=context.fabric_api,
        )
        rows = [("session_id", "kernel_id", "notebook", "path")]
        rows.extend(
            (
                session.session_id,
                session.kernel_id,
                session.artifact_display_name,
                str(session.local_source_path) if session.local_source_path is not None else "",
            )
            for session in sessions
        )
        print_table(rows)
