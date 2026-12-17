from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import get_db
from app.main import app
from app.repositories import task_repository


def test_unseeded_lists_are_empty(empty_client):
    for path in ("/projects", "/tasks"):
        response = empty_client.get(path)
        assert response.status_code == 200
        assert response.json() == []


def test_health_does_not_use_database(monkeypatch):
    def unexpected_session():
        raise AssertionError("Health requested a database session")

    monkeypatch.setitem(app.dependency_overrides, get_db, unexpected_session)
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_database_error_rolls_back_flushed_task_without_exposing_details(client, monkeypatch):
    original = task_repository.create_task

    def fail_after_flush(*args, **kwargs):
        original(*args, **kwargs)
        raise SQLAlchemyError("internal database details")

    monkeypatch.setattr(task_repository, "create_task", fail_after_flush)
    response = client.post(
        "/tasks", json={"project_id": 1, "title": "rollback", "description": "fixture"}
    )
    assert response.status_code == 500
    assert response.json() == {"detail": "Database operation failed"}
    listing = client.get("/tasks")
    assert listing.status_code == 200
    assert listing.json() == []
