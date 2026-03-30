"""AAD token acquisition and persisted MSAL cache management for the CLI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import msal
from msal_extensions import FilePersistence, PersistedTokenCache

from .environment import EnvProfile, resolve_env_profile


class AADAuthError(RuntimeError):
    """Raised when MSAL cannot produce a usable AAD access token."""


@dataclass(frozen=True, slots=True)
class MsalAuthConfig:
    """MSAL inputs for the selected Fabric environment.

    Attributes:
        client_id: Public client application identifier used for the CLI login.
        authority: Microsoft Entra authority used for interactive and silent
            token acquisition.
        scopes: Resource scopes requested from Entra for Fabric API access.
        cache_file: On-disk token cache location shared across CLI invocations.
    """

    client_id: str
    authority: str
    scopes: tuple[str, ...]
    cache_file: Path


_DEFAULT_CLIENT_ID = "36c50012-7aa1-4bff-9ff8-51c75190ae4d"
_DEFAULT_AUTHORITY = "https://login.microsoftonline.com/common"
_DEFAULT_SCOPES = ("https://analysis.windows.net/powerbi/api/user_impersonation",)

_PROFILE_AUTH: dict[EnvProfile, tuple[str, tuple[str, ...], str]] = {
    EnvProfile.GLOBAL: (_DEFAULT_CLIENT_ID, _DEFAULT_SCOPES, _DEFAULT_AUTHORITY),
    EnvProfile.DAILY: (_DEFAULT_CLIENT_ID, _DEFAULT_SCOPES, _DEFAULT_AUTHORITY),
    EnvProfile.DXT: (_DEFAULT_CLIENT_ID, _DEFAULT_SCOPES, _DEFAULT_AUTHORITY),
    EnvProfile.MSIT: (_DEFAULT_CLIENT_ID, _DEFAULT_SCOPES, _DEFAULT_AUTHORITY),
}

_DEFAULT_CACHE_FILE = Path.home() / ".config" / "fabric-notebook" / "msal_cache.bin"


def resolve_msal_auth_config(
    env_value: str | None,
    *,
    cache_file: Path | None = None,
) -> MsalAuthConfig:
    """Builds the MSAL configuration for a resolved environment profile.

    The environment-specific lookup is kept separate from token acquisition so
    callers that only need cache or authority details can reuse the same
    normalization path as the login flow.

    Args:
        env_value: Raw environment name from config, flags, or other user
            input.
        cache_file: Optional override for the persisted MSAL token cache.

    Returns:
        The resolved MSAL configuration.
    """
    env_profile = resolve_env_profile(env_value)
    client_id, scopes, authority = _PROFILE_AUTH[env_profile]
    return MsalAuthConfig(
        client_id=client_id,
        authority=authority,
        scopes=scopes,
        cache_file=cache_file or _DEFAULT_CACHE_FILE,
    )


def acquire_aad_token(
    *,
    env_value: str | None,
    interactive: bool = True,
    cache_file: Path | None = None,
) -> str:
    """Returns an AAD access token for Fabric API calls.

    The lookup first tries the persisted MSAL cache. Interactive login is only
    attempted when `interactive` is enabled and the silent lookup did not
    return an access token.

    Args:
        env_value: Raw environment name from config, flags, or other user
            input.
        interactive: Whether to allow an interactive Entra login if the cache
            does not already contain a usable token.
        cache_file: Optional override for the persisted MSAL token cache.

    Returns:
        A bearer token string suitable for Fabric metadata and token-exchange
        requests.

    Raises:
        AADAuthError: If silent lookup fails and interactive login is disabled,
            cancelled, or returns an error.
    """
    config = resolve_msal_auth_config(env_value, cache_file=cache_file)
    app = _create_public_client(config)
    accounts = app.get_accounts()
    account = accounts[0] if accounts else None
    token_result: msal.TokenResult | None = app.acquire_token_silent(
        scopes=list(config.scopes),
        account=account,
    )

    access_token = token_result.get("access_token") if token_result else None
    if (not access_token) and interactive:
        token_result = app.acquire_token_interactive(
            scopes=list(config.scopes),
            prompt="select_account",
        )
        access_token = token_result.get("access_token") if token_result else None

    if isinstance(access_token, str) and access_token:
        return access_token

    error = token_result.get("error") if token_result else None
    if isinstance(error, str) and error:
        description = token_result.get("error_description") if token_result else None
        if not isinstance(description, str) or not description:
            description = error
        raise AADAuthError(f"AAD token acquisition failed: {description}")

    raise AADAuthError(
        "AAD token acquisition failed: no cached token available and interactive login was not completed"
    )


def has_cached_aad_token(
    *,
    env_value: str | None,
    cache_file: Path | None = None,
) -> bool:
    """Checks whether silent token acquisition can currently succeed.

    This is intentionally defined in terms of `acquire_aad_token` with
    `interactive=False`, so the result answers "would the next non-interactive
    API call have a token?" rather than merely checking whether a cache file
    exists.

    Args:
        env_value: Raw environment name from config, flags, or other user
            input.
        cache_file: Optional override for the persisted MSAL token cache.

    Returns:
        `True` when a silent token lookup succeeds, otherwise `False`.
    """
    try:
        acquire_aad_token(
            env_value=env_value,
            interactive=False,
            cache_file=cache_file,
        )
    except AADAuthError:
        return False
    return True


def clear_cached_aad_token(*, cache_file: Path | None = None) -> bool:
    """Deletes the persisted MSAL cache file, if present.

    Args:
        cache_file: Optional override for the persisted MSAL token cache.

    Returns:
        `True` when a cache file was removed, otherwise `False`.
    """
    resolved_cache_file = cache_file or _DEFAULT_CACHE_FILE
    if not resolved_cache_file.exists():
        return False
    resolved_cache_file.unlink()
    return True


def _create_public_client(config: MsalAuthConfig) -> msal.PublicClientApplication:
    cache = PersistedTokenCache(_build_persistence(config.cache_file))
    return msal.PublicClientApplication(
        client_id=config.client_id,
        authority=config.authority,
        token_cache=cache,
        enable_broker_on_windows=True,
    )


def _build_persistence(cache_file: Path) -> object:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    return FilePersistence(str(cache_file))
