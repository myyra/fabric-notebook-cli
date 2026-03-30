"""Pytest configuration shared across the repository test suite."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    """Registers custom pytest options used by live integration tests."""
    group = parser.getgroup("integration")
    group.addoption(
        "--integration-notebook-path",
        action="store",
        default=None,
        help="Notebook path used by live Fabric integration tests.",
    )
