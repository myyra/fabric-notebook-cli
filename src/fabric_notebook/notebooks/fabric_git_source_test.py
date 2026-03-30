from __future__ import annotations

from typing import TYPE_CHECKING

from fabric_notebook.notebooks.fabric_git_source import read, reads

if TYPE_CHECKING:
    from pathlib import Path


def test_reads_parses_notebook_level_and_cell_metadata() -> None:
    source = """# Fabric notebook source

# METADATA ********************

# META {
# META   "kernel_info": {
# META     "name": "synapse_pyspark"
# META   },
# META   "dependencies": {
# META     "environment": {}
# META   }
# META }

# MARKDOWN ********************

# # Title
# Some intro text

# CELL ********************

print("first")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark",
# META   "editable": false
# META }

# CELL ********************

print("second")
"""

    notebook = reads(source)

    assert notebook.metadata["kernelspec"]["name"] == "synapse_pyspark"
    assert notebook.metadata["fabric"]["dependencies"] == {"environment": {}}
    assert len(notebook.cells) == 3
    assert notebook.cells[0]["cell_type"] == "markdown"
    assert notebook.cells[0]["source"] == "# Title\nSome intro text"
    assert notebook.cells[1]["cell_type"] == "code"
    assert notebook.cells[1]["source"] == 'print("first")'
    assert notebook.cells[1]["metadata"]["language_group"] == "synapse_pyspark"
    assert notebook.cells[1]["metadata"]["editable"] is False
    assert notebook.cells[2]["source"] == 'print("second")'


def test_reads_assigns_metadata_to_next_cell_when_needed() -> None:
    source = """# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark",
# META   "editable": true
# META }

# CELL ********************

print("x")
"""
    notebook = reads(source)

    assert len(notebook.cells) == 1
    assert notebook.cells[0]["metadata"]["language_group"] == "synapse_pyspark"
    assert notebook.cells[0]["metadata"]["editable"] is True


def test_read_loads_file(tmp_path: Path) -> None:
    path = tmp_path / "notebook-content.py"
    path.write_text(
        """# METADATA ********************

# META {
# META   "kernel_info": {"name": "synapse_pyspark"},
# META   "dependencies": {}
# META }

# CELL ********************

print("hello")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark",
# META   "frozen": true,
# META   "editable": false
# META }
""",
        encoding="utf-8",
    )

    notebook = read(path)

    assert notebook.cells[0]["source"] == 'print("hello")'
    assert notebook.cells[0]["metadata"]["frozen"] is True
    assert notebook.cells[0]["metadata"]["editable"] is False


def test_reads_defaults_kernel_when_top_metadata_has_no_kernel_info() -> None:
    source = """# METADATA ********************

# META {
# META   "dependencies": {
# META     "lakehouse": {
# META       "default_lakehouse_name": "",
# META       "default_lakehouse_workspace_id": ""
# META     }
# META   }
# META }

# CELL ********************

print("hello")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
"""
    notebook = reads(source)

    assert notebook.metadata["kernelspec"]["name"] == "synapse_pyspark"
    assert notebook.metadata["fabric"]["dependencies"]["lakehouse"] == {
        "default_lakehouse_name": "",
        "default_lakehouse_workspace_id": "",
    }


def test_reads_supports_multiple_leading_markdown_blocks() -> None:
    source = """# METADATA ********************

# META {
# META   "kernel_info": {
# META     "name": "synapse_pyspark"
# META   },
# META   "dependencies": {}
# META }

# MARKDOWN ********************

# # Heading

# MARKDOWN ********************

# - bullet 1
# - bullet 2

# CELL ********************

print("ready")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark",
# META   "frozen": false,
# META   "editable": true
# META }
"""
    notebook = reads(source)

    assert len(notebook.cells) == 3
    assert notebook.cells[0]["cell_type"] == "markdown"
    assert notebook.cells[0]["source"] == "# Heading"
    assert notebook.cells[1]["cell_type"] == "markdown"
    assert notebook.cells[1]["source"] == "- bullet 1\n- bullet 2"
    assert notebook.cells[2]["cell_type"] == "code"
    assert notebook.cells[2]["metadata"]["frozen"] is False
    assert notebook.cells[2]["metadata"]["editable"] is True


def test_reads_supports_parameters_cell_marker() -> None:
    source = """# METADATA ********************

# META {
# META   "kernel_info": {
# META     "name": "jupyter",
# META     "jupyter_kernel_name": "python3.11"
# META   },
# META   "dependencies": {}
# META }

# MARKDOWN ********************

# ## Variables

# PARAMETERS CELL ********************

foo = "bar"
threshold = 10

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "jupyter_python"
# META }
"""
    notebook = reads(source)

    assert len(notebook.cells) == 2
    assert notebook.cells[0]["cell_type"] == "markdown"
    assert notebook.cells[1]["cell_type"] == "code"
    assert notebook.cells[1]["source"] == 'foo = "bar"\nthreshold = 10'
    assert "parameters" in notebook.cells[1]["metadata"]["tags"]
    assert notebook.cells[1]["metadata"]["fabric"]["source_cell_kind"] == "parameters"
    assert notebook.cells[1]["metadata"]["language_group"] == "jupyter_python"
