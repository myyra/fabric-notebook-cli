from typing import Any

class NotebookNode(dict[str, Any]):
    metadata: dict[str, Any]
    cells: list["NotebookNode"]
    cell_type: str
    source: str

def validate(notebook: NotebookNode) -> None: ...
def read(path: str | Any, as_version: int) -> NotebookNode: ...
def from_dict(value: dict[str, Any]) -> NotebookNode: ...

from . import v4 as v4
