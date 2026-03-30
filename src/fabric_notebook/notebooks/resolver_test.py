from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from fabric_notebook._test_support import write_platform
from fabric_notebook.notebooks import NotebookResolutionError, SourceFormat, resolve_notebook_path

if TYPE_CHECKING:
    from pathlib import Path


def write_ipynb(path: Path, *, cell_id: str = "cell-1") -> None:
    payload: dict[str, object] = {
        "cells": [
            {
                "cell_type": "code",
                "execution_count": None,
                "id": cell_id,
                "metadata": {},
                "outputs": [],
                "source": ["print('hello')\n"],
            }
        ],
        "metadata": {
            "kernelspec": {"display_name": "synapse_pyspark", "language": "python", "name": "synapse_pyspark"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def write_py_notebook(path: Path) -> None:
    path.write_text(
        '# METADATA ********************\n# META {"kernel_info":{"name":"synapse_pyspark"}}\n# CELL ********************\nprint(\'hello\')',
        encoding="utf-8",
    )


def test_resolve_notebook_path_prefers_ipynb_for_directory(tmp_path: Path) -> None:
    notebook_dir = tmp_path / "Demo.Notebook"
    write_platform(notebook_dir, display_name="Demo", logical_id="logical-1")
    write_ipynb(notebook_dir / "notebook-content.ipynb", cell_id="ipynb-cell")
    write_py_notebook(notebook_dir / "notebook-content.py")

    notebook = resolve_notebook_path(notebook_path=str(notebook_dir), repository_root=tmp_path)

    assert notebook.source_format is SourceFormat.IPYNB
    assert notebook.source_path == notebook_dir / "notebook-content.ipynb"
    assert notebook.cells[0].cell_id == "ipynb-cell"


def test_resolve_notebook_path_honors_source_format_override(tmp_path: Path) -> None:
    notebook_dir = tmp_path / "Demo.Notebook"
    write_platform(notebook_dir, display_name="Demo", logical_id="logical-1")
    write_ipynb(notebook_dir / "notebook-content.ipynb")
    write_py_notebook(notebook_dir / "notebook-content.py")

    notebook = resolve_notebook_path(
        notebook_path=str(notebook_dir),
        repository_root=tmp_path,
        source_format=SourceFormat.PY,
    )

    assert notebook.source_format is SourceFormat.PY
    assert notebook.source_path == notebook_dir / "notebook-content.py"
    assert notebook.cells[0].cell_id is None


def test_resolve_notebook_path_rejects_non_notebook_file(tmp_path: Path) -> None:
    file_path = tmp_path / "notebook.ipynb"
    file_path.write_text("{}", encoding="utf-8")

    with pytest.raises(NotebookResolutionError, match="not inside a Fabric notebook artifact"):
        resolve_notebook_path(notebook_path=str(file_path), repository_root=tmp_path)


def test_resolve_notebook_path_from_workspace_subdirectory_root(tmp_path: Path) -> None:
    workspace_root = tmp_path / "fabric" / "workspace"
    notebook_dir = workspace_root / "nested" / "Demo.Notebook"
    write_platform(notebook_dir, display_name="Demo", logical_id="logical-1")
    write_ipynb(notebook_dir / "notebook-content.ipynb")

    notebook = resolve_notebook_path(notebook_path="nested/Demo.Notebook", repository_root=workspace_root)

    assert notebook.source_path == notebook_dir / "notebook-content.ipynb"
