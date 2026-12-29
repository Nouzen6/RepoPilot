from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.infrastructure import git_client as git
from app.main import app
from app.models import RepositoryImport
from app.repositories import project_repository, repository_import_repository as imports
from app.services import repository_import_service as service

URL = "https://github.com/Nouzen6/ai-agent-learning"
HASH = "b" * 40
FIELDS = {
    "id", "project_id", "repo_url", "status", "commit_hash", "branch",
    "error_code", "started_at", "finished_at",
}


@pytest.fixture(autouse=True)
def clone(tmp_path, monkeypatch):
    # 数据库沿用 conftest 的隔离 SQLite，只替换外部 Git 操作。
    monkeypatch.setenv("REPOPILOT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    mock = Mock()
    monkeypatch.setattr(git, "clone_repository", mock)
    monkeypatch.setattr(git, "has_expected_origin", lambda path, url: url == URL)
    monkeypatch.setattr(git, "get_commit_hash", lambda path: HASH)
    monkeypatch.setattr(git, "get_current_branch", lambda path: "main")
    return mock


def create_project(client, url=URL):
    response = client.post("/projects", json={"name": "repo", "repo_url": url})
    assert response.status_code == 201
    return response.json()["id"]


def count_rows(engine):
    with Session(engine) as reader:
        return reader.scalar(select(func.count()).select_from(RepositoryImport))


def read(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return response.json()


def created(client, project_id):
    response = client.post(f"/projects/{project_id}/imports")
    assert response.status_code == 201
    row = response.json()
    assert set(row) == FIELDS
    assert type(row["id"]) is int and row["id"] > 0
    assert row["project_id"] == project_id and row["repo_url"] == URL
    assert response.headers["location"] == f"/imports/{row['id']}"
    for name in ("started_at", "finished_at"):
        assert datetime.fromisoformat(row[name]).tzinfo == UTC
    assert datetime.fromisoformat(row["started_at"]) <= datetime.fromisoformat(row["finished_at"])
    assert read(client, response.headers["location"]) == row
    return row


@pytest.mark.parametrize("branch", ["main", None])
def test_create_and_reject_duplicate(empty_client, clone, monkeypatch, branch):
    pid = create_project(empty_client)
    monkeypatch.setattr(git, "get_current_branch", lambda path: branch)
    row = created(empty_client, pid)
    assert row["status"] == "succeeded" and row["error_code"] is None
    assert (row["commit_hash"], row["branch"]) == (HASH, branch)
    path = f"/projects/{pid}/imports"
    conflict = empty_client.post(path)
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "Repository already imported"}
    assert read(empty_client, path) == [row]
    clone.assert_called_once_with(URL, pid)


@pytest.mark.parametrize(("error", "code"), [
    (git.GitTimeoutError, "GIT_TIMEOUT"),
    (git.EmptyRepositoryError, "EMPTY_REPOSITORY"),
    (git.GitCommandError, "GIT_COMMAND_FAILED"),
])
def test_failed_record_retry_and_project_history(empty_client, clone, error, code):
    pid = create_project(empty_client)
    other = create_project(empty_client)
    path = f"/projects/{pid}/imports"
    assert read(empty_client, path) == []
    clone.side_effect = [error("private fixture"), None, None]
    failed = created(empty_client, pid)
    assert (failed["status"], failed["error_code"]) == ("failed", code)
    assert failed["commit_hash"] is None and failed["branch"] is None
    assert "private fixture" not in str(failed)
    unrelated = created(empty_client, other)
    retry = created(empty_client, pid)
    assert retry["id"] > failed["id"] and retry["status"] == "succeeded"
    assert read(empty_client, path) == [retry, failed]
    assert read(empty_client, f"/projects/{other}/imports") == [unrelated]
    assert read(empty_client, f"/imports/{failed['id']}") == failed
    assert clone.call_count == 3


def test_in_progress_and_read_only_queries(empty_client, sqlite_engine, clone, monkeypatch):
    pid = create_project(empty_client)
    with Session(sqlite_engine) as session, session.begin():
        import_id = imports.create_import(session, pid, URL).id
    path = f"/projects/{pid}/imports"
    conflict = empty_client.post(path)
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "Import already in progress"}
    clone.assert_not_called()

    # 如果 GET 意外调用磁盘核验或写数据库，立即让测试失败。
    def unexpected(*args):
        pytest.fail("GET accessed Git or workspace")

    monkeypatch.setattr(service, "get_repository_path", unexpected)
    for name in ("has_expected_origin", "get_commit_hash", "get_current_branch", "clone_repository"):
        monkeypatch.setattr(git, name, unexpected)

    @event.listens_for(sqlite_engine, "before_cursor_execute")
    def only_select(conn, cursor, statement, parameters, context, executemany):
        assert statement.lstrip().upper().startswith("SELECT")

    detail = read(empty_client, f"/imports/{import_id}")
    assert detail["status"] == "importing" and detail["finished_at"] is None
    assert detail["commit_hash"] is detail["branch"] is detail["error_code"] is None
    assert read(empty_client, path) == [detail]


