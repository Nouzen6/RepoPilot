from logging.config import fileConfig

from alembic import context

import app.models
from app.db.base import Base
from app.db.session import get_engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def include_name(name, type_, parent_names):
    """Limit reflected tables to RepoPilot's models in the default schema."""
    if type_ == "table":
        return parent_names["schema_name"] is None and name in target_metadata.tables
    return True


def run_migrations_offline():
    context.configure(
        url=get_engine().url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    engine = get_engine()
    try:
        with engine.connect() as connection:
            if connection.dialect.default_schema_name != "public":
                raise RuntimeError("RepoPilot migrations require the public schema.")
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                include_name=include_name,
                include_schemas=False,
                compare_server_default=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
