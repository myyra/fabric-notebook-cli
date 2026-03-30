"""Local notebook artifact discovery and source-path resolution helpers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, cast

import nbformat

from fabric_notebook.fabric.json_types import JsonObject, is_json_object
from fabric_notebook.notebooks.fabric_git_source import read as read_fabric_notebook_source
from fabric_notebook.notebooks.index import NotebookArtifact, build_notebook_artifact
from fabric_notebook.notebooks.platform_metadata import parse_platform_notebook_metadata

if TYPE_CHECKING:
    from nbformat import NotebookNode

_IPYNB_FILE_NAME = "notebook-content.ipynb"
_PY_FILE_NAME = "notebook-content.py"
_PLATFORM_FILE_NAME = ".platform"
_PREVIEW_LIMIT = 60


class NotebookResolutionError(ValueError):
    """Raised when a local notebook path cannot be resolved."""


class SourceFormat(StrEnum):
    """Supported local Fabric notebook source formats."""

    IPYNB = "ipynb"
    PY = "py"


class NotebookCellKind(StrEnum):
    """Cell kinds surfaced by local notebook inspection and execution helpers."""

    CODE = "code"
    MARKDOWN = "markdown"
    PARAMETERS = "parameters"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class NotebookCell:
    """Cell summary extracted from a resolved local notebook source."""

    index: int
    cell_id: str | None
    kind: NotebookCellKind
    source: str
    preview: str


@dataclass(frozen=True, slots=True)
class ResolvedNotebook:
    """Resolved local notebook source plus parsed cells and artifact identity."""

    artifact: NotebookArtifact
    source_path: Path
    source_format: SourceFormat
    notebook: NotebookNode
    cells: tuple[NotebookCell, ...]


def resolve_notebook_path(
    *,
    notebook_path: str,
    repository_root: Path,
    source_format: SourceFormat | None = None,
) -> ResolvedNotebook:
    """Resolves a user notebook path to one canonical local source file.

    Accepted inputs are a notebook artifact directory, `notebook-content.ipynb`,
    or `notebook-content.py`. Directory resolution prefers `.ipynb` when both
    source variants exist unless the caller explicitly overrides the format.

    Args:
        notebook_path: User-provided notebook path.
        repository_root: Repository root used for relative path resolution.
        source_format: Optional source-format override.

    Returns:
        The resolved notebook source and extracted cell summaries.

    Raises:
        NotebookResolutionError: If the path is outside a Fabric notebook
            artifact or the requested source variant cannot be resolved.
    """
    raw_path = Path(notebook_path).expanduser()
    candidate = raw_path if raw_path.is_absolute() else (repository_root / raw_path)
    candidate = candidate.resolve()
    artifact = _artifact_for_candidate(candidate)
    chosen_format, source_path = _select_source_path(
        artifact=artifact, candidate=candidate, source_format=source_format
    )
    notebook = _read_notebook(source_path=source_path, source_format=chosen_format)
    return ResolvedNotebook(
        artifact=artifact,
        source_path=source_path,
        source_format=chosen_format,
        notebook=notebook,
        cells=_extract_cells(notebook=notebook, source_format=chosen_format),
    )


def preferred_source_path(artifact: NotebookArtifact) -> Path | None:
    """Returns the preferred local source path, choosing `.ipynb` before `.py`."""
    if artifact.ipynb_path is not None:
        return artifact.ipynb_path
    return artifact.py_path


def _artifact_for_candidate(candidate: Path) -> NotebookArtifact:
    """Resolves a file or directory path to the enclosing notebook artifact."""
    artifact_dir = candidate if candidate.is_dir() else candidate.parent
    platform_path = artifact_dir / _PLATFORM_FILE_NAME
    artifact = _artifact_from_platform(platform_path)
    if artifact is None:
        raise NotebookResolutionError(f"Notebook path '{candidate}' is not inside a Fabric notebook artifact directory")
    return artifact


def _artifact_from_platform(platform_path: Path) -> NotebookArtifact | None:
    """Builds a notebook artifact from one `.platform` file when it describes a notebook."""
    if not platform_path.exists():
        return None
    try:
        parsed = parse_platform_notebook_metadata(platform_path)
    except ValueError as exc:
        raise NotebookResolutionError(str(exc)) from exc
    if parsed is None:
        return None

    return build_notebook_artifact(
        logical_id=parsed.logical_id,
        display_name=parsed.display_name,
        artifact_dir=parsed.artifact_dir,
        platform_path=parsed.platform_path,
        relative_dir=None,
    )


def _select_source_path(
    *,
    artifact: NotebookArtifact,
    candidate: Path,
    source_format: SourceFormat | None,
) -> tuple[SourceFormat, Path]:
    """Chooses the concrete local source file for a resolved artifact path.

    File candidates are accepted only when they point directly at the supported
    notebook source filenames. Directory candidates choose between available
    source variants, preferring `.ipynb` by default.
    """
    if candidate.is_file():
        if candidate.name == _IPYNB_FILE_NAME:
            return SourceFormat.IPYNB, candidate
        if candidate.name == _PY_FILE_NAME:
            return SourceFormat.PY, candidate
        raise NotebookResolutionError(f"Notebook file path must point to '{_IPYNB_FILE_NAME}' or '{_PY_FILE_NAME}'")

    available: dict[SourceFormat, Path] = {}
    if artifact.ipynb_path is not None:
        available[SourceFormat.IPYNB] = artifact.ipynb_path
    if artifact.py_path is not None:
        available[SourceFormat.PY] = artifact.py_path
    if not available:
        raise NotebookResolutionError(f"No '{_IPYNB_FILE_NAME}' or '{_PY_FILE_NAME}' found in {artifact.artifact_dir}")

    if source_format is not None:
        chosen = available.get(source_format)
        if chosen is None:
            raise NotebookResolutionError(
                f"Requested source format '{source_format}' is not available for {artifact.artifact_dir}"
            )
        return source_format, chosen

    if SourceFormat.IPYNB in available:
        return SourceFormat.IPYNB, available[SourceFormat.IPYNB]
    return SourceFormat.PY, available[SourceFormat.PY]


def _read_notebook(*, source_path: Path, source_format: SourceFormat) -> NotebookNode:
    """Reads one local notebook source using the parser for its format."""
    if source_format is SourceFormat.IPYNB:
        return nbformat.read(source_path, as_version=4)
    return read_fabric_notebook_source(source_path)


def _extract_cells(*, notebook: NotebookNode, source_format: SourceFormat) -> tuple[NotebookCell, ...]:
    """Extracts lightweight cell summaries from a parsed notebook model."""
    cells_raw = notebook.get("cells", [])
    extracted: list[NotebookCell] = []
    for index, cell in enumerate(cells_raw):
        if not is_json_object(cell):
            continue
        source = _normalize_source(cell.get("source"))
        cell_id = cell.get("id") if source_format is SourceFormat.IPYNB else None
        extracted.append(
            NotebookCell(
                index=index,
                cell_id=cell_id if isinstance(cell_id, str) and cell_id else None,
                kind=_cell_kind(cell),
                source=source,
                preview=_preview(source),
            )
        )
    return tuple(extracted)


def _cell_kind(cell: JsonObject) -> NotebookCellKind:
    """Derives the surfaced cell kind, including Fabric parameters cells."""
    metadata = cell.get("metadata")
    if is_json_object(metadata):
        fabric_metadata = metadata.get("fabric")
        if is_json_object(fabric_metadata):
            source_cell_kind = fabric_metadata.get("source_cell_kind")
            if source_cell_kind == NotebookCellKind.PARAMETERS.value:
                return NotebookCellKind.PARAMETERS
    cell_type = cell.get("cell_type")
    if isinstance(cell_type, str) and cell_type:
        try:
            return NotebookCellKind(cell_type)
        except ValueError:
            pass
    return NotebookCellKind.UNKNOWN


def _normalize_source(value: object) -> str:
    """Normalizes notebook cell source to a single string."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        items = cast("list[object]", value)
        parts = [item for item in items if isinstance(item, str)]
        return "".join(parts)
    return ""


def _preview(source: str) -> str:
    """Builds a one-line preview used by CLI cell listings."""
    collapsed = " ".join(part for part in source.strip().splitlines() if part)
    if not collapsed:
        return ""
    if len(collapsed) <= _PREVIEW_LIMIT:
        return collapsed
    return f"{collapsed[: _PREVIEW_LIMIT - 1].rstrip()}…"


__all__ = [
    "NotebookArtifact",
    "NotebookCell",
    "NotebookCellKind",
    "NotebookResolutionError",
    "ResolvedNotebook",
    "SourceFormat",
    "preferred_source_path",
    "resolve_notebook_path",
]
