"""HTTP request logging helpers with secret redaction for Fabric traffic."""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING

from .json_types import JsonObject, JsonValue, is_json_array, is_json_object

if TYPE_CHECKING:
    import httpx

logger = logging.getLogger(__name__)

_PREVIEW_LIMIT = 512
_SENSITIVE_HEADERS = {
    "authorization",
    "cookie",
    "set-cookie",
    "x-ms-authorization-auxiliary",
}
_SENSITIVE_JSON_KEYS = {
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "password",
    "secret",
    "client_secret",
    "authorization",
}


async def request_with_logging(
    client: httpx.AsyncClient,
    *,
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    json_body: JsonValue | None = None,
    content: bytes | None = None,
) -> httpx.Response:
    """Executes one HTTP request with debug-safe request and response logging.

    Sensitive headers and JSON fields are redacted before logging. Full request
    and response previews are only built when debug logging is enabled so the
    helper stays cheap in normal CLI use.
    """
    debug_enabled = logger.isEnabledFor(logging.DEBUG)
    start = time.perf_counter()
    if debug_enabled:
        logger.debug(
            "HTTP request -> method=%s url=%s headers=%s params=%s json=%s content=%s",
            method,
            url,
            redact_headers(headers),
            params,
            preview_json_for_log(json_body, max_chars=None),
            preview_bytes_for_log(content, max_chars=None),
        )
    try:
        response = await client.request(
            method=method,
            url=url,
            headers=headers,
            params=params,
            json=json_body,
            content=content,
        )
    except Exception:
        elapsed_ms = (time.perf_counter() - start) * 1000
        logger.exception(
            "HTTP request failed <- method=%s url=%s elapsed_ms=%.1f",
            method,
            url,
            elapsed_ms,
        )
        raise

    if debug_enabled:
        elapsed_ms = (time.perf_counter() - start) * 1000
        logger.debug(
            "HTTP response <- method=%s url=%s status=%s elapsed_ms=%.1f headers=%s body=%s",
            method,
            url,
            response.status_code,
            elapsed_ms,
            redact_headers(dict(response.headers)),
            preview_response_for_log(response, max_chars=None),
        )
    return response


def redact_headers(headers: dict[str, str] | None) -> dict[str, str] | None:
    """Returns a copy of headers with credential-bearing values masked."""
    if headers is None:
        return None
    redacted: dict[str, str] = {}
    for key, value in headers.items():
        if key.lower() in _SENSITIVE_HEADERS:
            redacted[key] = "<redacted>"
        else:
            redacted[key] = value
    return redacted


def preview_response_for_log(response: httpx.Response, *, max_chars: int | None = _PREVIEW_LIMIT) -> str:
    """Formats an HTTP response body for logs, preferring JSON-aware redaction."""
    content_type = response.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            payload: object = response.json()
        except ValueError:
            return preview_text_for_log(response.text, max_chars=max_chars)
        return preview_json_for_log(payload, max_chars=max_chars)
    return preview_text_for_log(response.text, max_chars=max_chars)


def preview_json_for_log(payload: object, *, max_chars: int | None = _PREVIEW_LIMIT) -> str:
    """Serializes JSON-like data for logs after recursively redacting secrets."""
    if payload is None:
        return "null"
    try:
        redacted = _redact_json(payload)
        serialized = json.dumps(redacted, ensure_ascii=True, sort_keys=True)
    except Exception:
        return "<unserializable>"
    return _truncate(serialized, max_chars=max_chars)


def preview_text_for_log(value: str, *, max_chars: int | None = _PREVIEW_LIMIT) -> str:
    """Normalizes and truncates text for compact log output."""
    return _truncate(value, max_chars=max_chars)


def preview_bytes_for_log(
    value: bytes | None,
    *,
    content_type: str | None = None,
    max_chars: int | None = _PREVIEW_LIMIT,
) -> str:
    """Formats raw bytes for logs, decoding JSON and UTF-8 when possible."""
    if value is None:
        return "<none>"
    if not value:
        return "<empty>"

    if content_type and "application/json" in content_type.lower():
        try:
            payload = json.loads(value.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
        else:
            return preview_json_for_log(payload, max_chars=max_chars)

    try:
        decoded = value.decode("utf-8")
    except UnicodeDecodeError:
        return f"<binary {len(value)} bytes>"
    return preview_text_for_log(decoded, max_chars=max_chars)


def _redact_json(value: object) -> JsonValue:
    """Recursively redacts sensitive JSON keys while preserving loggable structure."""
    if is_json_object(value):
        redacted: JsonObject = {}
        for key, nested in value.items():
            if key.lower() in _SENSITIVE_JSON_KEYS:
                redacted[key] = "<redacted>"
            else:
                redacted[key] = _redact_json(nested)
        return redacted
    if is_json_array(value):
        return [_redact_json(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


def _truncate(value: str, *, max_chars: int | None = _PREVIEW_LIMIT) -> str:
    """Strips outer whitespace and truncates long log previews."""
    normalized = value.strip()
    if max_chars is None or len(normalized) <= max_chars:
        return normalized
    return normalized[: max_chars - 3] + "..."
