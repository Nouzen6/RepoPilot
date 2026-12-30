"""本地 Git 快照 + 隔离 SQLite。测试不需要 GitHub、开发库或真实工作区。"""

import subprocess
from hashlib import sha256

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.infrastructure import git_client as git
from app.infrastructure.repository_scanner import ScanLimits
from app.infrastructure.workspace import get_repository_path
from app.models import Project
from app.repositories import repository_import_repository as imports
from app.services import code_analysis_service as service
from app.services.repository_import_service import (
    RepositoryConsistencyError,
    RepositoryImportNotFoundError,
)
from app.services.repository_scan_service import ImportNotReadyError

URL = "https://github.com/example/analysis"


def local(repo, *args):
    env = git._git_environment(repo)
    env["GIT_ALLOW_PROTOCOL"] = ""
    return subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=/dev/null",
         "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        cwd=repo, env=env, capture_output=True, timeout=10, check=True,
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
    for name, data in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    local(repo, "add", "-f", "--", *files)
    local(repo, "commit", "-m", "fixture")
    return local(repo, "rev-parse", "HEAD").strip().decode()


def record(session, oid=None):
    with session.begin():
        session.add(Project(id=1, name="demo", repo_url=URL))
        session.flush()
        key = imports.create_import(session, 1, URL).id
        if oid:
            imports.succeed(session, key, oid, "fixture")
    return key


def test_fixed_commits_and_single_read(repo, sqlite_engine, monkeypatch):
    original = b"\xef\xbb\xbfdef foo(): pass\r\n"
    changed = original + b"def bar(): pass\r\n"
    a = commit(repo, {"src/中文 demo.py": original})
    with Session(sqlite_engine) as session:
        key = record(session, a)
        calls = []
        read = git.ObjectReader.read_blob
        parse = service.PythonWorker.parse

        def checked_read(reader, oid, *args):
            assert not session.in_transaction()
            calls.append(oid)
            return read(reader, oid, *args)

        def checked_parse(*args):
            assert not session.in_transaction()
            return parse(*args)

        monkeypatch.setattr(git.ObjectReader, "read_blob", checked_read)
        monkeypatch.setattr(service.PythonWorker, "parse", checked_parse)
        before = service.analyze_import(session, key)
        first, = before.files
        assert calls == [first.blob_id]
        assert first.content_hash == sha256(original).hexdigest()
        assert [s.name for s in first.structure.symbols] == ["foo"]
        assert first.relative_path == "src/中文 demo.py"
        assert before.commit_hash == a and before.status == "succeeded"
        (repo / first.relative_path).write_bytes(changed)
        (repo / "untracked.py").write_bytes(b"def invisible(): pass")
        dirty = local(repo, "status", "--porcelain")
        assert service.analyze_import(session, key) == before
        assert local(repo, "status", "--porcelain") == dirty
        b = commit(repo, {first.relative_path: changed})
        assert service.analyze_import(session, key) == before
        assert not session.in_transaction()
    # 每个项目只允许一条成功记录，B 使用另一个隔离数据库，保留 A 的历史。
    second = create_engine("sqlite+pysqlite://")
    try:
        Base.metadata.create_all(second)
        with Session(second) as session:
            current = service.analyze_import(session, record(session, b))
            new, = current.files
            assert current.commit_hash == b and b != a
            assert new.content_hash == sha256(changed).hexdigest()
            assert new.blob_id != first.blob_id
            assert [s.name for s in new.structure.symbols] == ["foo", "bar"]
    finally:
        second.dispose()


