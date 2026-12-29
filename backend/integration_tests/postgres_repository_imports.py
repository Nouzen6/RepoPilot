"""Run explicitly with pytest integration_tests/postgres_repository_imports.py -v -s."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.infrastructure import git_client as git
from app.infrastructure.workspace import get_repository_path
from app.repositories import project_repository, repository_import_repository as imports
from app.services import repository_import_service as service
from integration_tests.postgres_concurrency import isolated_database

URL = "https://github.com/Nouzen6/ai-agent-learning"


@pytest.fixture(scope="module")
def database():
    with isolated_database() as (name, _, engine):
        yield name, engine


def test_migration_round_trip():
    with isolated_database() as (name, _, engine):
        def migrate(*args):
            result = subprocess.run(
                [sys.executable, "-m", "alembic", *args],
                env={**os.environ, "POSTGRES_DB": name},
                capture_output=True, timeout=30,
            )
            assert result.returncode == 0, args

        def revision():
            with engine.connect() as connection:
                return connection.scalar(text("SELECT version_num FROM alembic_version"))

        assert revision() == "0002"
        project = new_project(engine)
        migrate("downgrade", "0001")
        assert revision() == "0001"
        assert not inspect(engine).has_table("repository_imports")
        migrate("upgrade", "head")
        assert revision() == "0002"
        migrate("check")
        indexes = {i["name"]: i for i in inspect(engine).get_indexes("repository_imports")}
        assert indexes["ix_repository_imports_project_id"]["column_names"] == ["project_id", "id"]
        assert indexes["uq_repository_imports_active_project"]["unique"]
        with Session(engine) as session:
            assert project_repository.get_project(session, project).repo_url == URL

        def rejected(reason, **values):
            data = dict(project_id=project, status="importing", repo_url=URL)
            data.update(values)
            with pytest.raises(IntegrityError) as error, Session(engine) as session, session.begin():
                session.execute(text(
                    "INSERT INTO repository_imports "
                    "(project_id, repo_url, status, started_at, finished_at, commit_hash, error_code) "
                    "VALUES (:project_id, :repo_url, :status, now(), "
                    "CASE WHEN :finished THEN now() END, :commit_hash, :error_code)"
                ), {"commit_hash": None, "error_code": None, "finished": False, **data})
            assert error.value.orig.sqlstate == reason

        rejected("23503", project_id=-1)
        rejected("23514", status="invalid")
        rejected("23514", finished=True)
        rejected("23514", status="failed", finished=True)
        rejected("23514", status="succeeded", finished=True)
        rejected("23514", status="succeeded", finished=True, commit_hash="z" * 40)
        rejected("23514", repo_url="https://github.com/a/b?token=fixture")
        with Session(engine) as session, session.begin():
            imports.create_import(session, project, URL)
        rejected("23505")
        print("0002 -> 0001 -> 0002; check, FK, state, hash, URL and unique index verified")


def new_project(engine):
    with Session(engine) as session, session.begin():
        return project_repository.create_project(
            session, name="import test", repo_url=URL, language="Python"
        ).id


@pytest.fixture
def engine(database, monkeypatch, tmp_path):
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(git, "has_expected_origin", lambda path, url: url == URL)
    monkeypatch.setattr(git, "get_commit_hash", lambda path: "a" * 40)
    monkeypatch.setattr(git, "get_current_branch", lambda path: "main")
    return database[1]


def run_import(engine, project_id):
    with Session(engine) as session:
        return service.import_repository(session, project_id)


def test_one_admission_and_independent_projects(engine, monkeypatch):
    first, second = new_project(engine), new_project(engine)
    started, release = Event(), Event()
    together = Barrier(2, timeout=8)

    def clone(url, project_id):
        with Session(engine) as reader:
            assert imports.active_import(reader, project_id) is not None
            reader.execute(text("SELECT id FROM projects WHERE id=:id FOR UPDATE NOWAIT"),
                           {"id": project_id})
        if project_id == first:
            started.set()
            assert release.wait(8)
        together.wait()
        path = get_repository_path(project_id)
        path.mkdir(parents=True)

    monkeypatch.setattr(git, "clone_repository", clone)
    with ThreadPoolExecutor(max_workers=3) as pool:
        winner = pool.submit(run_import, engine, first)
        try:
            assert started.wait(8)
            duplicate = pool.submit(run_import, engine, first)
            with pytest.raises(service.ImportInProgressError):
                duplicate.result(timeout=5)
            other = pool.submit(run_import, engine, second)
        finally:
            release.set()
        for future in (winner, other):
            assert future.result(timeout=12).status == "succeeded"
    with Session(engine) as reader:
        for project_id in (first, second):
            record, = imports.list_imports(reader, project_id)
            assert record.status == "succeeded" and record.commit_hash == "a" * 40


def test_retry_in_new_session(engine, monkeypatch):
    project_id = new_project(engine)

    def timeout(*args):
        raise git.GitTimeoutError("fixture")

    monkeypatch.setattr(git, "clone_repository", timeout)
    failed = run_import(engine, project_id)
    assert failed.error_code == "GIT_TIMEOUT"
    monkeypatch.setattr(git, "clone_repository", lambda url, pid: get_repository_path(pid).mkdir(parents=True))
    success = run_import(engine, project_id)
    with Session(engine) as reader:
        rows = imports.list_imports(reader, project_id)
        assert [(r.id, r.status) for r in rows] == [(success.id, "succeeded"), (failed.id, "failed")]


@pytest.mark.parametrize("phase", ["before_commit", "after_commit"])
def test_uncertain_final_commit(engine, monkeypatch, phase):
    project_id = new_project(engine)
    path = get_repository_path(project_id)

    def fault(session):
        raise SQLAlchemyError("synthetic commit failure")

    with Session(engine) as session:
        def publish(url, pid):
            path.mkdir(parents=True)
            (path / "marker").write_bytes(b"keep")
            event.listen(session, phase, fault, once=True)

        monkeypatch.setattr(git, "clone_repository", publish)
        if phase == "before_commit":
            with pytest.raises(service.RepositoryConsistencyError):
                service.import_repository(session, project_id)
        else:
            assert service.import_repository(session, project_id).status == "succeeded"
    with Session(engine) as reader:
        record, = imports.list_imports(reader, project_id)
        assert record.status == ("importing" if phase == "before_commit" else "succeeded")
    assert (path / "marker").read_bytes() == b"keep"


def test_reservation_commit_ack_lost(engine, monkeypatch):
    project_id = new_project(engine)
    with Session(engine) as session:
        def fault(session):
            raise SQLAlchemyError("reservation callback failed")

        def clone(url, pid):
            assert not session.in_transaction()
            with Session(engine) as reader:
                assert imports.active_import(reader, pid) is not None
            get_repository_path(pid).mkdir(parents=True)

        monkeypatch.setattr(git, "clone_repository", clone)
        event.listen(session, "after_commit", fault, once=True)
        assert service.import_repository(session, project_id).status == "succeeded"
        assert not session.in_transaction()
