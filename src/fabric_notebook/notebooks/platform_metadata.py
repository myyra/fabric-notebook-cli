"""Parsing for Fabric `.platform` files that describe local notebook artifacts."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StringConstraints

from fabric_notebook.fabric.json_types import is_json_object

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class PlatformNotebookMetadata:
    """Notebook identity parsed from a Fabric `.platform` file."""

    logical_id: str
    display_name: str
    artifact_dir: Path
    platform_path: Path


type NonEmptyString = Annotated[str, StringConstraints(min_length=1)]


class _PlatformMetadataModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str | None = None
    display_name: NonEmptyString = Field(validation_alias=AliasChoices("displayName", "display_name"))


class _PlatformConfigModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    logical_id: NonEmptyString = Field(validation_alias=AliasChoices("logicalId", "logical_id"))


class _PlatformFileModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    metadata: _PlatformMetadataModel
    config: _PlatformConfigModel


def parse_platform_notebook_metadata(path: Path) -> PlatformNotebookMetadata | None:
    """Parses notebook metadata from a `.platform` file.

    Non-notebook platform files return `None` so repository scans can skip
    other artifact types without treating them as errors.
    """
    payload = _load_json_value(path)
    if not is_json_object(payload):
        raise ValueError(f"Invalid JSON root in {path}: expected object")
    parsed = _PlatformFileModel.model_validate(payload)
    if parsed.metadata.type != "Notebook":
        return None

    return PlatformNotebookMetadata(
        logical_id=parsed.config.logical_id,
        display_name=parsed.metadata.display_name,
        artifact_dir=path.parent.resolve(),
        platform_path=path.resolve(),
    )


def _load_json_value(path: Path) -> object:
    """Loads the raw JSON value from disk using UTF-8."""
    return json.loads(path.read_text(encoding="utf-8"))
