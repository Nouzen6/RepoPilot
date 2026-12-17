"""Opt-in PostgreSQL integration tests. Pass this file to pytest explicitly."""

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection
from pathlib import Path
from uuid import uuid4

import pytest
import uvicorn
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import get_db, get_engine
from app.main import app
from app.repositories import project_repository, task_repository

BACKEND = Path(__file__).resolve().parents[1]
ROUNDS = range(1, 11)
WAIT = 4
HTTP_TIMEOUT = 12


def wait_until(check, label):
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.02)
    pytest.fail(f"Timed out waiting for {label}")


@dataclass
class Harness:
    engine: Engine
    port: int
    application_name: str

    def request(self, method, path, payload=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=HTTP_TIMEOUT)
        try:
            body = None if payload is None else json.dumps(payload)
            headers = {} if body is None else {"Content-Type": "application/json"}
            connection.request(method, path, body, headers)
            reply = connection.getresponse()
            return reply.status, json.loads(reply.read().decode("utf-8"))
        finally:
            connection.close()

    def rows(self, sql, **parameters):
        with self.engine.connect() as connection:
            return connection.execute(text(sql), parameters).mappings().all()

    def task(self, task_id):
        row, = self.rows(
            "SELECT id, project_id, title, description, status FROM tasks WHERE id=:id",
            id=task_id,
        )
        return dict(row)

    def activity(self):
        return self.rows(
            "SELECT pid, state, wait_event_type, wait_event, query "
            "FROM pg_stat_activity WHERE datname=current_database() "
            "AND application_name=:app ORDER BY pid", app=self.application_name,
        )

    def lock_waiters(self, count):
        def check():
            waits = [
                (row["pid"], row["wait_event"]) for row in self.activity()
                if row["wait_event_type"] == "Lock" and "FOR UPDATE" in row["query"].upper()
            ]
            return waits if len(waits) >= count else None

        return wait_until(check, f"{count} PostgreSQL FOR UPDATE lock waiters")

    def new_project(self, title):
        code, project = self.request("POST", "/projects", {
            "name": title, "repo_url": f"https://example.com/{title}",
        })
        assert code == 201 and project["language"] == "Python"
        assert type(project["id"]) is int and project["id"] > 0
        return project

    def new_task(self, project_id, title, running=False):
        code, task = self.request("POST", "/tasks", {
            "project_id": project_id, "title": title, "description": "audit fixture",
        })
        assert code == 201 and task["status"] == "pending"
        assert type(task["id"]) is int and task["id"] > 0
        if running:
            code, updated = self.patch(task, "running")
            assert (code, updated) == (200, {**task, "status": "running"})
            return updated
        return task

    def patch(self, task, status):
        return self.request("PATCH", f"/tasks/{task['id']}/status", {"status": status})


@contextmanager
def isolated_database():
    source = get_engine()
    url = source.url
    if url.host != "127.0.0.1" or url.database != "repopilot":
        pytest.fail("PostgreSQL audit only creates scratch databases on local RepoPilot.")
    name = "repopilot_concurrency_audit_" + uuid4().hex
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT",
                          hide_parameters=True)
    scratch = create_engine(url.set(database=name), hide_parameters=True)
    quoted = admin.dialect.identifier_preparer.quote(name)
    created = False
    try:
        with admin.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == "postgres"
            assert not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname=:n"), {"n": name})
            connection.execute(text(f"CREATE DATABASE {quoted}"))
            created = True
        migration = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND,
            env={**os.environ, "POSTGRES_DB": name}, capture_output=True, timeout=25,
        )
        assert migration.returncode == 0, f"Scratch migration exit {migration.returncode}"
        with scratch.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == name
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0001"
        print(f"SCRATCH_CREATED {name}; Alembic=0001")
        yield name, url, scratch
    finally:
        scratch.dispose()
        try:
            if created:
                assert name != url.database and re.fullmatch(r"repopilot_concurrency_audit_[0-9a-f]{32}", name)
                with admin.connect() as connection:
                    assert connection.scalar(text("SELECT current_database()")) == "postgres"
                    connection.execute(text(f"DROP DATABASE {quoted}"))
                    assert not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname=:n"), {"n": name})
                print("SCRATCH_REMOVED verified")
        finally:
            admin.dispose()
            source.dispose()


