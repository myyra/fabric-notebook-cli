from __future__ import annotations

from typing import TypedDict

class Account(TypedDict, total=False):
    home_account_id: str

class TokenResult(TypedDict, total=False):
    access_token: str
    error: str
    error_description: str

class PublicClientApplication:
    def __init__(
        self,
        *,
        client_id: str,
        authority: str,
        token_cache: object | None = ...,
        enable_broker_on_windows: bool = ...,
    ) -> None: ...
    def get_accounts(self) -> list[Account]: ...
    def acquire_token_silent(
        self,
        *,
        scopes: list[str],
        account: Account | None,
    ) -> TokenResult | None: ...
    def acquire_token_interactive(
        self,
        *,
        scopes: list[str],
        prompt: str,
    ) -> TokenResult | None: ...
