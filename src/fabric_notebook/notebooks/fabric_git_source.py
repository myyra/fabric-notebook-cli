"""Parser for Fabric's Git-exported `notebook-content.py` source format."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import nbformat
from nbformat import NotebookNode

from fabric_notebook.fabric.json_types import JsonObject, JsonValue, is_json_array, is_json_object

_METADATA_MARKER = "# METADATA ********************"
_CELL_MARKER = "# CELL ********************"
_PARAMETERS_CELL_MARKER = "# PARAMETERS CELL ********************"
_MARKDOWN_MARKER = "# MARKDOWN ********************"
_META_PREFIX = "# META"
_DEFAULT_KERNEL_NAME = "synapse_pyspark"


class FabricGitSourceError(ValueError):
    """Raised when Fabric notebook source cannot be parsed."""


@dataclass(frozen=True)
class _Section:
    """One marker-delimited section from Fabric's `notebook-content.py` format."""

    kind: str
    lines: tuple[str, ...]


def read(path: str | Path) -> NotebookNode:
    """Loads and parses a Fabric `notebook-content.py` file from disk."""
    source_path = Path(path)
    return reads(source_path.read_text(encoding="utf-8"), source_name=str(source_path))


def reads(text: str, *, source_name: str = "<memory>") -> NotebookNode:
    """Parses Fabric's Git-backed notebook source into a v4 notebook model.

    The parser preserves the source-format conventions observed in Fabric's
    exported `notebook-content.py` files, including notebook-level metadata,
    per-cell metadata blocks, markdown markers, and the parameters-cell marker.
    """
    sections = _split_sections(text)
    notebook_metadata: JsonObject = {}
    pending_cell_metadata: JsonObject = {}
    cells: list[NotebookNode] = []
    previous_kind: str | None = None

    for section in sections:
        if section.kind == "metadata":
            metadata = _parse_metadata_block(section.lines, source_name=source_name)
            _apply_metadata_section(
                metadata=metadata,
                cells=cells,
                previous_kind=previous_kind,
                pending_cell_metadata=pending_cell_metadata,
                notebook_metadata=notebook_metadata,
            )
            previous_kind = "metadata"
            continue

        cell, cell_kind = _build_cell_from_section(
            section=section, metadata=pending_cell_metadata, source_name=source_name
        )
        pending_cell_metadata = {}
        cells.append(cell)
        previous_kind = cell_kind

    kernel_name = _extract_kernel_name(notebook_metadata)
    notebook = nbformat.v4.new_notebook(
        cells=cells,
        metadata={
            "kernelspec": {
                "name": kernel_name,
                "display_name": kernel_name,
                "language": "python",
            },
            "language_info": {
                "name": "python",
            },
            "fabric": notebook_metadata,
        },
    )
    nbformat.validate(notebook)
    return notebook


def _split_sections(text: str) -> list[_Section]:
    """Splits the source file into marker-delimited logical sections."""
    sections: list[_Section] = []
    current_kind: str | None = None
    current_lines: list[str] = []

    for line in text.splitlines():
        marker_kind = _marker_kind(line)
        if marker_kind is None:
            if current_kind is not None:
                current_lines.append(line)
            continue

        if current_kind is not None:
            sections.append(_Section(kind=current_kind, lines=tuple(current_lines)))
        current_kind = marker_kind
        current_lines = []

    if current_kind is not None:
        sections.append(_Section(kind=current_kind, lines=tuple(current_lines)))

    return sections


def _marker_kind(line: str) -> str | None:
    """Recognizes the supported Fabric section markers."""
    marker = line.strip()
    if marker == _METADATA_MARKER:
        return "metadata"
    if marker == _CELL_MARKER:
        return "cell"
    if marker == _PARAMETERS_CELL_MARKER:
        return "parameters_cell"
    if marker == _MARKDOWN_MARKER:
        return "markdown"
    return None


def _parse_metadata_block(lines: tuple[str, ...], *, source_name: str) -> JsonObject:
    """Parses one `# META` block into a JSON object."""
    json_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith(_META_PREFIX):
            continue
        payload = stripped[len(_META_PREFIX) :]
        payload = payload.removeprefix(" ")
        if payload:
            json_lines.append(payload)

    if not json_lines:
        return {}

    raw_json = "\n".join(json_lines)
    try:
        value: object = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise FabricGitSourceError(f"Invalid META JSON in {source_name}: {exc}") from exc
    if not is_json_object(value):
        raise FabricGitSourceError(f"META block must decode to object in {source_name}")
    return value