@pytest.fixture(scope="module")
def live():
    with isolated_database() as (name, url, scratch):
        app_name = "repopilot_audit_" + uuid4().hex
        engine = create_engine(
            url.set(database=name), pool_size=8, max_overflow=0, pool_timeout=4,
            hide_parameters=True, pool_pre_ping=True,
            connect_args={"application_name": app_name,
                          "options": "-c lock_timeout=7000 -c statement_timeout=9000"},
        )
        events = Counter()
        events_lock = threading.Lock()

        @event.listens_for(engine, "checkout")
        def checkout(*_):
            with events_lock:
                events["checkout"] += 1

        @event.listens_for(engine, "checkin")
        def checkin(*_):
            with events_lock:
                events["checkin"] += 1

        def override():
            with Session(engine) as session:
                yield session

        with pytest.MonkeyPatch.context() as patch:
            patch.setitem(app.dependency_overrides, get_db, override)
            try:
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    port = listener.getsockname()[1]
                    server = uvicorn.Server(uvicorn.Config(
                        app, host="127.0.0.1", port=port, access_log=False,
                        timeout_graceful_shutdown=6,
                    ))
                    thread = threading.Thread(
                        target=server.run, kwargs={"sockets": [listener]}, daemon=True
                    )
                    thread.start()
                    harness = Harness(scratch, port, app_name)
                    try:
                        wait_until(lambda: server.started, "Uvicorn startup")
                        print(f"UVICORN 127.0.0.1:{port}")
                        assert harness.request("GET", "/projects") == (200, [])
                        assert harness.request("GET", "/tasks") == (200, [])
                        yield harness
                    finally:
                        server.should_exit = True
                        thread.join(timeout=HTTP_TIMEOUT)
                        assert not thread.is_alive(), "Uvicorn did not stop"
                with socket.socket() as probe:
                    probe.settimeout(1)
                    assert probe.connect_ex(("127.0.0.1", port)) != 0
                snapshot = harness.activity()
                assert all(row["state"] == "idle" for row in snapshot), snapshot
                assert engine.pool.checkedout() == 0
                assert events["checkout"] == events["checkin"] > 0
                print(f"POOL checked_out=0; events={dict(events)}; idle_before_dispose={len(snapshot)}")
            finally:
                engine.dispose()
        wait_until(lambda: not harness.activity(), "all server DB connections to close")
        projects, = harness.rows("SELECT count(*) AS n FROM projects")
        states = {row["status"]: row["n"] for row in harness.rows(
            "SELECT status, count(*) AS n FROM tasks GROUP BY status ORDER BY status"
        )}
        print(f"FINAL scratch projects={projects['n']}; tasks_by_status={states}; Uvicorn closed; DB sessions=0")


@pytest.fixture(scope="module")
def project(live):
    return live.new_project("lock-fixture")


def test_eight_http_operations_and_strict_ids(live, project):
    assert live.request("GET", "/health") == (200, {"status": "ok"})
    assert live.request("GET", f"/projects/{project['id']}") == (200, project)
    listed = live.request("GET", "/projects?limit=1")
    assert listed[0] == 200 and len(listed[1]) == 1
    assert live.request("GET", "/projects?limit=0")[0] == 422
    assert live.request("GET", "/projects/2147483647") == (404, {"detail": "Project not found"})
    before = live.request("GET", "/tasks")
    assert before[0] == 200
    payload = {"title": "contract", "description": "strict ID fixture"}
    for value in (True, str(project["id"]), float(project["id"])):
        code, error = live.request("POST", "/tasks", {**payload, "project_id": value})
        assert code == 422 and error["detail"][0]["loc"] == ["body", "project_id"]
    assert live.request("POST", "/tasks", {**payload, "project_id": 2147483647}) == (
        404, {"detail": "Project not found"},
    )
    assert live.request("GET", "/tasks") == before
    task = live.new_task(project["id"], "contract-task")
    assert live.request("GET", f"/tasks/{task['id']}") == (200, task)
    assert live.request("GET", "/tasks") == (200, [*before[1], task])
    assert live.request("GET", "/tasks/2147483647") == (404, {"detail": "Task not found"})
    assert live.request("GET", "/tasks/abc")[0] == 422
    assert live.patch(task, "unknown")[0] == 422
    assert live.patch(task, "succeeded") == (409, {"detail": "Cannot transition from pending to succeeded"})
    assert live.task(task["id"]) == task
    assert live.patch(task, "running") == (200, {**task, "status": "running"})
    assert live.request("GET", f"/tasks/{task['id']}") == (200, live.task(task["id"]))
    print(f"CONTRACT eight operations; strict invalid requests left task list unchanged; before={len(before[1])}")


def lock_task(connection, task):
    connection.execute(text("SELECT id FROM tasks WHERE id=:id FOR UPDATE"), {"id": task["id"]})


def synchronized_patch(live, gate, task, target):
    gate.wait()
    return live.patch(task, target)


def same_row_race(live, task, targets):
    gate = threading.Barrier(3, timeout=WAIT)
    with ThreadPoolExecutor(max_workers=2) as workers:
        with live.engine.begin() as blocker:
            lock_task(blocker, task)
            futures = [workers.submit(synchronized_patch, live, gate, task, target) for target in targets]
            gate.wait()
            waits = live.lock_waiters(2)
            assert all(not future.done() for future in futures)
        replies = [future.result(timeout=HTTP_TIMEOUT) for future in futures]
    assert sorted(code for code, _ in replies) == [200, 409]
    winner = next(i for i, (code, _) in enumerate(replies) if code == 200)
    loser = 1 - winner
    expected = {**task, "status": targets[winner]}
    assert replies[winner][1] == expected and live.task(task["id"]) == expected
    assert replies[loser][1] == {
        "detail": f"Cannot transition from {targets[winner]} to {targets[loser]}"
    }
    return expected["status"], waits


