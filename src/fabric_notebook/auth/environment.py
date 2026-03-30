"""Fabric environment-profile resolution for auth and metadata endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class EnvProfile(StrEnum):
    """Named Fabric environment profiles accepted by the CLI.

    The values match the external profile strings used in config and flags, so
    parsing can stay a direct enum lookup after normalization.
    """

    GLOBAL = "GLOBAL"
    DAILY = "DAILY"
    DXT = "DXT"
    MSIT = "MSIT"


@dataclass(frozen=True, slots=True)
class AuthProfile:
    """Resolved host metadata for a Fabric environment profile.

    Attributes:
        shared_backend_host: Redirect-capable backend host used when the
            environment requires shared-cluster resolution before notebook
            runtime calls.
        global_service_endpoint: Power BI/Fabric global service endpoint used
            for metadata and token-related requests in that environment.
    """

    shared_backend_host: str
    global_service_endpoint: str


AUTH_MAP: dict[EnvProfile, AuthProfile] = {
    EnvProfile.DAILY: AuthProfile(
        shared_backend_host="https://wabi-daily-us-east2-redirect.analysis.windows.net",
        global_service_endpoint="https://dailyapi.powerbi.com",
    ),
    EnvProfile.DXT: AuthProfile(
        shared_backend_host="https://wabi-staging-us-east-redirect.analysis.windows.net",
        global_service_endpoint="https://powerbistagingapi.analysis.windows.net",
    ),
    EnvProfile.MSIT: AuthProfile(
        shared_backend_host="https://df-msit-scus-redirect.analysis.windows.net",
        global_service_endpoint="https://api.powerbi.com",
    ),
    EnvProfile.GLOBAL: AuthProfile(
        shared_backend_host="",
        global_service_endpoint="https://api.powerbi.com",
    ),
}


def resolve_env_profile(value: str | None) -> EnvProfile:
    """Normalizes a user-provided environment string to a supported profile.

    Unknown, empty, or missing values intentionally fall back to `GLOBAL`
    instead of failing so the CLI defaults to the production environment unless
    the caller explicitly opts into another ring.

    Args:
        value: Raw environment name from config, flags, or other user input.

    Returns:
        The resolved environment profile.
    """
    if value is None:
        return EnvProfile.GLOBAL

    normalized = value.upper()
    if not normalized:
        return EnvProfile.GLOBAL

    try:
        return EnvProfile(normalized)
    except ValueError:
        return EnvProfile.GLOBAL


def resolve_auth_profile(value: str | None) -> AuthProfile:
    """Resolves the endpoint pair needed for auth and metadata calls.

    Args:
        value: Raw environment name from config, flags, or other user input.

    Returns:
        The auth profile associated with the resolved environment.
    """
    profile = resolve_env_profile(value)
    return AUTH_MAP[profile]
