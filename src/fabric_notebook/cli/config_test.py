from pathlib import Path

import pytest

from fabric_notebook.cli.config import ConfigError, load_config, resolve_workspace_root


def test_load_config_defaults(tmp_path: Path) -> None:
    config_path = tmp_path / ".fabric-notebook.yml"
    config_path.write_text("workspace_name: my-workspace\n", encoding="utf-8")

    config = load_config(config_path)

    assert config.workspace_name == "my-workspace"
    assert config.workspace_dir is None


def test_load_config_accepts_workspace_dir(tmp_path: Path) -> None:
    config_path = tmp_path / ".fabric-notebook.yml"
    config_path.write_text("workspace_name: my-workspace\nworkspace_dir: nested/project\n", encoding="utf-8")

    config = load_config(config_path)

    assert config.workspace_name == "my-workspace"
    assert config.workspace_dir == "nested/project"


def test_load_config_requires_workspace_name(tmp_path: Path) -> None:
    config_path = tmp_path / ".fabric-notebook.yml"
    config_path.write_text("{}", encoding="utf-8")

    with pytest.raises(ConfigError, match="workspace_name"):
        load_config(config_path)


def test_load_config_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Config file not found"):
        load_config(tmp_path / ".fabric-notebook.yml")


def test_resolve_workspace_root_defaults_to_repository_root(tmp_path: Path) -> None:
    config_path = tmp_path / ".fabric-notebook.yml"
    config_path.write_text("workspace_name: my-workspace\n", encoding="utf-8")

    config = load_config(config_path)

    assert resolve_workspace_root(repository_root=tmp_path, config=config) == tmp_path.resolve()


def test_resolve_workspace_root_uses_workspace_dir(tmp_path: Path) -> None:
    workspace_dir = tmp_path / "nested" / "project"
    workspace_dir.mkdir(parents=True)
    config_path = tmp_path / ".fabric-notebook.yml"
    config_path.write_text("workspace_name: my-workspace\nworkspace_dir: nested/project\n", encoding="utf-8")

    config = load_config(config_path)

    assert resolve_workspace_root(repository_root=tmp_path, config=config) == workspace_dir.resolve()


def test_resolve_workspace_root_rejects_escape(tmp_path: Path) -> None:
    config_path = tmp_path / ".fabric-notebook.yml"
    config_path.write_text("workspace_name: my-workspace\nworkspace_dir: ../outside\n", encoding="utf-8")

    config = load_config(config_path)

    with pytest.raises(ConfigError, match="resolves outside the repository root"):
        resolve_workspace_root(repository_root=tmp_path, config=config)