def test_mixed_repo_no_execution_or_import(repo, tmp_path, sqlite_engine):
    # 写入标记的表达式在模块、装饰器、参数默认值中均不得执行。
    marker = tmp_path / "executed"
    call = f"Path({str(marker)!r}).touch()"
    source = f'''from pathlib import Path
{call}
import missing_target, sys
@{call}
async def outer(a={call}):
    def nested(): pass
class C:
    async def run(self): pass
'''
    oid = commit(repo, {
        "a.py": b"def invalid_marker(:", "b.py": source.encode(), "empty.py": b"",
        "x.md": b"hello", ".env.py": b"hidden", "build/ignore.py": b"pass",
        "binary.py": b"\x00", "invalid.py": b"\xff", "ignored.txt": b"pass",
    })
    with Session(sqlite_engine) as session:
        result = service.analyze_import(session, record(session, oid))
    assert result.status == "partial"
    assert (result.python_file_count, result.parsed_count, result.failed_count) == (3, 2, 1)
    assert result.skipped_count == 6
    assert result.skipped_by_reason == {
        "sensitive": 1, "excluded_directory": 1, "non_python": 1, "binary": 1,
        "unsupported_encoding": 1, "unsupported_type": 1,
    }
    assert (result.class_count, result.function_count, result.method_count,
            result.nested_function_count, result.async_count) == (1, 1, 1, 1, 2)
    assert result.import_statement_count == 2
    bad, good, empty = result.files
    assert bad.structure.error_code == "syntax_error" and bad.structure.error_line == 1
    assert "invalid_marker" not in result.model_dump_json()
    assert good.structure.imports[1].name == "missing_target"
    assert not empty.structure.symbols and not marker.exists()


def test_reject_missing_pending_failed_and_active_transaction(sqlite_engine):
    with Session(sqlite_engine) as session:
        with pytest.raises(RepositoryImportNotFoundError):
            service.analyze_import(session, 42)
        key = record(session)
        with pytest.raises(ImportNotReadyError):
            service.analyze_import(session, key)
        with session.begin():
            imports.fail(session, key, "GIT_TIMEOUT")
            with pytest.raises(ValueError):
                service.analyze_import(session, key)
            assert session.in_transaction()
        with pytest.raises(ImportNotReadyError):
            service.analyze_import(session, key)
        assert not session.in_transaction()


def test_wrong_origin_and_missing_commit(repo, sqlite_engine):
    commit(repo, {"a.py": b"pass"})
    with Session(sqlite_engine) as session:
        key = record(session, "a" * 40)
        with pytest.raises(git.GitCommandError):
            service.analyze_import(session, key)
        local(repo, "remote", "set-url", "origin", URL + "-other")
        with pytest.raises(RepositoryConsistencyError):
            service.analyze_import(session, key)


def test_hash_mismatch_is_not_syntax(repo, sqlite_engine, monkeypatch):
    oid = commit(repo, {"a.py": b"pass"})
    scan = service.scan_import

    def tampered(*args, **kwargs):
        result = scan(*args, **kwargs)
        result.files[0].content_hash = "0" * 64
        return result

    monkeypatch.setattr(service, "scan_import", tampered)
    with Session(sqlite_engine) as session, pytest.raises(RepositoryConsistencyError):
        service.analyze_import(session, record(session, oid))


def test_scan_and_analysis_budgets(repo, sqlite_engine, monkeypatch):
    oid = commit(repo, {"a.py": b"pass", "b.py": b"pass"})
    with Session(sqlite_engine) as session:
        key = record(session, oid)
        limited = service.analyze_import(session, key, limits=ScanLimits(max_files=1))
        assert limited.status == "incomplete" and limited.limit_reason == "accepted_files"
        assert limited.parsed_count == 1
        monkeypatch.setattr(service, "MAX_TOTAL_RESULT_BYTES", 1)
        result = service.analyze_import(session, key)
        assert result.status == "incomplete" and result.limit_reason == "analysis_output_limit"
        assert result.skipped_by_reason == {"not_analyzed": 2}
        monkeypatch.setattr(service, "ANALYSIS_TIMEOUT", 0)
        result = service.analyze_import(session, key)
        assert result.status == "incomplete" and result.limit_reason == "analysis_timeout"


@pytest.mark.parametrize(("files", "status", "reason"), [
    ({"empty.md": b""}, "succeeded", None),
    ({"bad.py": b"def ?"}, "failed", None),
    ({"deep.py": b"1+" * 150 + b"1", "ok.py": b""}, "incomplete", "depth_limit"),
])
def test_status(repo, sqlite_engine, files, status, reason):
    oid = commit(repo, files)
    with Session(sqlite_engine) as session:
        result = service.analyze_import(session, record(session, oid))
        assert result.status == status and result.limit_reason == reason
        if reason:
            assert result.failed_count == result.parsed_count == 1
