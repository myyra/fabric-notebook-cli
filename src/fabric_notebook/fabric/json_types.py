"""Shared JSON type aliases and type guards used across the Fabric client."""

from __future__ import annotations

from typing import TypeGuard

type JsonPrimitive = str | int | float | bool | None
type JsonValue = JsonPrimitive | list[JsonValue] | dict[str, JsonValue]
type JsonObject = dict[str, JsonValue]
type JsonArray = list[JsonValue]


def is_json_object(value: object) -> TypeGuard[JsonObject]:
    """Narrows an arbitrary value to the project's JSON object alias."""
    return isinstance(value, dict)


def is_json_array(value: object) -> TypeGuard[JsonArray]:
    """Narrows an arbitrary value to the project's JSON array alias."""
    return isinstance(value, list)
