from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.infrastructure import git_client as git
from app.infrastructure.workspace import WorkspaceError, get_repository_path
from app.models import Project, RepositoryImport
from app.repositories import repository_import_repository as imports
from app.schemas.repository_import import RepositoryImportRead
from app.services import repository_import_service as service
from app.services.project_service import ProjectNotFoundError

URL = "https://github.com/Nouzen6/ai-agent-learning"
HASH = "a" * 40


@pytest.fixture
def session(sqlite_engine, tmp_path, monkeypatch):
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    with Session(sqlite_engine) as db:
        with db.begin():
            db.add(Project(id=1, name="fixture", repo_url=URL))
        yield db


@pytest.fixture
def checkout(session, monkeypatch):
    def publish(url, project_id):
        assert not session.in_transaction()
        assert url == URL and project_id == 1
        with Session(session.get_bind()) as reader:
            row = imports.active_import(reader, project_id)
            assert row.repo_url == URL and row.finished_at is None
        path = get_repository_path(project_id)
        path.mkdir(parents=True)
        (path / "marker").write_bytes(b"keep")
        return path

    clone = Mock(side_effect=publish)
    monkeypatch.setattr(git, "clone_repository", clone)
    monkeypatch.setattr(git, "has_expected_origin", lambda path, url: url == URL)
    monkeypatch.setattr(git, "get_commit_hash", lambda path: HASH)
    monkeypatch.setattr(git, "get_current_branch", lambda path: "main")
    return clone


def test_import_model():
    table = RepositoryImport.__table__
    columns = table.c
    assert columns.id.primary_key and columns.id.identity is not None
    assert {c.name for c in columns if c.nullable} == {
        "commit_hash", "branch", "error_code", "finished_at"
    }
    assert columns.started_at.type.timezone and columns.finished_at.type.timezone
    assert {c.name: c.type.length for c in columns if hasattr(c.type, "length")} == {
        "repo_url": 2048, "status": 20, "commit_hash": 64, "branch": 255, "error_code": 64
    }
    fk, = columns.project_id.foreign_keys
    assert fk.target_fullname == "projects.id"
    assert set(RepositoryImportRead.model_fields) == set(columns.keys())


@pytest.mark.parametrize("values", [
    {"status": "unknown"}, {"status": "failed"}, {"status": "succeeded"},
    {"status": "importing", "branch": "main"},
    {"status": "importing", "finished_at": datetime.now(UTC)},
    {"status": "failed", "finished_at": datetime.now(UTC), "error_code": " "},
    {"status": "succeeded", "finished_at": datetime.now(UTC), "commit_hash": "abc"},
    {"status": "succeeded", "finished_at": datetime.now(UTC), "commit_hash": HASH,
     "error_code": "FAIL"},
])
def test_state_invariants(session, values):
    with pytest.raises(IntegrityError), session.begin():
        session.add(RepositoryImport(project_id=1, repo_url=URL, started_at=datetime.now(UTC), **values))


def test_history_is_stable_and_terminal_rows_are_immutable(session):
    with session.begin():
        first = imports.create_import(session, 1, URL)
        assert imports.active_import(session, 1).id == first.id
        imports.fail(session, first.id, "GIT_TIMEOUT")
        with pytest.raises(imports.InvalidImportTransitionError):
            imports.succeed(session, first.id, HASH, None)
        second = imports.create_import(session, 1, URL)
        with pytest.raises(ValueError):
            imports.succeed(session, second.id, "z" * 40, "main")
        imports.succeed(session, second.id, "b" * 64, None)
        with pytest.raises(imports.InvalidImportTransitionError):
            imports.fail(session, second.id, "ERR")
        with pytest.raises(imports.InvalidImportTransitionError):
            imports.succeed(session, second.id, HASH, "main")
        assert imports.latest_success(session, 1) is second
        assert imports.latest_import(session, 1) is second
        assert imports.get_import(session, first.id).error_code == "GIT_TIMEOUT"
        assert [r.id for r in imports.list_imports(session, 1)] == [second.id, first.id]
        assert imports.active_import(session, 1) is None
        assert imports.latest_import(session, 2) is None
        assert second.commit_hash == "b" * 64


def test_repository_does_not_commit(session):
    imports.create_import(session, 1, URL)
    session.rollback()
    assert imports.latest_import(session, 1) is None


@pytest.mark.parametrize("branch", ["main", None])
def test_import_snapshot_and_duplicate(session, checkout, monkeypatch, branch):
    monkeypatch.setattr(git, "get_current_branch", lambda path: branch)
    result = service.import_repository(session, 1)
    assert not session.in_transaction()
    assert result.status == "succeeded" and result.error_code is None
    assert (result.project_id, result.repo_url, result.commit_hash, result.branch) == (1, URL, HASH, branch)
    assert result.started_at.tzinfo == result.finished_at.tzinfo == UTC
    assert result.started_at <= result.finished_at
    assert service.check_import(session, result.id) == result
    with pytest.raises(service.RepositoryAlreadyImportedError):
        service.import_repository(session, 1)
    checkout.assert_called_once_with(URL, 1)


@pytest.mark.parametrize("project_id", [True, "1", 1.0, 0, -1])
def test_project_id_is_strict(session, checkout, project_id):
    with pytest.raises(ValueError):
        service.import_repository(session, project_id)
    checkout.assert_not_called()


