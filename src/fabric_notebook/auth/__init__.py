"""Authentication helpers for AAD login and Fabric environment selection."""

from .aad_auth import (
    AADAuthError,
    acquire_aad_token,
    clear_cached_aad_token,
    has_cached_aad_token,
    resolve_msal_auth_config,
)
from .environment import AuthProfile, EnvProfile, resolve_auth_profile, resolve_env_profile

__all__ = [
    "AADAuthError",
    "AuthProfile",
    "EnvProfile",
    "acquire_aad_token",
    "clear_cached_aad_token",
    "has_cached_aad_token",
    "resolve_auth_profile",
    "resolve_env_profile",
    "resolve_msal_auth_config",
]
