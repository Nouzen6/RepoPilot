import pytest
from sqlalchemy import CheckConstraint

from app.db.base import Base
from app.models import Project, RepositoryImport, Task


def test_models_share_metadata():
    assert set(Base.metadata.tables) == {"projects", "tasks", "repository_imports"}
    assert RepositoryImport.__table__.metadata is Base.metadata
    assert Project.__table__.metadata is Task.__table__.metadata is Base.metadata


@pytest.mark.parametrize(
    "model, lengths, default_column, default_value",
    [
        (Project, {"name": 100, "repo_url": 2048, "language": 50}, "language", "Python"),
        (Task, {"title": 100, "description": 5000, "status": 20}, "status", "pending"),
    ],
)
def test_model_columns(model, lengths, default_column, default_value):
    columns = model.__table__.c
    assert columns.id.primary_key
    assert columns.id.identity is not None
    assert not any(column.nullable for column in columns)
    assert {name: columns[name].type.length for name in lengths} == lengths
    assert columns[default_column].server_default.arg == default_value


def test_task_foreign_key_index_and_status_constraint():
    table = Task.__table__
    foreign_key, = table.c.project_id.foreign_keys
    assert foreign_key.target_fullname == "projects.id"
    assert foreign_key.ondelete is None
    index, = table.indexes
    assert index.name == "ix_tasks_project_id"
    assert list(index.columns.keys()) == ["project_id"]
    status_check, = (item for item in table.constraints if isinstance(item, CheckConstraint))
    assert status_check.name == "ck_tasks_status"
    assert str(status_check.sqltext) == (
        "status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')"
    )
