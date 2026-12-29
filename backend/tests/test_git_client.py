import os
import stat
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from app.infrastructure import git_client as git
from app.infrastructure.workspace import WorkspaceError, get_repository_path

URL = "https://github.com/Nouzen6/ai-agent-learning"


@pytest.fixture
def target(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    return get_repository_path(42)


def simulate_git(command, *, cwd, **kwargs):
    if "clone" in command:
        (cwd / ".git").mkdir()
        return subprocess.CompletedProcess(command, 0, "")
    if command[-1] == "HEAD^{commit}":
        return subprocess.CompletedProcess(command, 0, "a" * 40)
    assert command[-2:] == ["rev-parse", "--show-toplevel"]
    return subprocess.CompletedProcess(command, 0, str(cwd) + "\n")


@pytest.mark.parametrize("url", [URL, URL + ".git", "https://github.com/a/b.c_d-1"])
def test_clone_arguments_and_isolation(target, monkeypatch, url):
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0",
                "GIT_CONFIG_VALUE_0", "GIT_EXEC_PATH", "GIT_ASKPASS", "SSH_ASKPASS",
                "GIT_TEMPLATE_DIR", "GIT_CONFIG_PARAMETERS", "GIT_SSL_NO_VERIFY"):
        monkeypatch.setenv(key, "untrusted")
    runner = Mock(side_effect=simulate_git)
    monkeypatch.setattr(subprocess, "run", runner)
    assert git.clone_repository(url, 42) == target
    assert (target / ".git").is_dir()
    clone, query, head = runner.call_args_list
    assert head.args[0][-4:] == ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"]
    assert head.kwargs["cwd"] == clone.kwargs["cwd"]
    command, = clone.args
    assert isinstance(command, list) and command[0] == "git"
    assert command[-3:] == ["--", url, "."]
    for option in ("--no-recurse-submodules", "--template=", "--no-local",
                   "http.followRedirects=false", "core.hooksPath=/dev/null",
                   "core.fsmonitor=false", "credential.helper=", "core.symlinks=false"):
        assert option in command
    options = clone.kwargs
    assert options["cwd"].parent == target.parent
    assert options["capture_output"] and options["text"] and options["check"]
    assert not options.get("shell")
    assert 0 < query.kwargs["timeout"] < options["timeout"]
    env = options["env"]
    assert "untrusted" not in env.values()
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_ALLOW_PROTOCOL"] == "https"
    assert env["GIT_CEILING_DIRECTORIES"] == str(target.parent)


@pytest.mark.parametrize("url", [
    None, "", "repo", "C:/repo", "/repo", "file:///repo", "git@github.com:a/b.git",
    "git://github.com/a/b", "ssh://github.com/a/b", "http://github.com/a/b",
    "https://github.com.evil.test/a/b", "https://github.com:443/a/b",
    "https://user:secret@github.com/a/b", "https://github.com@evil.test/a/b",
    "https://[invalid/a/b", "https://github.com/a", "https://github.com/-a/b",
    "https://github.com/a/..", "https://github.com/a/.git", "https://github.com/a/%2e%2e",
    "https://github.com/a/b\\c", URL + "/", URL + "/tree/main", URL + "?x=1",
    URL + "?", URL + "#", URL + "#main", URL + "\n", " " + URL, URL + " --help",
])
def test_invalid_url_does_not_touch_disk_or_run_git(url, target, monkeypatch):
    runner = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    with pytest.raises(git.InvalidRepositoryURLError) as error:
        git.clone_repository(url, 42)
    assert "secret" not in str(error.value)
    assert not target.parent.exists()
    runner.assert_not_called()


@pytest.mark.parametrize("kind", ["empty", "directory", "file", "reservation"])
def test_existing_data_is_protected(target, kind, monkeypatch):
    runner = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    target.parent.mkdir(parents=True)
    path = target.with_name(".clone-42") if kind == "reservation" else target
    if kind == "file":
        path.write_bytes(b"keep")
    else:
        path.mkdir()
        if kind != "empty":
            (path / "notes").write_bytes(b"keep")
    with pytest.raises(git.RepositoryAlreadyExistsError):
        git.clone_repository(URL, 42)
    runner.assert_not_called()
    if kind == "empty":
        assert list(path.iterdir()) == []
    else:
        assert (path if kind == "file" else path / "notes").read_bytes() == b"keep"