@pytest.mark.parametrize(("method", "path", "message"), [
    ("POST", "/projects/999/imports", "Project not found"),
    ("GET", "/projects/999/imports", "Project not found"),
    ("GET", "/imports/999", "Repository import not found"),
])
def test_missing_resource(empty_client, sqlite_engine, clone, method, path, message):
    response = empty_client.request(method, path)
    assert response.status_code == 404 and response.json() == {"detail": message}
    assert count_rows(sqlite_engine) == 0
    clone.assert_not_called()


@pytest.mark.parametrize("bad_id", ["0", "-1", "abc"])
@pytest.mark.parametrize(("method", "path", "field"), [
    ("POST", "/projects/{}/imports", "project_id"),
    ("GET", "/projects/{}/imports", "project_id"),
    ("GET", "/imports/{}", "import_id"),
])
def test_invalid_id(empty_client, sqlite_engine, clone, bad_id, method, path, field):
    response = empty_client.request(method, path.format(bad_id))
    assert response.status_code == 422
    issue, = response.json()["detail"]
    assert issue["loc"] == ["path", field]
    assert issue["type"] == ("int_parsing" if bad_id == "abc" else "greater_than")
    assert count_rows(sqlite_engine) == 0
    clone.assert_not_called()


def test_invalid_repo_url_is_sanitized(empty_client, sqlite_engine, clone):
    pid = create_project(empty_client, "https://user:fixture@github.com/a/b")
    response = empty_client.post(f"/projects/{pid}/imports")
    assert response.status_code == 422
    issue, = response.json()["detail"]
    assert issue["loc"] == ["project", "repo_url"]
    assert issue["type"] == "value_error" and issue["msg"]
    assert "fixture" not in response.text
    assert count_rows(sqlite_engine) == 0
    clone.assert_not_called()


def test_consistency_failure_is_safe(empty_client, monkeypatch):
    failure = service.RepositoryConsistencyError("private local path")
    monkeypatch.setattr(service, "import_repository", Mock(side_effect=failure))
    response = empty_client.post("/projects/1/imports")
    assert response.status_code == 500
    assert response.json() == {"detail": "Cannot confirm import outcome"}
    assert "location" not in response.headers


@pytest.mark.parametrize(("method", "path", "module", "function"), [
    ("POST", "/projects/1/imports", project_repository, "get_project_for_update"),
    ("GET", "/projects/1/imports", project_repository, "get_project"),
    ("GET", "/imports/1", imports, "get_import"),
])
def test_db_error_uses_global_handler(empty_client, monkeypatch, method, path, module, function):
    monkeypatch.setattr(module, function, Mock(side_effect=SQLAlchemyError("private SQL")))
    response = empty_client.request(method, path)
    assert response.status_code == 500
    assert response.json() == {"detail": "Database operation failed"}


def test_openapi_and_route_registration(empty_client):
    spec = read(empty_client, "/openapi.json")
    paths = spec["paths"]
    history = "/projects/{project_id}/imports"
    detail = "/imports/{import_id}"
    operations = {(path, method) for path, methods in paths.items() for method in methods}
    assert operations == {
        ("/health", "get"), ("/projects", "get"), ("/projects", "post"),
        ("/projects/{project_id}", "get"), ("/tasks", "get"), ("/tasks", "post"),
        ("/tasks/{task_id}", "get"), ("/tasks/{task_id}/status", "patch"),
        (history, "get"), (history, "post"), (detail, "get"),
    }
    # FastAPI 可以延迟展开 include_router，直接检查注册列表以识别重复项。
    registered = []
    for entry in app.routes:
        routes = entry.original_router.routes if hasattr(entry, "original_router") else [entry]
        for route in routes:
            if route.include_in_schema:
                registered.extend((route.path, method.lower()) for method in route.methods)
    assert sorted(registered) == sorted(operations)
    schemas = spec["components"]["schemas"]
    assert set(schemas["RepositoryImportRead"]["properties"]) == FIELDS
    assert set(schemas["RepositoryImportStatus"]["enum"]) == {"importing", "succeeded", "failed"}
    reference = {"$ref": "#/components/schemas/RepositoryImportRead"}
    for path, method, success in [(history, "post", "201"), (history, "get", "200"), (detail, "get", "200")]:
        operation = paths[path][method]
        assert operation["tags"] == ["Repository Imports"]
        assert "requestBody" not in operation
        parameter, = operation["parameters"]
        assert parameter["required"] and parameter["in"] == "path"
        assert parameter["schema"]["exclusiveMinimum"] == 0
        responses = operation["responses"]
        errors = {"404", "500"}
        if method == "post":
            errors.add("409")
            assert "Location" in responses["201"]["headers"]
        assert set(responses) == errors | {success, "422"}
        models = {key: value["content"]["application/json"]["schema"] for key, value in responses.items()}
        for code in errors:
            assert models[code]["$ref"] == "#/components/schemas/ErrorResponse"
        assert models["422"]["$ref"] == "#/components/schemas/HTTPValidationError"
        if path == history and method == "get":
            assert models[success]["type"] == "array" and models[success]["items"] == reference
        else:
            assert models[success] == reference
