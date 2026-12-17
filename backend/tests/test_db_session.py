from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, text

from app.db import session as database


def test_get_engine_reuses_engine_and_preserves_special_characters(monkeypatch):
    password = "test@password:/?#%+"
    settings = SimpleNamespace(
        postgres_host="127.0.0.1",
        postgres_host_port=15432,
        postgres_db="repopilot",
        postgres_user="repopilot",
        postgres_password=SecretStr(password),
    )
    engine_builder = Mock()
    monkeypatch.setattr(database, "get_settings", lambda: settings)
    monkeypatch.setattr(database, "create_engine", engine_builder)
    database.get_engine.cache_clear()
    try:
        assert database.get_engine() is database.get_engine()
        engine_builder.assert_called_once()
        url, = engine_builder.call_args.args
        assert url.drivername == "postgresql+psycopg"
        assert (url.host, url.port, url.database) == ("127.0.0.1", 15432, "repopilot")
        assert url.username == "repopilot"
        assert url.password == password
        assert password not in str(url)
        assert engine_builder.call_args.kwargs == {
            "pool_pre_ping": True,
            "echo": False,
            "hide_parameters": True,
        }
    finally:
        database.get_engine.cache_clear()


@pytest.fixture
def in_memory_engine(monkeypatch):
    engine = create_engine("sqlite+pysqlite://")
    monkeypatch.setattr(database, "get_engine", lambda: engine)
    database.get_session_factory.cache_clear()
    try:
        yield engine
    finally:
        database.get_session_factory.cache_clear()
        engine.dispose()


def test_session_factory_creates_separate_sessions(in_memory_engine):
    factory = database.get_session_factory()
    assert factory is database.get_session_factory()
    with factory() as first, factory() as second:
        assert first is not second
        assert first.bind is second.bind is in_memory_engine


@pytest.mark.parametrize("raise_during_request", [False, True])
def test_get_db_closes_session_without_committing(in_memory_engine, raise_during_request):
    with in_memory_engine.begin() as connection:
        connection.execute(text("CREATE TABLE audit (value INTEGER)"))

    dependency = database.get_db()
    session = next(dependency)
    session.execute(text("INSERT INTO audit VALUES (1)"))
    if raise_during_request:
        with pytest.raises(RuntimeError, match="fixture failure"):
            dependency.throw(RuntimeError("fixture failure"))
    else:
        dependency.close()

    assert not session.in_transaction()
    with in_memory_engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM audit")) == 0
