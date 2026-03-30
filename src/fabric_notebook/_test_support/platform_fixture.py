from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def write_platform(
    directory: Path,
    *,
    display_name: str,
    logical_id: str,
    item_type: str = "Notebook",
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "metadata": {
            "type": item_type,
            "displayName": display_name,
            "description": "New notebook",
        },
        "config": {
            "version": "2.0",
            "logicalId": logical_id,
        },
    }
    (directory / ".platform").write_text(json.dumps(payload), encoding="utf-8")
