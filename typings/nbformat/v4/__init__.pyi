from typing import Any

from nbformat import NotebookNode

def new_code_cell(
    source: str = "",
    metadata: dict[str, Any] | None = ...,
    **kwargs: Any,
) -> NotebookNode: ...
def new_markdown_cell(
    source: str = "",
    metadata: dict[str, Any] | None = ...,
    **kwargs: Any,
) -> NotebookNode: ...
def new_notebook(
    *,
    cells: list[NotebookNode] | None = ...,
    metadata: dict[str, Any] | None = ...,
    **kwargs: Any,
) -> NotebookNode: ...
def new_output(
    output_type: str,
    **kwargs: Any,
) -> NotebookNode: ...
