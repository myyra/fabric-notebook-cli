from __future__ import annotations

import json

from fabric_notebook.runtime.ws_normalization import normalize_upstream_ws_message


def test_normalize_upstream_ws_message_replaces_null_parent_header() -> None:
    payload = json.dumps({
        "channel": "iopub",
        "header": {"msg_id": "status-1", "msg_type": "status"},
        "parent_header": None,
        "content": {"execution_state": "idle"},
    })

    normalized = json.loads(normalize_upstream_ws_message(payload))

    assert normalized["parent_header"] == {}
    assert normalized["msg_id"] == "status-1"
    assert normalized["msg_type"] == "status"


def test_normalize_upstream_ws_message_adds_missing_parent_header() -> None:
    payload = json.dumps({
        "channel": "iopub",
        "header": {"msg_id": "status-1", "msg_type": "status"},
        "content": {"execution_state": "idle"},
    })

    normalized = json.loads(normalize_upstream_ws_message(payload))

    assert normalized["parent_header"] == {}
