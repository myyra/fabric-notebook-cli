from __future__ import annotations

import pytest

from fabric_notebook.notebooks.cell_selection import CellSelectionError, parse_cell_index


def test_parse_single_index() -> None:
    selection = parse_cell_index("2", max_index=6)
    assert selection.indexes == (2,)


def test_parse_range() -> None:
    selection = parse_cell_index("2..4", max_index=6)
    assert selection.indexes == (2, 3, 4)


def test_parse_list_and_range_deduplicates() -> None:
    selection = parse_cell_index("2,4..6,2", max_index=6)
    assert selection.indexes == (2, 4, 5, 6)


def test_parse_index_rejects_descending_range() -> None:
    with pytest.raises(CellSelectionError, match="descending range"):
        parse_cell_index("4..2", max_index=6)


def test_parse_index_rejects_out_of_range() -> None:
    with pytest.raises(CellSelectionError, match="out of range"):
        parse_cell_index("7", max_index=6)