@pytest.mark.parametrize("round_number", ROUNDS)
def test_running_terminal_race(live, project, round_number):
    task = live.new_task(project["id"], f"terminal-{round_number}", running=True)
    winner, waits = same_row_race(live, task, ("succeeded", "failed"))
    print(f"TERMINAL round={round_number} responses=200/409 wait={waits} final={winner}")


@pytest.mark.parametrize("round_number", ROUNDS)
def test_pending_duplicate_start_race(live, project, round_number):
    task = live.new_task(project["id"], f"duplicate-{round_number}")
    winner, waits = same_row_race(live, task, ("running", "running"))
    print(f"DUPLICATE round={round_number} responses=200/409 wait={waits} final={winner}")


@pytest.mark.parametrize("round_number", ROUNDS)
def test_different_rows_progress_independently(live, project, round_number):
    first = live.new_task(project["id"], f"first-{round_number}")
    second = live.new_task(project["id"], f"second-{round_number}")
    gate = threading.Barrier(3, timeout=WAIT)
    with ThreadPoolExecutor(max_workers=2) as workers:
        with live.engine.begin() as blocker:
            lock_task(blocker, first)
            blocked = workers.submit(synchronized_patch, live, gate, first, "running")
            other = workers.submit(synchronized_patch, live, gate, second, "cancelled")
            gate.wait()
            waits = live.lock_waiters(1)
            assert other.result(timeout=WAIT) == (200, {**second, "status": "cancelled"})
            assert not blocked.done() and live.task(first["id"]) == first
        assert blocked.result(timeout=HTTP_TIMEOUT) == (200, {**first, "status": "running"})
    assert live.task(first["id"]) == {**first, "status": "running"}
    assert live.task(second["id"]) == {**second, "status": "cancelled"}
    print(f"SEPARATE round={round_number} responses=200/200 wait={waits} other_committed_before_unlock")


@pytest.mark.parametrize("round_number", ROUNDS)
def test_lock_released_after_flush_failure(live, project, monkeypatch, round_number):
    task = live.new_task(project["id"], f"rollback-{round_number}", running=True)
    flushed = threading.Event()
    fail_now = threading.Event()
    original = task_repository.update_status

    def flush_then_fail(session, target, status):
        original(session, target, status)
        if status == "succeeded":
            flushed.set()
            assert fail_now.wait(WAIT)
            raise SQLAlchemyError("audit-only sensitive parameter")

    monkeypatch.setattr(task_repository, "update_status", flush_then_fail)
    with ThreadPoolExecutor(max_workers=2) as workers:
        failure = workers.submit(live.patch, task, "succeeded")
        try:
            assert flushed.wait(WAIT)
            assert live.task(task["id"]) == task
            follower = workers.submit(live.patch, task, "failed")
            waits = live.lock_waiters(1)
            assert not follower.done()
        finally:
            fail_now.set()
        assert failure.result(timeout=HTTP_TIMEOUT) == (500, {"detail": "Database operation failed"})
        assert follower.result(timeout=HTTP_TIMEOUT) == (200, {**task, "status": "failed"})
    assert live.task(task["id"]) == {**task, "status": "failed"}
    print(f"ROLLBACK round={round_number} responses=500/200 wait={waits} final=failed")


def create_concurrently(live, monkeypatch, module, attribute, count, request):
    original = getattr(module, attribute)
    flushed = threading.Barrier(count + 1, timeout=WAIT)
    commit = threading.Event()

    def hold_after_flush(*args, **kwargs):
        row = original(*args, **kwargs)
        flushed.wait()
        assert commit.wait(WAIT)
        return row

    with monkeypatch.context() as patch:
        patch.setattr(module, attribute, hold_after_flush)
        with ThreadPoolExecutor(max_workers=count) as workers:
            futures = [workers.submit(request, i) for i in range(count)]
            try:
                flushed.wait()
                active = {row["pid"] for row in live.activity() if row["state"] == "idle in transaction"}
                assert len(active) == count, active
            finally:
                commit.set()
            responses = [future.result(timeout=HTTP_TIMEOUT) for future in futures]
    assert len({row["id"] for row in responses}) == count
    return responses, len(active)


@pytest.mark.parametrize("round_number", ROUNDS)
def test_concurrent_project_and_task_identities(live, monkeypatch, round_number):
    count = 6
    projects, project_count = create_concurrently(
        live, monkeypatch, project_repository, "create_project", count,
        lambda i: live.new_project(f"parallel-project-{round_number}-{i}"),
    )
    tasks, task_count = create_concurrently(
        live, monkeypatch, task_repository, "create_task", count,
        lambda i: live.new_task(projects[i]["id"], f"parallel-task-{round_number}-{i}"),
    )
    assert [task["project_id"] for task in tasks] == [project["id"] for project in projects]
    for task, project in zip(tasks, projects):
        assert live.task(task["id"]) == task
        assert live.request("GET", f"/projects/{project['id']}") == (200, project)
    print(f"CREATE round={round_number} 6+6 responses=201; overlapping PIDs={project_count}/{task_count}; IDs and FKs match")
