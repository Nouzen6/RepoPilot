"""显式运行 pytest integration_tests/postgres_import_api.py -v -s。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from app.infrastructure import git_client as git
from app.infrastructure.workspace import get_repository_path
from app.repositories import repository_import_repository as imports
from integration_tests.postgres_concurrency import live

URL = "https://github.com/Nouzen6/ai-agent-learning"
HASH = "c" * 40


@pytest.fixture
def project(live, tmp_path, monkeypatch):
    # 复用已有的临时 PostgreSQL 和 Uvicorn，隔离仓库目录与 Git 网络操作。
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    monkeypatch.setattr(git, "has_expected_origin", lambda path, url: url == URL)
    monkeypatch.setattr(git, "get_commit_hash", lambda path: HASH)
    monkeypatch.setattr(git, "get_current_branch", lambda path: "main")
    code, row = live.request("POST", "/projects", {"name": "audit", "repo_url": URL})
    assert code == 201
    return row["id"]


def test_simultaneous_http_imports(live, project, monkeypatch):
    started, release = Event(), Event()
    path = f"/projects/{project}/imports"

    def hold_clone(url, project_id):
        started.set()
        assert release.wait(10)
        get_repository_path(project_id).mkdir(parents=True)

    clone = Mock(side_effect=hold_clone)
    monkeypatch.setattr(git, "clone_repository", clone)
    # 第一条请求停在下载阶段，第二条请求必须在放行之前返回冲突。
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(live.request, "POST", path)
        try:
            assert started.wait(5)
            code, history = live.request("GET", path)
            pending, = history
            assert code == 200 and pending["status"] == "importing"
            assert live.request("GET", f"/imports/{pending['id']}") == (200, pending)
            duplicate = workers.submit(live.request, "POST", path)
            assert duplicate.result(timeout=5) == (409, {"detail": "Import already in progress"})
            assert not first.done()
        finally:
            release.set()
        code, completed = first.result(timeout=8)
    assert code == 201 and completed["status"] == "succeeded"
    clone.assert_called_once_with(URL, project)
    with Session(live.engine) as reader:
        row, = imports.list_imports(reader, project)
        assert row.id == completed["id"] == pending["id"]
        assert row.status == "succeeded" and row.commit_hash == HASH


def test_failed_http_import_is_durable_and_retryable(live, project, monkeypatch):
    path = f"/projects/{project}/imports"

    def timeout(url, project_id):
        raise git.GitTimeoutError("sensitive Git output")

    monkeypatch.setattr(git, "clone_repository", timeout)
    code, failed = live.request("POST", path)
    assert code == 201 and failed["status"] == "failed"
    assert failed["error_code"] == "GIT_TIMEOUT"
    assert "sensitive" not in str(failed)
    with Session(live.engine) as reader:
        row = imports.get_import(reader, failed["id"])
        assert row.status == "failed" and row.error_code == "GIT_TIMEOUT"

    def publish(url, project_id):
        get_repository_path(project_id).mkdir(parents=True)

    monkeypatch.setattr(git, "clone_repository", publish)
    code, retry = live.request("POST", path)
    assert code == 201 and retry["id"] > failed["id"]
    assert retry["status"] == "succeeded" and retry["commit_hash"] == HASH
    assert live.request("GET", path) == (200, [retry, failed])
    assert live.request("GET", f"/imports/{failed['id']}") == (200, failed)
    with Session(live.engine) as reader:
        rows = imports.list_imports(reader, project)
        assert [(r.id, r.status) for r in rows] == [(retry["id"], "succeeded"), (failed["id"], "failed")]
