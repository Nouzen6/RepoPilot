"""所有提交均位于 pytest 临时目录。身份只对当前命令生效，无需网络。"""

import subprocess
from hashlib import sha256

import pytest
from sqlalchemy.orm import Session

from app.infrastructure import git_client as git
from app.infrastructure.repository_scanner import ScanLimits, _classify, scan_repository
from app.infrastructure.workspace import get_repository_path
from app.models import Project
from app.repositories import repository_import_repository as imports
from app.services.repository_import_service import (
    RepositoryConsistencyError,
    RepositoryImportNotFoundError,
)
from app.services.repository_scan_service import ImportNotReadyError, scan_import

URL = "https://github.com/example/demo"


def local(root, *args, data=b""):
    return subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=/dev/null",
         "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        cwd=root, input=data, capture_output=True, timeout=10, check=True,
        env=git._git_environment(root),
    ).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    root = get_repository_path(1)
    root.mkdir(parents=True)
    local(root, "init", "--template=", "--initial-branch=fixture")
    local(root, "remote", "add", "origin", URL)
    return root


def commit(repo, files):
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    if files:
        local(repo, "add", "-f", "--", *files)
    local(repo, "commit", "--allow-empty", "-m", "snapshot")
    return local(repo, "rev-parse", "HEAD").decode().strip()


def scan(repo, oid, **limits):
    return scan_repository(repo, oid, project_id=1, import_id=7, limits=ScanLimits(**limits))


def test_fixed_commit_and_exact_bytes(repo):
    name = "src/中文 space/code.py"
    original = "中文\r\nlast\n".encode()
    a = commit(repo, {name: original, "copy.py": original})
    before = scan(repo, a)
    (repo / name).write_bytes(b"dirty")
    (repo / "untracked.py").write_bytes(b"untracked")
    local(repo, "add", "--", name)
    assert scan(repo, a) == before
    changed = original.replace(b"last", b"next")
    b = commit(repo, {name: changed})
    # 连 Git replace 也不允许改写数据库所指向的历史。
    local(repo, "replace", a, b)
    assert scan(repo, a) == before
    assert before.complete and before.commit_hash == a
    assert [f.relative_path for f in before.files] == ["copy.py", name]
    copy, old = before.files
    assert old.content_hash == copy.content_hash == sha256(original).hexdigest()
    assert old.line_count == 2 and old.filename == "code.py" and old.extension == ".py"
    assert local(repo, "cat-file", "blob", old.blob_id) == original
    after = scan(repo, b)
    assert after.commit_hash == b and after.accepted_count == 2
    new = after.files[1]
    assert new.size_bytes == old.size_bytes == len(original)
    assert new.content_hash == sha256(changed).hexdigest() != old.content_hash
    assert str(repo) not in before.model_dump_json() and "last" not in before.model_dump_json()


def test_types_filters_and_no_execution(repo):
    supported = ["a." + ext for ext in "js jsx ts tsx go java md sql toml yml yaml".split()]
    supported.extend(["Dockerfile", "requirements.txt", "src/main.py", "db.py", "alembic/env.py"])
    blocked = ["node_modules/a.js", ".venv/x.py", "venv/x.py", "build/helper.py",
               "__pycache__/test.py", ".pytest_cache/a.md", "src/.idea/c.yaml"]
    private = [".env", ".ENV.example", ".env.local.py", "credentials.yaml", "id_rsa",
               "private.key", "cert.pem.py", "storage.sqlite", "x.log", "secrets.toml"]
    files = {name: b"" for name in supported + blocked + private}
    files.update({
        "src/main.py": b"from pathlib import Path\nPath('executed').touch()\n",
        "a.md": b"\xef\xbb\xbfhello\rworld\r\n", "bad.py": b"\xffabc",
        "binary.py": b"head\0tail", "data.txt": b"other",
    })
    oid = commit(repo, files)
    # 在提交后配置外部过滤器，原始对象读取不能触发它。
    (repo / ".gitattributes").write_text("*.py filter=trap\n", encoding="ascii")
    local(repo, "config", "filter.trap.smudge", "touch executed")
    result = scan(repo, oid)
    assert result.complete and not (repo / "executed").exists()
    assert result.skipped_by_reason == {
        "excluded_directory": len(blocked), "sensitive": len(private),
        "unsupported_type": 1, "binary": 1, "unsupported_encoding": 1,
    }
    assert result.skipped_count + result.accepted_count == len(files)
    assert result.accepted_bytes == sum(len(files[name]) for name in supported)
    assert result.read_bytes == result.accepted_bytes + 13
    found = {f.relative_path: f for f in result.files}
    assert list(found) == sorted(supported)
    assert found["a.md"].content_hash == sha256(files["a.md"]).hexdigest()
    assert found["a.md"].line_count == 2
    assert found["Dockerfile"].line_count == found["Dockerfile"].size_bytes == 0
    assert found["requirements.txt"].language == "Requirements"


def test_link_and_gitlink(repo):
    # 用索引构造真实符号链接和子模块，不需要宿主机的符号链接创建权限。
    base = commit(repo, {})
    link = local(repo, "hash-object", "-w", "--stdin", data=b"../outside").strip().decode()
    for mode, oid, name in [("120000", link, "link.py"), ("160000", base, "dep.py")]:
        local(repo, "update-index", "--add", "--cacheinfo", mode, oid, name)
    result = scan(repo, commit(repo, {}))
    assert result.skipped_by_reason == {"symlink": 1, "submodule": 1}
    assert result.read_bytes == 0 and not result.files


