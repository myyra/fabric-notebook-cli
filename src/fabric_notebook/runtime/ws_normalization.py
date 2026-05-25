"""Websocket payload normalization for Fabric and Jupyter protocol compatibility."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode

from fabric_notebook.fabric.json_types import JsonValue, is_json_array, is_json_object

if TYPE_CHECKING:
    from fabric_notebook.fabric.state import SessionId

_RFC3339_FRACTIONAL_SECONDS_RE = re.compile(
    r"^(?P<prefix>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})\.(?P<fraction>\d+)(?P<suffix>Z|[+-]\d{2}:\d{2})$"
)
_RFC3339_MICROSECOND_PRECISION = 6
_EPOCH_MILLISECONDS_THRESHOLD = 1_000_000_000_000


@dataclass(frozen=True, slots=True)
class _ParsedWsMessage:
    """Parsed websocket payload plus typed header references used for normalization."""

    payload: dict[str, JsonValue]
    header: dict[str, JsonValue] | None
    parent_header: dict[str, JsonValue] | None


def normalize_model_timestamps(value: JsonValue) -> JsonValue:
    """Recursively trims RFC3339 fractional seconds to microsecond precision."""
    if is_json_object(value):
        return {key: normalize_model_timestamps(nested) for key, nested in value.items()}
    if is_json_array(value):
        return [normalize_model_timestamps(item) for item in value]
    if isinstance(value, str):
        return normalize_rfc3339_timestamp(value)
    return value


def normalize_rfc3339_timestamp(value: str) -> str:
    """Truncates over-precise RFC3339 timestamps to Python datetime compatibility."""
    match = _RFC3339_FRACTIONAL_SECONDS_RE.match(value)
    if match is None:
        return value
    fraction = match.group("fraction")
    if len(fraction) <= _RFC3339_MICROSECOND_PRECISION:
        return value
    return f"{match.group('prefix')}.{fraction[:_RFC3339_MICROSECOND_PRECISION]}{match.group('suffix')}"


def with_required_session_id(query_string: str, session_id: SessionId) -> str:
    """Adds `session_id` to a websocket query string when it is not already present."""
    if not session_id:
        return query_string

    pairs = parse_qsl(query_string, keep_blank_values=True)
    for key, _ in pairs:
        if key == "session_id":
            return query_string

    pairs.append(("session_id", session_id))
    return urlencode(pairs)


def normalize_client_ws_message(payload_text: str) -> str:
    """Normalizes outbound websocket message dates to RFC3339 strings.

    Some client paths emit numeric timestamps while upstream expects string
    dates in Jupyter headers. Non-JSON payloads are passed through unchanged.
    """
    message = _parse_ws_message(payload_text)
    if message is None:
        return payload_text
    payload = message.payload

    changed = False
    for header in (message.header, message.parent_header):
        if header is None or "date" not in header:
            continue
        normalized_date = normalize_ws_message_date_value(header["date"])
        if normalized_date is None or normalized_date == header["date"]:
            continue
        header["date"] = normalized_date
        changed = True

    if not changed:
        return payload_text
    return json.dumps(payload, separators=(",", ":"))


def normalize_ws_message_date_value(value: JsonValue) -> str | None:
    """Converts numeric or over-precise header dates to normalized RFC3339 strings."""
    if isinstance(value, (int, float)):
        seconds = float(value)
        if abs(seconds) >= _EPOCH_MILLISECONDS_THRESHOLD:
            seconds /= 1000.0
        try:
            dt = datetime.fromtimestamp(seconds, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
        return dt.isoformat(timespec="microseconds").replace("+00:00", "Z")
    if isinstance(value, str):
        return normalize_rfc3339_timestamp(value)
    return None


def normalize_upstream_ws_message(payload_text: str) -> str:
    """Normalizes upstream Fabric websocket messages for Jupyter clients.

    Fabric's websocket messages do not always include the top-level fields that
    `jupyter_client` expects, even when the same values are present in the
    header. Some messages also carry a null or missing `parent_header`, while
    `nbclient` assumes that field is always a JSON object.
    """
    message = _parse_ws_message(payload_text)
    if message is None:
        return payload_text
    if message.header is None:
        return payload_text
    payload = message.payload
    header = message.header

    changed = False
    if "msg_id" not in payload:
        header_msg_id = header.get("msg_id")
        if isinstance(header_msg_id, str) and header_msg_id:
            payload["msg_id"] = header_msg_id
            changed = True
    if "msg_type" not in payload:
        header_msg_type = header.get("msg_type")
        if isinstance(header_msg_type, str) and header_msg_type:
            payload["msg_type"] = header_msg_type
            changed = True
    if message.parent_header is None:
        payload["parent_header"] = {}
        changed = True

    if not changed:
        return payload_text
    return json.dumps(payload, separators=(",", ":"))


def _parse_ws_message(payload_text: str) -> _ParsedWsMessage | None:
    """Parses one websocket JSON payload if it matches the expected object shape."""
    try:
        payload_raw: object = json.loads(payload_text)
    except ValueError:
        return None
    if not is_json_object(payload_raw):
        return None
    return _ParsedWsMessage(
        payload=payload_raw,
        header=_parse_ws_header(payload_raw.get("header")),
        parent_header=_parse_ws_header(payload_raw.get("parent_header")),
    )


def _parse_ws_header(value: object) -> dict[str, JsonValue] | None:
    """Returns a typed websocket header object when present."""
    if not is_json_object(value):
        return None
    return value
