"""CLI commands for inspecting and mutating Fabric authentication state."""

from __future__ import annotations

from cyclopts import App

from fabric_notebook.auth.aad_auth import (
    AADAuthError,
    acquire_aad_token,
    clear_cached_aad_token,
    has_cached_aad_token,
)
from fabric_notebook.cli.errors import CLIError
from fabric_notebook.cli.shared import runtime_aad_token, runtime_environment_value

auth_app = App(name="auth", help="Manage Fabric authentication state.")


@auth_app.command(name="login", help="Open an interactive Entra login flow and cache the resulting token.")
def auth_login() -> None:
    """Populate the shared MSAL cache via an interactive Entra login flow.

    The command always uses the runtime environment profile when selecting the
    auth configuration, so the resulting cache entry is aligned with later API
    calls made by the CLI.

    Raises:
        CLIError: If interactive token acquisition fails or is cancelled.
    """
    try:
        acquire_aad_token(env_value=runtime_environment_value(), interactive=True)
    except AADAuthError as exc:
        raise CLIError(f"Login failed: {exc}") from exc
    print("Login successful")


@auth_app.command(name="status", help="Show which authentication source the next CLI call would use.")
def auth_status() -> None:
    """Reports which auth source would satisfy the next CLI request.

    Environment-provided tokens take precedence over the persisted cache
    because runtime calls use `AAD` directly when present.

    Raises:
        CLIError: If neither an `AAD` environment token nor a usable cached
            login is available.
    """
    if runtime_aad_token():
        print("Authenticated via `AAD` environment variable")
        return
    if has_cached_aad_token(env_value=runtime_environment_value()):
        print("Authenticated via cached login")
        return
    raise CLIError("Not authenticated. Run `fabric-notebook auth login` or set `AAD`.")


@auth_app.command(name="logout", help="Clear the cached interactive login token.")
def auth_logout() -> None:
    """Removes the persisted MSAL cache used for interactive CLI login.

    This does not affect `AAD` environment variable authentication because that
    token source is external to the CLI cache file.
    """
    if clear_cached_aad_token():
        print("Cached login cleared")
        return
    print("No cached login found")
