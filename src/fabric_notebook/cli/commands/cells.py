"""CLI commands for inspecting cells from local notebook sources."""

from __future__ import annotations

from typing import Annotated

from cyclopts import App, Group, Parameter, validators

from fabric_notebook.cli.errors import CLIError
from fabric_notebook.cli.shared import print_table, resolve_cli_notebook
from fabric_notebook.notebooks import SourceFormat  # noqa: TC001
from fabric_notebook.notebooks.cell_selection import CellSelectionError, parse_cell_index

selector_group = Group(
    "Cell Selector",
    help="Pass at most one selector.",
    validator=validators.MutuallyExclusive(),
)

cells_app = App(name="cells", help="Inspect cells from a local notebook file.")


def _raise_cell_value_error(message: str) -> str:
    raise ValueError(message)


@cells_app.command(name="show", help="List notebook cells or print one selected cell.")
def cells_show(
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
        Parameter(name="--index", help="Zero-based cell index.", group=selector_group),
    ] = None,
    cell_id: Annotated[
        str | None,
        Parameter(name="--id", help="Cell id from the source notebook.", group=selector_group),
    ] = None,
) -> None:
    """Print a cell preview table or the exact source for a selected cell.

    Without a selector, this uses the parsed notebook model to render a compact
    per-cell summary. With `--index` or `--id`, it resolves one cell and emits
    the original source text unchanged.

    Args:
        notebook_path: Local notebook path or notebook artifact directory.
        source_format: Optional source-format override when both Fabric source
            variants exist locally.
        cell_index: Zero-based selector for a single cell.
        cell_id: Source cell identifier for a single cell.
    """
    notebook = resolve_cli_notebook(notebook_path=notebook_path, source_format=source_format)
    if cell_index is None and cell_id is None:
        rows = [("index", "id", "kind", "contents")]
        rows.extend((str(cell.index), cell.cell_id or "", cell.kind, cell.preview) for cell in notebook.cells)
        print_table(rows)
        return
    try:
        if cell_index is not None:
            selection = parse_cell_index(cell_index, max_index=len(notebook.cells) - 1)
            if len(selection.indexes) != 1:
                _raise_cell_value_error("`cells show --index` must select exactly one cell")
            cell = notebook.cells[selection.indexes[0]]
        else:
            assert cell_id is not None
            matches = [cell for cell in notebook.cells if cell.cell_id == cell_id]
            if not matches:
                _raise_cell_value_error(f"Notebook does not contain cell id '{cell_id}'")
            if len(matches) > 1:
                _raise_cell_value_error(f"Notebook contains multiple cells with id '{cell_id}'")
            cell = matches[0]
    except CellSelectionError as exc:
        raise CLIError(f"Invalid value for --index: {exc}") from exc
    except ValueError as exc:
        param_name = "--index" if cell_index is not None else "--id"
        raise CLIError(f"Invalid value for {param_name}: {exc}") from exc
    print(cell.source)
