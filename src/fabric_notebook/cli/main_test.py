from __future__ import annotations

from importlib import import_module

import pytest

from fabric_notebook import cli
from fabric_notebook.cli.commands import auth as auth_commands
from fabric_notebook.cli.commands import cells as cells_commands
from fabric_notebook.cli.errors import CLIError

cli_main = import_module("fabric_notebook.cli.main")


def test_cells_show_without_selector_lists_cells(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = type(
        "Notebook",
        (),
        {
            "cells": [
                type("Cell", (), {"index": 0, "cell_id": "alpha", "kind": "code", "preview": "print('a')"})(),
                type("Cell", (), {"index": 1, "cell_id": None, "kind": "markdown", "preview": "# Title"})(),
            ]
        },
    )()

    def fake_resolve_cli_notebook(*, notebook_path: str, source_format: object | None) -> object:
        assert notebook_path == "demo.Notebook"
        assert source_format is None
        return notebook

    monkeypatch.setattr(cells_commands, "resolve_cli_notebook", fake_resolve_cli_notebook)

    result = cli(["cells", "show", "demo.Notebook"], result_action="return_value")
    captured = capsys.readouterr()

    assert result is None
    assert not captured.err
    assert "index" in captured.out
    assert "alpha" in captured.out
    assert "markdown" in captured.out


def test_cells_show_rejects_both_selectors(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli(["cells", "show", "demo.Notebook", "--index", "1", "--id", "alpha"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 1
    assert not captured.out
    assert "Mutually exclusive arguments" in captured.err


def test_auth_status_reports_not_authenticated(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AAD", raising=False)

    def fake_has_cached_aad_token(*, env_value: str | None, cache_file: object | None = None) -> bool:
        del env_value, cache_file
        return False

    monkeypatch.setattr(auth_commands, "has_cached_aad_token", fake_has_cached_aad_token)

    with pytest.raises(CLIError) as exc_info:
        cli(["auth", "status"])

    captured = capsys.readouterr()
    assert not captured.out
    assert not captured.err
    assert "fabric-notebook auth login" in str(exc_info.value)


def test_global_debug_flag_is_forwarded_to_commands(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[bool] = []

    def fake_configure_logging(*, debug: bool) -> None:
        calls.append(debug)

    def fake_has_cached_aad_token(*, env_value: str | None, cache_file: object | None = None) -> bool:
        del env_value, cache_file
        return True

    monkeypatch.setattr(cli_main, "configure_logging", fake_configure_logging)
    monkeypatch.setattr(auth_commands, "has_cached_aad_token", fake_has_cached_aad_token)

    result = cli.meta(["--debug", "auth", "status"], result_action="return_value")
    captured = capsys.readouterr()

    assert result is None
    assert not captured.err
    assert "Authenticated via cached login" in captured.out
    assert calls == [True]