def test_missing_project_and_unsafe_url(session, checkout):
    with pytest.raises(ProjectNotFoundError):
        service.import_repository(session, 2)
    with session.begin():
        session.get(Project, 1).repo_url = "https://user:fixture@github.com/a/b"
    with pytest.raises(git.InvalidRepositoryURLError):
        service.import_repository(session, 1)
    assert imports.latest_import(session, 1) is None
    checkout.assert_not_called()


@pytest.mark.parametrize(("exception", "code"), [
    (git.GitTimeoutError, "GIT_TIMEOUT"),
    (git.GitCommandError, "GIT_COMMAND_FAILED"),
    (git.GitNotInstalledError, "GIT_NOT_INSTALLED"),
    (git.EmptyRepositoryError, "EMPTY_REPOSITORY"),
    (WorkspaceError, "WORKSPACE_ERROR"),
])
def test_failure_commits_and_retry_keeps_history(session, checkout, exception, code):
    publish = checkout.side_effect
    checkout.side_effect = exception("sensitive fixture")
    result = service.import_repository(session, 1)
    assert result.status == "failed" and result.error_code == code
    assert result.finished_at is not None and result.commit_hash is None
    assert "sensitive" not in result.model_dump_json()
    with Session(session.get_bind()) as reader:
        assert imports.get_import(reader, result.id).error_code == code
    checkout.side_effect = publish
    success = service.import_repository(session, 1)
    assert success.status == "succeeded" and success.id != result.id
    assert [row.status for row in imports.list_imports(session, 1)] == ["succeeded", "failed"]


def test_directory_conflict_preserves_user_files(session):
    path = get_repository_path(1)
    path.mkdir(parents=True)
    (path / "notes").write_bytes(b"private")
    result = service.import_repository(session, 1)
    assert result.status == "failed" and result.error_code == "REPOSITORY_ALREADY_EXISTS"
    assert (path / "notes").read_bytes() == b"private"


def test_interrupted_import_is_not_expired_or_replaced(session, checkout):
    with session.begin():
        pending = imports.create_import(session, 1, URL)
        pending.started_at = datetime(2000, 1, 1, tzinfo=UTC)
        import_id = pending.id
    assert service.check_import(session, import_id).status == "importing"
    with pytest.raises(service.ImportInProgressError):
        service.import_repository(session, 1)
    checkout.assert_not_called()


@pytest.mark.parametrize("mismatch", ["origin", "hash", "branch"])
def test_inspection_detects_drift_without_modifying_history(session, checkout, monkeypatch, mismatch):
    result = service.import_repository(session, 1)
    if mismatch == "origin":
        monkeypatch.setattr(git, "has_expected_origin", lambda path, url: False)
    elif mismatch == "hash":
        monkeypatch.setattr(git, "get_commit_hash", lambda path: "b" * 40)
    else:
        monkeypatch.setattr(git, "get_current_branch", lambda path: None)
    with pytest.raises(service.RepositoryConsistencyError):
        service.check_import(session, result.id)
    assert (get_repository_path(1) / "marker").read_bytes() == b"keep"
    assert imports.get_import(session, result.id).commit_hash == HASH


@pytest.mark.parametrize("phase", ["before_commit", "after_commit"])
def test_final_commit_error_uses_independent_evidence(session, checkout, phase):
    publish = checkout.side_effect

    def fault(session):
        raise SQLAlchemyError("synthetic failure")

    def publish_with_fault(*args):
        path = publish(*args)
        event.listen(session, phase, fault, once=True)
        return path

    checkout.side_effect = publish_with_fault
    if phase == "before_commit":
        with pytest.raises(service.RepositoryConsistencyError):
            service.import_repository(session, 1)
        with Session(session.get_bind()) as reader:
            record = imports.active_import(reader, 1)
            assert record is not None
            with pytest.raises(service.RepositoryConsistencyError):
                service.check_import(session, record.id)
    else:
        assert service.import_repository(session, 1).status == "succeeded"
    assert not session.in_transaction()
    assert (get_repository_path(1) / "marker").read_bytes() == b"keep"


@pytest.mark.parametrize("phase", ["before_commit", "after_commit"])
def test_unconfirmed_reservation_cannot_start_download(session, checkout, phase):
    def fault(session):
        raise SQLAlchemyError("synthetic reservation failure")

    event.listen(session, phase, fault, once=True)
    if phase == "before_commit":
        with pytest.raises(service.RepositoryConsistencyError):
            service.import_repository(session, 1)
        checkout.assert_not_called()
        with Session(session.get_bind()) as reader:
            assert imports.latest_import(reader, 1) is None
    else:
        assert service.import_repository(session, 1).status == "succeeded"
        checkout.assert_called_once_with(URL, 1)


def test_wrong_origin_is_not_success(session, checkout, monkeypatch):
    monkeypatch.setattr(git, "has_expected_origin", lambda path, url: False)
    result = service.import_repository(session, 1)
    assert result.status == "failed" and result.error_code == "ORIGIN_MISMATCH"
    assert (get_repository_path(1) / "marker").read_bytes() == b"keep"


def test_caller_transaction_is_preserved(session, checkout):
    with session.begin():
        project = session.get(Project, 1)
        project.name = "caller update"
        with pytest.raises(ValueError, match="active transaction"):
            service.import_repository(session, 1)
        assert session.in_transaction()
        assert project.name == "caller update"
    checkout.assert_not_called()
