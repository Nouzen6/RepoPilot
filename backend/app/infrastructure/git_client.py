"""Non-interactive Git operations for public GitHub repositories."""

import os
import re
import shutil
import stat
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Timer
from time import monotonic
from typing import BinaryIO
from urllib.parse import urlsplit

from app.infrastructure.workspace import (
    WorkspaceError,
    check_path,
    ensure_workspace,
    get_repository_path,
)

QUERY_TIMEOUT = 10
CLONE_TIMEOUT = 120


class GitError(Exception):
    pass


class GitCommandError(GitError):
    pass


class EmptyRepositoryError(GitError):
    pass


class GitTimeoutError(GitError):
    pass


class GitNotInstalledError(GitError):
    pass


class InvalidRepositoryURLError(GitError):
    pass


class RepositoryAlreadyExistsError(GitError):
    pass


def validate_repository_url(url: str) -> None:
    error = InvalidRepositoryURLError("Expected a public GitHub HTTPS repository URL.")
    if not isinstance(url, str) or not url.isascii() or not url.isprintable():
        raise error
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise error from exc

    # Compare the original input too: urlsplit can discard whitespace and empty delimiters.
    if parts.netloc != "github.com" or url != "https://github.com" + parts.path:
        raise error
    match = re.fullmatch(r"/([a-zA-Z0-9-]{1,39})/([a-zA-Z0-9._-]+)", parts.path)
    if not match:
        raise error
    owner, name = match.groups()
    name = name.removesuffix(".git")
    if owner.startswith("-") or owner.endswith("-") or "--" in owner:
        raise error
    if not name.strip(".") or len(name) > 100 or name.lower() == ".git":
        raise error


def _git_environment(cwd: Path) -> dict[str, str]:
    # Keep OS essentials, excluding inherited Git overrides, askpass and proxy settings.
    allowed = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "PATHEXT"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https",
        GIT_CEILING_DIRECTORIES=str(cwd.parent),
    )
    return env


