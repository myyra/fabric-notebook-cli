"""Repository-wide notebook artifact indexing and session-path resolution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from fabric_notebook.notebooks.platform_metadata import parse_platform_notebook_metadata

_IPYNB_FILE_NAME = "notebook-content.ipynb"
_PY_FILE_NAME = "notebook-content.py"
_PLATFORM_FILE_NAME = ".platform"


class ArtifactIndexError(ValueError):
    """Raised when repository notebook metadata is invalid."""


class ArtifactResolutionError(ValueError):
    """Raised when a session path cannot be mapped to exactly one artifact."""

    def __init__(self, message: str, candidates: list[str] | None = None) -> None:
        """Initializes the resolution error with optional ambiguity candidates."""
        super().__init__(message)
        self.candidates = candidates or []


@dataclass(frozen=True, slots=True)
class NotebookArtifact:
    """Local Fabric notebook artifact described by a `.platform` file."""

    logical_id: str
    display_name: str
    artifact_dir: Path
    platform_path: Path
    ipynb_path: Path | None
    py_path: Path | None
    relative_dir: str | None = None

    @property
    def folder_name(self) -> str:
        """Returns the artifact directory basename, including the suffix."""
        return self.artifact_dir.name

    @property
    def folder_stem(self) -> str:
        """Returns the artifact directory basename without its final suffix."""
        return self.artifact_dir.stem


def build_notebook_artifact(
    *,
    logical_id: str,
    display_name: str,
    artifact_dir: Path,
    platform_path: Path,
    relative_dir: str | None,
) -> NotebookArtifact:
    """Builds a notebook artifact record and detects available local source files."""
    ipynb_path = artifact_dir / _IPYNB_FILE_NAME
    py_path = artifact_dir / _PY_FILE_NAME
    return NotebookArtifact(
        logical_id=logical_id,
        display_name=display_name,
        artifact_dir=artifact_dir,
        platform_path=platform_path,
        ipynb_path=ipynb_path if ipynb_path.exists() else None,
        py_path=py_path if py_path.exists() else None,
        relative_dir=relative_dir,
    )


@dataclass(frozen=True, slots=True)
class ArtifactIndex:
    """Index of local notebook artifacts under one repository root."""

    repository_root: Path
    artifacts: tuple[NotebookArtifact, ...]

    def __len__(self) -> int:
        """Returns the number of indexed notebook artifacts."""
        return len(self.artifacts)

    def resolve_session_path(self, session_path: str) -> NotebookArtifact:
        """Maps a Fabric session path or alias back to one indexed artifact."""
        if not session_path:
            raise ArtifactResolutionError("Session path must be a non-empty string")

        normalized = PurePosixPath(session_path)
        exact_matches = self._match_exact(normalized)
        if len(exact_matches) == 1:
            return exact_matches[0]
        if len(exact_matches) > 1:
            raise self._ambiguous_error(session_path, exact_matches)

        stripped_name = _strip_jvsc_suffix(normalized.name)
        if stripped_name != normalized.name:
            stripped_path = normalized.with_name(stripped_name)
            stripped_matches = self._match_exact(stripped_path)
            if len(stripped_matches) == 1:
                return stripped_matches[0]
            if len(stripped_matches) > 1:
                raise self._ambiguous_error(session_path, stripped_matches)

        by_display_name = self._match_display_name(normalized)
        if len(by_display_name) == 1:
            return by_display_name[0]
        if len(by_display_name) > 1:
            raise self._ambiguous_error(session_path, by_display_name)

        if len(self.artifacts) == 1:
            return self.artifacts[0]

        raise ArtifactResolutionError(
            f"Unable to resolve notebook path '{session_path}' to a single artifact",
            candidates=self.candidate_display_names,
        )

    @property
    def candidate_display_names(self) -> list[str]:
        """Returns sorted display names used in resolution errors."""
        return sorted({artifact.display_name for artifact in self.artifacts})

    def artifact_by_display_name(self, display_name: str) -> NotebookArtifact | None:
        """Returns one artifact for the given display name when the match is unique."""
        matches = [artifact for artifact in self.artifacts if artifact.display_name == display_name]
        if len(matches) != 1:
            return None
        return matches[0]

    def _match_display_name(self, path_value: PurePosixPath) -> list[NotebookArtifact]:
        names = {path_value.stem, _strip_jvsc_suffix(path_value.stem)}
        names = {name for name in names if name}
        return [artifact for artifact in self.artifacts if artifact.display_name in names]

    def _match_exact(self, path_value: PurePosixPath) -> list[NotebookArtifact]:
        if not path_value.name:
            return []

        stem = path_value.stem
        basename = path_value.name
        raw = path_value.as_posix()
        path_aliases = {raw, basename, stem}
        if stem:
            path_aliases.add(f"{stem}.ipynb")

        matches: list[NotebookArtifact] = []
        for artifact in self.artifacts:
            artifact_aliases = {
                artifact.display_name,
                f"{artifact.display_name}.ipynb",
                artifact.folder_name,
                artifact.folder_stem,
            }
            if artifact.relative_dir is not None:
                artifact_aliases.update(
                    {
                        artifact.relative_dir,
                        PurePosixPath(artifact.relative_dir).name,
                        PurePosixPath(artifact.relative_dir).stem,
                    }
                )
            if path_aliases & artifact_aliases:
                matches.append(artifact)
        return matches

    def _ambiguous_error(
        self,
        session_path: str,
        artifacts: list[NotebookArtifact],
    ) -> ArtifactResolutionError:
        return ArtifactResolutionError(
            f"Notebook path '{session_path}' is ambiguous",
            candidates=sorted({artifact.display_name for artifact in artifacts}),
        )


def build_artifact_index(repository_root: Path) -> ArtifactIndex:
    """Builds the canonical repository notebook index from `.platform` files."""
    resolved_root = repository_root.resolve()
    artifacts: list[NotebookArtifact] = []
    logical_id_to_path: dict[str, Path] = {}

    for platform_path in resolved_root.rglob(_PLATFORM_FILE_NAME):
        try:
            parsed = parse_platform_notebook_metadata(platform_path)
        except ValueError as exc:
            raise ArtifactIndexError(str(exc)) from exc
        if parsed is None:
            continue

        logical_id = parsed.logical_id
        if logical_id in logical_id_to_path:
            previous_path = logical_id_to_path[logical_id]
            raise ArtifactIndexError(
                f"Duplicate logicalId '{logical_id}' found in {platform_path} (already in {previous_path})"
            )

        artifacts.append(
            build_notebook_artifact(
                logical_id=logical_id,
                display_name=parsed.display_name,
                artifact_dir=parsed.artifact_dir,
                platform_path=parsed.platform_path,
                relative_dir=_relative_posix(parsed.artifact_dir, resolved_root),
            )
        )
        logical_id_to_path[logical_id] = platform_path

    return ArtifactIndex(repository_root=resolved_root, artifacts=tuple(artifacts))


def _relative_posix(path: Path, repository_root: Path) -> str:
    """Returns a repository-relative POSIX path when possible."""
    try:
        relative = path.resolve().relative_to(repository_root)
    except ValueError:
        relative = path
    return PurePosixPath(relative.as_posix()).as_posix()


def _strip_jvsc_suffix(name: str) -> str:
    """Removes the transient VS Code Jupyter `-jvsc-...` suffix."""
    return name.split("-jvsc-", 1)[0] if "-jvsc-" in name else name


__all__ = [
    "ArtifactIndex",
    "ArtifactIndexError",
    "ArtifactResolutionError",
    "NotebookArtifact",
    "build_artifact_index",
    "build_notebook_artifact",
]