@pytest.mark.parametrize(("cause", "expected"), [
    (subprocess.CalledProcessError(128, ["git"], stderr="private details"), git.GitCommandError),
    (subprocess.TimeoutExpired(["git"], 5, stderr="private details"), git.GitTimeoutError),
    (FileNotFoundError("private details"), git.GitNotInstalledError),
    (PermissionError("private details"), git.GitCommandError),
])
def test_failed_clone_is_clean_and_retryable(target, monkeypatch, cause, expected):
    def fail(command, *, cwd, **kwargs):
        (cwd / ".git").mkdir()
        pack = cwd / ".git" / "partial.pack"
        pack.write_bytes(b"partial")
        pack.chmod(stat.S_IREAD)
        raise cause

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(expected) as error:
        git.clone_repository(URL, 42)
    assert error.value.__cause__ is cause
    assert "private" not in str(error.value) and str(target) not in str(error.value)
    assert list(target.parent.iterdir()) == []
    monkeypatch.setattr(subprocess, "run", simulate_git)
    assert git.clone_repository(URL, 42) == target


def test_clone_without_working_tree_is_not_published(target, monkeypatch):
    monkeypatch.setattr(subprocess, "run", Mock(return_value=subprocess.CompletedProcess([], 0, "")))
    with pytest.raises(git.GitCommandError):
        git.clone_repository(URL, 42)
    assert list(target.parent.iterdir()) == []


def test_concurrent_clone_reserves_project_before_git_starts(target, monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def pause(command, **kwargs):
        if "clone" in command:
            started.set()
            assert release.wait(5)
        return simulate_git(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(git.clone_repository, URL, 42)
        try:
            assert started.wait(5)
            assert not target.exists()
            with pytest.raises(git.RepositoryAlreadyExistsError):
                git.clone_repository(URL, 42)
        finally:
            release.set()
        assert first.result(timeout=5) == target


def test_directory_created_during_clone_survives(target, monkeypatch):
    def racing_writer(command, **kwargs):
        if "clone" in command:
            target.mkdir()
            (target / "notes").write_bytes(b"keep")
        return simulate_git(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", racing_writer)
    with pytest.raises(git.RepositoryAlreadyExistsError):
        git.clone_repository(URL, 42)
    assert (target / "notes").read_bytes() == b"keep"
    assert list(target.parent.iterdir()) == [target]


def test_missing_directory_is_not_missing_git(target, monkeypatch):
    runner = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    assert not git.is_git_repository(target)
    with pytest.raises(WorkspaceError):
        git.get_commit_hash(target)
    runner.assert_not_called()


def test_plain_directory_and_invalid_metadata(tmp_path):
    assert not git.is_git_repository(tmp_path)
    (tmp_path / ".git").mkdir()
    assert not git.is_git_repository(tmp_path)
    with pytest.raises(git.GitCommandError):
        git.get_current_branch(tmp_path)


def test_local_git_branch_head_and_nested_directory(tmp_path, monkeypatch):
    root = tmp_path / "local repo"
    root.mkdir()

    def local_git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=RepoPilot Test", "-c", "user.email=test@example.invalid",
             "-c", "core.hooksPath=/dev/null", *args],
            cwd=root, env=git._git_environment(root), capture_output=True,
            text=True, check=True, timeout=10,
        ).stdout.strip()

    local_git("init", "--template=", "--initial-branch=fixture")
    local_git("commit", "--allow-empty", "--no-gpg-sign", "-m", "local fixture")
    expected = local_git("rev-parse", "HEAD")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "wrong"))
    assert git.is_git_repository(root)
    assert git.get_commit_hash(root) == expected
    assert git.get_current_branch(root) == "fixture"
    child = root / "ordinary"
    child.mkdir()
    assert not git.is_git_repository(child)
    with pytest.raises(git.GitCommandError):
        git.get_commit_hash(child)
    local_git("switch", "--detach", expected)
    assert git.get_current_branch(root) is None
    assert git.get_commit_hash(root) == expected


@pytest.mark.parametrize("with_commit", [False, True])
def test_clone_requires_resolvable_head(target, monkeypatch, with_commit):
    # Simulate only the transport. Git itself initializes and verifies the checkout.
    run = git._run

    def local_transport(cwd, *args, **kwargs):
        if args[0] != "clone":
            return run(cwd, *args, **kwargs)
        run(cwd, "init", "--template=", "--initial-branch=main")
        if with_commit:
            run(cwd, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--allow-empty", "--no-gpg-sign", "-m", "empty tree")

    monkeypatch.setattr(git, "_run", local_transport)
    if with_commit:
        assert git.clone_repository(URL, 42) == target
        assert git.get_commit_hash(target) == run(target, "rev-parse", "HEAD")
    else:
        with pytest.raises(git.EmptyRepositoryError):
            git.clone_repository(URL, 42)
        assert not target.exists()
        assert list(target.parent.iterdir()) == []


def test_redirected_git_directory_is_rejected(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "repository"
    root.mkdir()
    metadata = root / ".git"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(metadata))
    else:
        metadata.symlink_to(outside, target_is_directory=True)
    runner = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    with pytest.raises(WorkspaceError):
        git.get_commit_hash(root)
    runner.assert_not_called()
