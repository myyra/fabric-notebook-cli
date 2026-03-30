from __future__ import annotations

from typing import TYPE_CHECKING

from fabric_notebook._test_support import write_platform
from fabric_notebook.notebooks import build_artifact_index

if TYPE_CHECKING:
    from pathlib import Path


def test_build_artifact_index_is_rooted_to_workspace_subdirectory(tmp_path: Path) -> None:
    workspace_root = tmp_path / "fabric" / "workspace"
    nested_notebook_dir = workspace_root / "subdir" / "Demo.Notebook"
    outside_notebook_dir = tmp_path / "other" / "Ignored.Notebook"

    write_platform(nested_notebook_dir, display_name="Demo", logical_id="logical-1")
    write_platform(outside_notebook_dir, display_name="Ignored", logical_id="logical-2")
    (nested_notebook_dir / "notebook-content.ipynb").write_text("{}", encoding="utf-8")
    (outside_notebook_dir / "notebook-content.ipynb").write_text("{}", encoding="utf-8")

    index = build_artifact_index(workspace_root)

    assert len(index.artifacts) == 1
    assert index.artifacts[0].display_name == "Demo"
    assert index.artifacts[0].relative_dir == "subdir/Demo.Notebook"
