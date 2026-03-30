"""Notebook execution and readiness helpers built on Fabric-backed Jupyter clients."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import nbformat
from jupyter_core.utils import ensure_async
from nbclient.client import NotebookClient
from nbclient.exceptions import CellExecutionError
from pydantic import BaseModel, ConfigDict, ValidationError

from fabric_notebook.fabric.json_types import JsonObject, is_json_object
from fabric_notebook.runtime.fabric_kernel_manager import FabricKernelClient, wait_for_shell_reply

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from nbformat import NotebookNode

    from fabric_notebook.notebooks import ResolvedNotebook


class NotebookExecutionError(RuntimeError):
    """Raised when notebook execution fails before a cell returns an error output."""


@dataclass(frozen=True, slots=True)
class CellExecutionResult:
    """Execution outcome for one requested cell."""

    cell_index: int
    status: str
    execution_count: int | None


@dataclass(frozen=True, slots=True)
class NotebookExecutionResult:
    """Aggregate execution summary returned after a run command completes."""

    executed_cell_indexes: tuple[int, ...]
    failed_cell_index: int | None
    cell_results: tuple[CellExecutionResult, ...]


@dataclass(frozen=True, slots=True)
class StreamCellOutput:
    """Normalized text written to a notebook stream output."""

    text: str


@dataclass(frozen=True, slots=True)
class RichCellOutput:
    """Normalized rich output reduced to plain text for CLI rendering."""

    text_plain: str


@dataclass(frozen=True, slots=True)
class ErrorCellOutput:
    """Normalized traceback lines from an error output."""

    traceback: tuple[str, ...]


class _KernelInfoContentModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    language_info: JsonObject


class _KernelInfoReplyModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: _KernelInfoContentModel


class _StreamOutputModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    output_type: str
    text: str


class _RichDataModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text_plain: str


class _RichOutputModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    output_type: str
    data: _RichDataModel


class _ErrorOutputModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    output_type: str
    traceback: tuple[str, ...]


async def execute_notebook(
    *,
    notebook: ResolvedNotebook,
    selected_indexes: Iterable[int],
    kernel_client: FabricKernelClient,
    emit_output: Callable[[StreamCellOutput | RichCellOutput | ErrorCellOutput], None] | None = None,
) -> NotebookExecutionResult:
    """Execute selected local notebook cells against an existing Fabric session.

    Args:
        notebook: Resolved local notebook to execute.
        selected_indexes: Cell indexes to execute in order.
        kernel_client: Ready Fabric kernel client that owns the already-open
            websocket channels used for execution.
        emit_output: Optional callback used to stream normalized cell outputs as
            soon as nbclient records them.

    Returns:
        Execution summary including per-cell status and the first failed cell,
        if any.

    Raises:
        NotebookExecutionError: If execution fails outside the normal cell-error
            path.
    """
    notebook_copy = nbformat.from_dict(notebook.notebook)
    client = NotebookClient(notebook_copy)
    client.reset_execution_trackers()
    client.kc = kernel_client
    client.kc.allow_stdin = False
    executed_indexes: list[int] = []
    cell_results: list[CellExecutionResult] = []
    failed_cell_index: int | None = None

    try:
        await _populate_language_info(client)
        for cell_index in selected_indexes:
            cell = notebook_copy.cells[cell_index]
            _require_code_cell(cell=cell, cell_index=cell_index)
            try:
                await client.async_execute_cell(
                    cell,
                    cell_index,
                    execution_count=client.code_cells_executed + 1,
                )
                status = "ok"
            except CellExecutionError:
                status = "error"
                failed_cell_index = cell_index
            executed_cell = notebook_copy.cells[cell_index]
            emit_cell_outputs(executed_cell, emit_output=emit_output)
            execution_count = executed_cell.get("execution_count")
            cell_results.append(
                CellExecutionResult(
                    cell_index=cell_index,
                    status=status,
                    execution_count=execution_count if isinstance(execution_count, int) else None,
                )
            )
            executed_indexes.append(cell_index)
            if failed_cell_index is not None:
                break
    except CellExecutionError as exc:
        raise NotebookExecutionError(str(exc)) from exc
    except Exception as exc:
        raise NotebookExecutionError(str(exc)) from exc

    return NotebookExecutionResult(
        executed_cell_indexes=tuple(executed_indexes),
        failed_cell_index=failed_cell_index,
        cell_results=tuple(cell_results),
    )


async def _populate_language_info(client: NotebookClient) -> None:
    """Fetches kernel language info so nbclient output metadata stays populated."""
    assert client.kc is not None
    msg_id = await ensure_async(client.kc.kernel_info())
    info_msg = await wait_for_shell_reply(client=cast("FabricKernelClient", client.kc), msg_id=msg_id)
    if info_msg is None:
        return
    client.nb.metadata["language_info"] = _parse_language_info(info_msg)


def emit_cell_outputs(
    cell: NotebookNode,
    *,
    emit_output: Callable[[StreamCellOutput | RichCellOutput | ErrorCellOutput], None] | None,
) -> None:
    """Streams normalized cell outputs in notebook order when a callback is provided."""
    if emit_output is None:
        return
    for output in cell.get("outputs", []):
        parsed_output = _parse_output(output)
        if parsed_output is None:
            continue
        emit_output(parsed_output)


def _parse_language_info(message: dict[str, object]) -> JsonObject:
    """Extracts validated `language_info` from a kernel info reply."""
    try:
        return _KernelInfoReplyModel.model_validate(message).content.language_info
    except ValidationError as exc:
        raise NotebookExecutionError(_language_info_error(exc)) from exc


def _parse_output(output: object) -> StreamCellOutput | RichCellOutput | ErrorCellOutput | None:
    """Converts supported notebook output models into printable runtime output."""
    if not is_json_object(output):
        return None
    output_type = output.get("output_type")
    if output_type == "stream":
        try:
            parsed = _StreamOutputModel.model_validate(output)
        except ValidationError:
            return None
        return StreamCellOutput(text=parsed.text)
    if output_type in {"display_data", "execute_result"}:
        normalized = dict(output)
        data = output.get("data")
        if not is_json_object(data):
            return None
        normalized["data"] = {"text_plain": data.get("text/plain")}
        try:
            parsed = _RichOutputModel.model_validate(normalized)
        except ValidationError:
            return None
        return RichCellOutput(text_plain=parsed.data.text_plain)
    if output_type == "error":
        try:
            parsed = _ErrorOutputModel.model_validate(output)
        except ValidationError:
            return None
        return ErrorCellOutput(traceback=parsed.traceback)
    return None


def _language_info_error(error: ValidationError) -> str:
    """Maps kernel-info validation failures to concise user-facing errors."""
    first_error = error.errors()[0]
    if first_error["loc"] == ("content",):
        return "Kernel info reply content was not a JSON object"
    if first_error["loc"] == ("content", "language_info"):
        return "Kernel info reply did not include language_info"
    return str(first_error["msg"])


def _require_code_cell(*, cell: NotebookNode, cell_index: int) -> None:
    """Rejects non-code cells in an explicit execution selection."""
    if cell.get("cell_type") != "code":
        raise NotebookExecutionError(f"Cell {cell_index} is not a code cell")


__all__ = [
    "ErrorCellOutput",
    "NotebookExecutionError",
    "NotebookExecutionResult",
    "RichCellOutput",
    "StreamCellOutput",
    "emit_cell_outputs",
    "execute_notebook",
]