@pytest.mark.parametrize("name", [
    b"../a.py", b"/a.py", b"a//b.py", b"dir\\a.py", b"C:/a.py", b"bad\n.py", b"CON.py",
])
def test_unsafe_tree_path(name):
    assert _classify(git.TreeEntry(b"100644", "a" * 40, name)) == "unsafe_path"


def test_file_size_and_exact_budgets(repo):
    size = 512 * 1024
    oid = commit(repo, {"a.py": b"x" * size, "b.py": b"y" * (size + 1)})
    result = scan(repo, oid, max_total_bytes=size, max_read_bytes=size)
    assert result.complete and result.skipped_by_reason == {"file_too_large": 1}
    assert result.read_bytes == result.accepted_bytes == size
    assert result.files[0].line_count == 1
    assert scan(repo, oid, max_files=1, max_file_bytes=size+1).limit_reason == "accepted_files"


@pytest.mark.parametrize(("setting", "value", "reason"), [
    ("max_files", 1, "accepted_files"), ("max_total_bytes", 5, "accepted_bytes"),
    ("max_entries", 1, "tree_entries"), ("max_tree_bytes", 1, "tree_bytes"),
    ("max_read_bytes", 5, "read_bytes"), ("timeout_seconds", 1e-9, "timeout"),
])
def test_incomplete_results(repo, setting, value, reason):
    oid = commit(repo, {"a.py": b"abc", "b.py": b"def"})
    full = scan(repo, oid, max_files=2, max_total_bytes=6, max_read_bytes=6, max_entries=2)
    assert full.complete and full.accepted_count == 2
    result = scan(repo, oid, **{setting: value})
    assert not result.complete and result.limit_reason == reason
    assert result.accepted_count < 2
    assert result.skipped_count == 0
    if setting == "max_read_bytes":
        assert result.read_bytes == 3


@pytest.mark.parametrize("oid", ["HEAD", "--help", "a" * 39, "b" * 40, "c" * 64, "a\nb"])
def test_invalid_or_missing_commit(repo, oid):
    with pytest.raises(git.GitCommandError):
        scan(repo, oid)


def test_not_a_repo_and_wrong_type(repo, tmp_path):
    with pytest.raises(git.GitCommandError):
        scan(tmp_path, "a" * 40)
    oid = commit(repo, {"a.py": b"x"})
    blob = local(repo, "rev-parse", f"{oid}:a.py").strip().decode()
    with pytest.raises(git.GitCommandError):
        scan(repo, blob)


def test_missing_blob_is_an_error_without_network(repo, monkeypatch):
    oid = commit(repo, {"a.py": b"blob"})
    blob = local(repo, "rev-parse", f"{oid}:a.py").strip().decode()
    # 只移动本测试创建的临时对象，模拟缺失的 blob。
    loose = repo / ".git" / "objects" / blob[:2] / blob[2:]
    loose.rename(repo / "unavailable")
    real = subprocess.Popen
    calls = []

    def guard(cmd, **kwargs):
        if "cat-file" in cmd or "ls-tree" in cmd:
            assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
            assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == ""
            calls.append(cmd)
        return real(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", guard)
    with pytest.raises(git.GitCommandError):
        scan(repo, oid)
    assert len(calls) == 2


def test_service_snapshot_without_open_transaction(repo, sqlite_engine, monkeypatch):
    a = commit(repo, {"file.py": b"old"})
    commit(repo, {"file.py": b"new"})
    with Session(sqlite_engine) as session:
        with pytest.raises(RepositoryImportNotFoundError):
            scan_import(session, 1)
        with session.begin():
            session.add(Project(id=1, name="fixture", repo_url=URL))
            session.flush()
            first = imports.create_import(session, 1, URL).id
        with pytest.raises(ImportNotReadyError):
            scan_import(session, first)
        with session.begin():
            imports.fail(session, first, "GIT_TIMEOUT")
            second = imports.create_import(session, 1, URL).id
            imports.succeed(session, second, a, "fixture")
        with pytest.raises(ImportNotReadyError):
            scan_import(session, first)
        original = git.open_snapshot

        def checked(*args, **kwargs):
            assert not session.in_transaction()
            return original(*args, **kwargs)

        monkeypatch.setattr(git, "open_snapshot", checked)
        result = scan_import(session, second)
        assert (result.project_id, result.import_id, result.commit_hash) == (1, second, a)
        assert result.files[0].content_hash == sha256(b"old").hexdigest()
        assert not session.in_transaction()
        local(repo, "remote", "set-url", "origin", URL + "-other")
        with pytest.raises(RepositoryConsistencyError):
            scan_import(session, second)


def test_alternates_rejected(repo):
    oid = commit(repo, {})
    (repo / ".git" / "objects" / "info" / "alternates").write_bytes(b"../elsewhere\n")
    with pytest.raises(git.GitCommandError):
        scan(repo, oid)


def test_rejected_files_still_consume_io_budget(repo):
    oid = commit(repo, {"a.py": b"x\0", "b.py": b"b\0", "c.py": b"user"})
    result = scan(repo, oid, max_read_bytes=4)
    assert not result.complete and result.limit_reason == "read_bytes"
    assert result.accepted_bytes == 0 and result.read_bytes == 4
    assert result.skipped_by_reason == {"binary": 2}
