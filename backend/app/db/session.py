from collections.abc import Iterator
from functools import cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@cache
def get_engine() -> Engine:
    """Create the process-local engine on first use."""
    settings = get_settings()
    url = URL.create(
        "postgresql+psycopg",
        username=settings.postgres_user,
        password=settings.postgres_password.get_secret_value(),
        host=settings.postgres_host,
        port=settings.postgres_host_port,
        database=settings.postgres_db,
    )
    return create_engine(url, pool_pre_ping=True, echo=False, hide_parameters=True)


@cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine())


def get_db() -> Iterator[Session]:
    """Yield a fresh session. The caller decides when to commit or roll back."""
    session_factory = get_session_factory()
    with session_factory() as session:
        yield session
