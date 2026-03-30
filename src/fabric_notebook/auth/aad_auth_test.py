from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fabric_notebook.auth.aad_auth import (
    AADAuthError,
    acquire_aad_token,
    clear_cached_aad_token,
    resolve_msal_auth_config,
)

if TYPE_CHECKING:
    import msal


class FakeApp:
    def __init__(
        self,
        *,
        silent_result: msal.TokenResult | None,
        interactive_result: msal.TokenResult | None,
    ) -> None:
        self.silent_result = silent_result
        self.interactive_result = interactive_result
        self.scopes: list[str] | None = None
        self.prompt: str | None = None

    def get_accounts(self) -> list[msal.Account]:
        return [{"home_account_id": "a"}]

    def acquire_token_silent(
        self,
        *,
        scopes: list[str],
        account: msal.Account | None,
    ) -> msal.TokenResult | None:
        self.scopes = scopes
        return self.silent_result

    def acquire_token_interactive(self, *, scopes: list[str], prompt: str) -> msal.TokenResult | None:
        self.scopes = scopes
        self.prompt = prompt
        return self.interactive_result


def test_resolve_msal_auth_config_defaults_to_global() -> None:
    config = resolve_msal_auth_config(None)
    assert config.client_id == "36c50012-7aa1-4bff-9ff8-51c75190ae4d"
    assert config.authority == "https://login.microsoftonline.com/common"
    assert config.scopes == ("https://analysis.windows.net/powerbi/api/user_impersonation",)
    assert config.cache_file == Path.home() / ".config" / "fabric-notebook" / "msal_cache.bin"


def test_acquire_aad_token_uses_silent_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = FakeApp(
        silent_result={"access_token": "silent-token"},
        interactive_result=None,
    )

    def fake_factory(_: object) -> FakeApp:
        return fake_app

    monkeypatch.setattr("fabric_notebook.auth.aad_auth._create_public_client", fake_factory)

    token = acquire_aad_token(env_value="GLOBAL")

    assert token == "silent-token"
    assert fake_app.scopes == ["https://analysis.windows.net/powerbi/api/user_impersonation"]
    assert fake_app.prompt is None


def test_acquire_aad_token_falls_back_to_interactive(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = FakeApp(
        silent_result=None,
        interactive_result={"access_token": "interactive-token"},
    )

    def fake_factory(_: object) -> FakeApp:
        return fake_app

    monkeypatch.setattr("fabric_notebook.auth.aad_auth._create_public_client", fake_factory)

    token = acquire_aad_token(env_value="GLOBAL")

    assert token == "interactive-token"
    assert fake_app.prompt == "select_account"


def test_acquire_aad_token_raises_on_msal_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = FakeApp(
        silent_result=None,
        interactive_result={"error": "interaction_required", "error_description": "user auth required"},
    )

    def fake_factory(_: object) -> FakeApp:
        return fake_app

    monkeypatch.setattr("fabric_notebook.auth.aad_auth._create_public_client", fake_factory)

    with pytest.raises(AADAuthError, match="user auth required"):
        acquire_aad_token(env_value="GLOBAL")


def test_acquire_aad_token_raises_on_empty_result(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = FakeApp(
        silent_result=None,
        interactive_result=None,
    )

    def fake_factory(_: object) -> FakeApp:
        return fake_app

    monkeypatch.setattr("fabric_notebook.auth.aad_auth._create_public_client", fake_factory)

    with pytest.raises(AADAuthError, match="no cached token available"):
        acquire_aad_token(env_value="GLOBAL")


def test_clear_cached_aad_token_deletes_file(tmp_path: Path) -> None:
    cache_file = tmp_path / "msal_cache.bin"
    cache_file.write_bytes(b"cache-data")

    removed = clear_cached_aad_token(cache_file=cache_file)

    assert removed is True
    assert not cache_file.exists()