def _normalize_code_source(lines: tuple[str, ...]) -> str:
    """Normalizes code-cell source while preserving internal line structure."""
    trimmed = _trim_blank_edges(lines)
    return "\n".join(trimmed)


def _normalize_markdown_source(lines: tuple[str, ...]) -> str:
    """Converts Fabric's comment-prefixed markdown block back to markdown text."""
    trimmed = _trim_blank_edges(lines)
    result: list[str] = []
    for line in trimmed:
        if line.startswith("# "):
            result.append(line[2:])
            continue
        if line.startswith("#\t"):
            result.append(line[2:])
            continue
        if line == "#":
            result.append("")
            continue
        if line.startswith("#"):
            result.append(line[1:])
            continue
        result.append(line)
    return "\n".join(_trim_blank_edges(tuple(result)))


def _trim_blank_edges(lines: tuple[str, ...]) -> tuple[str, ...]:
    """Removes leading and trailing blank lines without touching internal spacing."""
    start = 0
    end = len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _extract_kernel_name(notebook_metadata: JsonObject) -> str:
    """Reads the notebook kernel name from Fabric metadata or uses the default kernel."""
    kernel_info = notebook_metadata.get("kernel_info")
    if is_json_object(kernel_info):
        name = kernel_info.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return _DEFAULT_KERNEL_NAME


def _looks_like_notebook_metadata(metadata: JsonObject) -> bool:
    """Heuristically identifies metadata intended for the notebook rather than a cell."""
    return "kernel_info" in metadata or "dependencies" in metadata


def _apply_metadata_section(
    *,
    metadata: JsonObject,
    cells: list[NotebookNode],
    previous_kind: str | None,
    pending_cell_metadata: JsonObject,
    notebook_metadata: JsonObject,
) -> None:
    """Routes a parsed metadata block to the notebook, previous cell, or next cell.

    Fabric's source format does not label metadata blocks explicitly. Their
    destination depends on position: leading notebook metadata applies to the
    notebook, metadata after a cell applies backward to that cell, and metadata
    elsewhere is carried forward to the next cell.
    """
    if not cells and previous_kind is None:
        if _looks_like_notebook_metadata(metadata):
            notebook_metadata.clear()
            notebook_metadata.update(metadata)
        else:
            pending_cell_metadata.update(metadata)
        return

    if previous_kind in {"cell", "markdown"} and cells:
        cells[-1].metadata.update(metadata)
        return

    pending_cell_metadata.update(metadata)


def _build_cell_from_section(
    *,
    section: _Section,
    metadata: JsonObject,
    source_name: str,
) -> tuple[NotebookNode, str]:
    """Builds one notebook cell from a parsed section and pending metadata."""
    if section.kind in {"cell", "parameters_cell"}:
        return _build_code_cell(section=section, metadata=metadata), "cell"
    if section.kind == "markdown":
        source = _normalize_markdown_source(section.lines)
        return nbformat.v4.new_markdown_cell(source=source, metadata=metadata), "markdown"
    raise FabricGitSourceError(f"Unsupported section kind '{section.kind}' in {source_name}")


def _build_code_cell(*, section: _Section, metadata: JsonObject) -> NotebookNode:
    """Builds a code cell and applies Fabric parameters-cell annotations when needed."""
    source = _normalize_code_source(section.lines)
    cell_metadata = dict(metadata)
    if section.kind == "parameters_cell":
        tags_value = cell_metadata.get("tags")
        tags: list[JsonValue] = [tag for tag in tags_value if isinstance(tag, str)] if is_json_array(tags_value) else []
        if "parameters" not in tags:
            tags.append("parameters")
        cell_metadata["tags"] = tags

        fabric_metadata = cell_metadata.get("fabric")
        normalized_fabric_metadata = dict(fabric_metadata) if is_json_object(fabric_metadata) else {}
        normalized_fabric_metadata["source_cell_kind"] = "parameters"
        cell_metadata["fabric"] = normalized_fabric_metadata

    return nbformat.v4.new_code_cell(source=source, metadata=cell_metadata)