def _run(cwd: Path, *args: str, timeout: int = QUERY_TIMEOUT) -> str:
    check_path(cwd)
    if not cwd.is_dir():
        raise WorkspaceError("Git working directory does not exist.")
    command = [
        "git",
        "-c", "core.hooksPath=/dev/null",
        "-c", "core.fsmonitor=false",
        "-c", "core.symlinks=false",
        "-c", "credential.helper=",
        "-c", "http.followRedirects=false",
        *args,
    ]
    try:
        result = subprocess.run(
            command, cwd=cwd, env=_git_environment(cwd), capture_output=True,
            text=True, encoding="utf-8", errors="replace", check=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitTimeoutError("Git operation timed out.") from exc
    except FileNotFoundError as exc:
        if not cwd.is_dir():
            raise WorkspaceError("Git working directory does not exist.") from exc
        raise GitNotInstalledError("Git executable was not found.") from exc
    except (subprocess.CalledProcessError, OSError) as exc:
        raise GitCommandError("Git operation failed.") from exc
    return result.stdout.rstrip("\r\n")


def is_git_repository(path: Path) -> bool:
    """Only accept a standalone working tree rooted at this directory."""
    root = Path(path).absolute()
    check_path(root)
    if not root.is_dir():
        return False
    check_path(root / ".git")
    if not (root / ".git").is_dir():
        return False
    try:
        top = _run(root, "rev-parse", "--show-toplevel")
        return root.samefile(top)
    except GitCommandError as exc:
        if isinstance(exc.__cause__, subprocess.CalledProcessError):
            return False
        raise
    except OSError as exc:
        raise WorkspaceError("Cannot verify Git working tree.") from exc


def _repository_root(path: Path) -> Path:
    root = Path(path).absolute()
    if not root.is_dir():
        raise WorkspaceError("Git working directory does not exist.")
    if not is_git_repository(root):
        raise GitCommandError("Expected a Git working tree root.")
    return root


def get_commit_hash(path: Path) -> str:
    root = _repository_root(path)
    try:
        value = _run(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    except GitCommandError as exc:
        cause = exc.__cause__
        if isinstance(cause, subprocess.CalledProcessError) and cause.returncode == 1:
            raise EmptyRepositoryError("No valid HEAD commit.") from exc
        raise
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", value):
        raise GitCommandError("Invalid Git object ID.")
    return value


def has_expected_origin(path: Path, url: str) -> bool:
    validate_repository_url(url)
    root = _repository_root(path)
    return _run(root, "config", "--local", "--no-includes", "--get-all", "remote.origin.url") == url


def get_current_branch(path: Path) -> str | None:
    root = _repository_root(path)
    try:
        return _run(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    except GitCommandError as exc:
        cause = exc.__cause__
        if isinstance(cause, subprocess.CalledProcessError) and cause.returncode == 1:
            return None
        raise


def _retry_readonly_file(function, filename, error):
    """Git pack files can be read-only on Windows, even after a failed clone."""
    if os.name != "nt" or function is not os.unlink or not isinstance(error[1], PermissionError):
        raise error[1]
    path = Path(filename)
    check_path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise error[1]
    path.chmod(stat.S_IWRITE)
    path.unlink()


@contextmanager
def _reserve_clone(target: Path) -> Iterator[Path]:
    # Exclusive mkdir reserves this project across threads and processes.
    staging = target.with_name(f".clone-{target.name}")
    try:
        staging.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise RepositoryAlreadyExistsError("Clone already in progress.") from exc
    except OSError as exc:
        raise WorkspaceError("Cannot reserve clone directory.") from exc

    try:
        original = staging.lstat()
        published = False
        try:
            if target.exists():
                raise RepositoryAlreadyExistsError("Repository destination already exists.")
            yield staging
            check_path(staging)
            check_path(target)
            if not os.path.samestat(original, staging.lstat()):
                raise WorkspaceError("Clone directory changed.")
            if target.exists():
                raise RepositoryAlreadyExistsError("Repository destination already exists.")
            staging.rename(target)
            published = True
        finally:
            if not published:
                check_path(staging)
                if os.path.samestat(original, staging.lstat()):
                    shutil.rmtree(staging, onerror=_retry_readonly_file)
    except OSError as exc:
        raise WorkspaceError("Cannot finalize repository clone.") from exc


def clone_repository(url: str, project_id: int) -> Path:
    validate_repository_url(url)
    target = get_repository_path(project_id)
    ensure_workspace()
    with _reserve_clone(target) as staging:
        _run(
            staging, "clone", "--template=", "--no-recurse-submodules",
            "--no-local", "--", url, ".", timeout=CLONE_TIMEOUT,
        )
        get_commit_hash(staging)
    return target


class SnapshotLimitError(GitError):
    """达到预算时停止，调用方保留已处理的部分结果。"""


@contextmanager
def _snapshot_process(root: Path, deadline: float, *args: str) -> Iterator[subprocess.Popen]:
    # 扫描禁止所有传输协议、延迟取回对象和 replace 引用。只读管道不经过 shell。
    env = _git_environment(root)
    env.update(GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_OPTIONAL_LOCKS="0")
    command = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
               "-c", "core.symlinks=false", "-c", "credential.helper=",
               "-c", "http.followRedirects=false", *args]
    if monotonic() >= deadline:
        raise GitTimeoutError("Snapshot deadline exceeded.")
    try:
        proc = subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except FileNotFoundError as exc:
        if not root.is_dir():
            raise WorkspaceError("Repository directory missing.") from exc
        raise GitNotInstalledError("Git executable was not found.") from exc
    except OSError as exc:
        raise GitCommandError("Cannot start snapshot reader.") from exc

    # 只在循环里查时间无法打断阻塞的管道读取，定时器负责中止本次子进程。
    timer = Timer(max(0, deadline - monotonic()), proc.kill)
    timer.start()
    try:
        yield proc
        proc.stdin.close()
        if proc.wait(timeout=max(0, deadline - monotonic())):
            raise GitCommandError("Snapshot command failed.")
    except (OSError, subprocess.TimeoutExpired, GitCommandError) as exc:
        if monotonic() >= deadline or isinstance(exc, subprocess.TimeoutExpired):
            raise GitTimeoutError("Snapshot deadline exceeded.") from exc
        raise GitCommandError("Cannot read snapshot.") from exc
    finally:
        timer.cancel()
        timer.join()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()
        if not proc.stdin.closed:
            proc.stdin.close()


@dataclass(frozen=True)
class TreeEntry:
    mode: bytes
    oid: str
    path: bytes


def _tree_entries(stream: BinaryIO, max_bytes: int, max_entries: int) -> Iterator[TreeEntry]:
    # NUL 才是文件名分隔符。分块读取，畸形长路径也不能无限累积。
    pending = b""
    count = 0
    while chunk := stream.read1(min(65536, max_bytes + 1)):
        max_bytes -= len(chunk)
        if max_bytes < 0:
            raise SnapshotLimitError("tree_bytes")
        *rows, pending = (pending + chunk).split(b"\0")
        if len(pending) > 65536:
            raise SnapshotLimitError("path_bytes")
        for row in rows:
            count += 1
            if count > max_entries:
                raise SnapshotLimitError("tree_entries")
            if len(row) > 65536:
                raise SnapshotLimitError("path_bytes")
            header, sep, path = row.partition(b"\t")
            match = re.fullmatch(rb"([0-7]{6}) (?:blob|commit) ([a-f0-9]{40}|[a-f0-9]{64})", header)
            if not sep or not match:
                raise GitCommandError("Invalid Git tree entry.")
            yield TreeEntry(match[1], match[2].decode("ascii"), path)
    if pending:
        raise GitCommandError("Incomplete Git tree.")


class ObjectReader:
    """在同一 cat-file 进程内先查类型和长度，再按需读取 blob 原始字节。"""

    def __init__(self, process: subprocess.Popen):
        self.process = process

    def _request(self, command: str, oid: str, kind: str) -> int:
        if not isinstance(oid, str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", oid):
            raise GitCommandError("Expected a full Git object ID.")
        self.process.stdin.write(f"{command} {oid}\n".encode("ascii"))
        self.process.stdin.flush()
        header = self.process.stdout.readline(128)
        # 比较完整对象 ID，避免短哈希、同名引用、非提交或缺失对象混入。
        match = re.fullmatch(f"{oid} {kind} ([0-9]+)\n".encode("ascii"), header)
        if not match:
            raise GitCommandError("Git object missing or unexpected type.")
        return int(match[1])

    def verify_commit(self, oid: str) -> None:
        self._request("info", oid, "commit")

    def read_blob(self, oid: str, max_size: int, remaining: int) -> bytes | None:
        size = self._request("info", oid, "blob")
        if size > max_size:
            return None
        if size > remaining:
            raise SnapshotLimitError("read_bytes")
        if self._request("contents", oid, "blob") != size:
            raise GitCommandError("Git object size changed.")
        data = self.process.stdout.read(size)
        # 额外的 LF 属于 Git 协议，文件本身结尾的换行必须保留。
        if len(data) != size or self.process.stdout.read(1) != b"\n":
            raise GitCommandError("Incomplete blob.")
        return data


@contextmanager
def open_snapshot(
    path: Path, commit_hash: str, *, deadline: float, max_tree_bytes: int, max_entries: int
) -> Iterator[tuple[Iterator[TreeEntry], ObjectReader]]:
    """只读取指定提交。工作区文件、暂存区以及当前 HEAD 都不参与文件选择。"""
    if monotonic() >= deadline:
        raise GitTimeoutError("Snapshot deadline exceeded.")
    metadata = path.absolute() / ".git"
    objects = metadata / "objects"
    for item in (metadata / "config", metadata / "HEAD", objects, objects / "pack",
                 objects / "info" / "alternates", metadata / "commondir"):
        check_path(item)
        if item.name in {"alternates", "commondir"} and item.exists():
            raise GitCommandError("External object stores are not supported.")
    root = _repository_root(path)
    with _snapshot_process(root, deadline, "cat-file", "--batch-command") as batch:
        reader = ObjectReader(batch)
        reader.verify_commit(commit_hash)
        with _snapshot_process(root, deadline, "ls-tree", "-r", "-z", "--full-tree",
                               commit_hash, "--") as tree:
            yield _tree_entries(tree.stdout, max_tree_bytes, max_entries), reader
