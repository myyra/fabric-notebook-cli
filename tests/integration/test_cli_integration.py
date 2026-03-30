from __future__ import annotations

import pytest


@pytest.mark.integration
def test_integration_requires_notebook_path(pytestconfig: pytest.Config) -> None:
    notebook_path = pytestconfig.getoption("--integration-notebook-path")
    if not notebook_path:
        pytest.skip("Missing --integration-notebook-path for live integration tests")
