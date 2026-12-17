import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Project


@pytest.fixture
def sqlite_engine():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def empty_client(sqlite_engine, monkeypatch):
    def override_get_db():
        with Session(sqlite_engine) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client(empty_client, sqlite_engine):
    names = ("personal-rag", "learning-assistant", "swe-agent")
    with Session(sqlite_engine) as session, session.begin():
        session.add_all(
            Project(id=project_id, name=name, repo_url=f"https://example.com/{name}")
            for project_id, name in enumerate(names, start=1)
        )
    return empty_client
