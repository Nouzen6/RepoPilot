import os
import stat
from pathlib import Path

import pytest

from app.infrastructure.workspace import (
    WorkspaceError,
    ensure_workspace,
    get_repository_path,
    get_workspace_root,
)


@pytest.fixture
def root(tmp_path, monkeypatch):
    path = tmp_path / "nested" / "workspace"
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", str(path))
    return path


def test_default_is_project_relative_and_independent_of_database(tmp_path, monkeypatch):
    monkeypatch.delenv("REPOPILOT_WORKSPACE_ROOT", raising=False)
    monkeypatch.setenv("POSTGRES_HOST_PORT", "invalid")
    monkeypatch.chdir(tmp_path)
    assert get_workspace_root() == Path(__file__).resolve().parents[2] / "workspace"


def test_paths_do_not_create_directories(root, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert get_workspace_root() == root
    assert get_repository_path(1) == root / "repositories" / "1"
    assert get_repository_path(23) == root / "repositories" / "23"
    assert not root.parent.exists()


def test_ensure_workspace_preserves_existing_contents(root):
    assert ensure_workspace() == root
    assert (root / "repositories").is_dir()
    repo = get_repository_path(1)
    assert not repo.exists()
    repo.mkdir()
    marker = repo / "notes"
    marker.write_bytes(b"keep")
    ensure_workspace()
    assert marker.read_bytes() == b"keep"


@pytest.mark.parametrize("project_id", [True, False, 0, -1, "1", "../2", 1.0, None])
def test_invalid_project_id(root, project_id):
    with pytest.raises(WorkspaceError):
        get_repository_path(project_id)
    assert not root.exists()


@pytest.mark.parametrize("value", ["", "relative", "../outside"])
def test_relative_override_is_rejected(monkeypatch, value):
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", value)
    with pytest.raises(WorkspaceError):
        get_workspace_root()


def test_parent_traversal_is_rejected(root, monkeypatch):
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", str(root / ".." / "outside"))
    with pytest.raises(WorkspaceError):
        ensure_workspace()


def test_existing_file_is_preserved(root):
    root.mkdir(parents=True)
    marker = root / "repositories"
    marker.write_bytes(b"keep")
    with pytest.raises(WorkspaceError):
        ensure_workspace()
    assert marker.read_bytes() == b"keep"


@pytest.mark.parametrize("component", ["parent", "workspace", "repositories", "project"])
def test_linked_components_cannot_redirect_operations(root, tmp_path, component):
    outside = tmp_path / "outside"
    outside.mkdir()
    link = {
        "parent": root.parent,
        "workspace": root,
        "repositories": root / "repositories",
        "project": root / "repositories" / "1",
    }[component]
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(WorkspaceError):
        get_repository_path(1)
    if component != "project":
        with pytest.raises(WorkspaceError):
            ensure_workspace()
    assert list(outside.iterdir()) == []


def test_symlink_mode_is_rejected_even_without_a_live_target(root, monkeypatch):
    # Windows can require extra privileges for symlinks. Simulate lstat only.
    original = Path.lstat

    def lstat(path):
        if path == root:
            return os.stat_result((stat.S_IFLNK,) + (0,) * 9)
        return original(path)

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(WorkspaceError):
        get_workspace_root()
