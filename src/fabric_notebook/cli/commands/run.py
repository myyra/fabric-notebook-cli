"""CLI command for executing local notebooks against Fabric sessions."""

from __future__ import annotations

from typing import Annotated

from cyclopts import Parameter

from fabric_notebook.cli.errors import CLIError
from fabric_notebook.cli.shared import open_runtime, resolve_cli_notebook
from fabric_notebook.notebooks import NotebookCellKind, SourceFormat
from fabric_notebook.notebooks.cell_selection import CellSelectionError, parse_cell_index
from fabric_notebook.runtime.execution import (
    ErrorCellOutput,
    NotebookExecutionError,
    RichCellOutput,
    StreamCellOutput,
    execute_notebook,
)
from fabric_notebook.runtime.fabric_kernel_manager import open_session_kernel_client
from fabric_notebook.runtime.session_manager import start_or_reuse_session


def _raise_selection_error(message: str) -> tuple[int, ...]:
    raise ValueError(message)


def _print_execution_output(output: StreamCellOutput | RichCellOutput | ErrorCellOutput) -> None:
    """Print one normalized notebook cell output to stdout."""
    if isinstance(output, StreamCellOutput):
        print(output.text, end="")
        return
    if isinstance(output, RichCellOutput):
        print(output.text_plain)
        return
    for line in output.traceback:
        print(line)


async def run_command(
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
    cell_index: Annotated[
        str | None,
        Parameter(
            name="--index",
            help="Cell selector: `3`, `1,4,7`, or `2..5`.",
        ),
    ] = None,
) -> None:
    """Execute notebook cells against a ready Fabric runtime session.

    Args:
        notebook_path: Local notebook path or notebook artifact directory.
        source_format: Optional source-format override when both Fabric source
            variants exist locally.
        cell_index: Optional selector string for one or more cell indexes.
    """
    notebook = resolve_cli_notebook(notebook_path=notebook_path, source_format=source_format)
    try:
        if cell_index is None:
            execution_indexes = tuple(
                cell.index
                for cell in notebook.cells
                if cell.kind in {NotebookCellKind.CODE, NotebookCellKind.PARAMETERS}
            )
            if not execution_indexes:
                execution_indexes = _raise_selection_error("Notebook has no executable cells")
        else:
            selection = parse_cell_index(cell_index, max_index=len(notebook.cells) - 1)
            execution_indexes = tuple(selection.indexes)
            for index in execution_indexes:
                if notebook.cells[index].kind not in {NotebookCellKind.CODE, NotebookCellKind.PARAMETERS}:
                    _raise_selection_error(f"Cell {index} is not executable")
    except (CellSelectionError, ValueError) as exc:
        raise CLIError(f"Invalid value for --index: {exc}") from exc

    async with open_runtime(command_name="Run") as context:
        session = await start_or_reuse_session(
            notebook=notebook,
            workspace=context.workspace,
            fabric_api=context.fabric_api,
        )
        async with open_session_kernel_client(session=session, fabric_api=context.fabric_api) as client:
            await client.wait_for_execution_ready()
            try:
                result = await execute_notebook(
                    notebook=notebook,
                    selected_indexes=execution_indexes,
                    kernel_client=client,
                    emit_output=_print_execution_output,
                )
            except NotebookExecutionError as exc:
                raise CLIError(f"Run failed: {exc}") from exc
        if result.failed_cell_index is not None:
            raise CLIError(f"Execution failed at cell {result.failed_cell_index}")
        print(
            f"Executed {len(result.executed_cell_indexes)} cell(s) for '{notebook.source_path}' "
            f"(session_id={session.session_id})"
        )
