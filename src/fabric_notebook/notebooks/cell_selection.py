"""Cell-selector parsing for CLI notebook execution and inspection commands."""

from __future__ import annotations

from dataclasses import dataclass


class CellSelectionError(ValueError):
    """Raised when a cell selector is invalid."""


@dataclass(frozen=True, slots=True)
class CellSelection:
    """Normalized set of selected cell indexes in ascending order."""

    indexes: tuple[int, ...]


def parse_cell_index(value: str, *, max_index: int) -> CellSelection:
    """Parses the CLI cell-selector grammar into normalized cell indexes.

    Supported forms are single indexes, comma-separated indexes, and inclusive
    `start..end` ranges. Duplicates are removed so later execution logic can
    treat the result as a stable ordered set.

    Args:
        value: Raw selector string from the CLI.
        max_index: Highest valid cell index in the notebook.

    Returns:
        The normalized selected indexes.

    Raises:
        CellSelectionError: If the selector is empty, malformed, descending, or
            references an index outside the notebook.
    """
    text = value
    if not text:
        raise CellSelectionError("Cell selector must be non-empty")

    indexes: set[int] = set()
    for chunk in text.split(","):
        part = chunk
        if not part:
            raise CellSelectionError(f"Invalid cell selector '{value}'")
        if ".." in part:
            start_text, end_text = part.split("..", 1)
            start = _parse_single_index(start_text, max_index=max_index)
            end = _parse_single_index(end_text, max_index=max_index)
            if end < start:
                raise CellSelectionError(f"Invalid descending range '{part}'")
            indexes.update(range(start, end + 1))
            continue
        indexes.add(_parse_single_index(part, max_index=max_index))

    return CellSelection(indexes=tuple(sorted(indexes)))


def _parse_single_index(value: str, *, max_index: int) -> int:
    """Parses one decimal cell index and checks it against notebook bounds."""
    text = value
    if not text.isdigit():
        raise CellSelectionError(f"Invalid cell index '{value}'")
    index = int(text)
    if index < 0 or index > max_index:
        raise CellSelectionError(f"Cell index {index} is out of range 0..{max_index}")
    return index


__all__ = ["CellSelection", "CellSelectionError", "parse_cell_index"]
