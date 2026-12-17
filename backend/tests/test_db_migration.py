from io import StringIO
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

MIGRATIONS = Path(__file__).resolve().parents[1] / "alembic"


@pytest.mark.parametrize(
    "direction, expected",
    [
        ("upgrade", ["CREATE TABLE projects", "CREATE TABLE tasks", "CREATE INDEX ix_tasks_project_id"]),
        ("downgrade", ["DROP INDEX ix_tasks_project_id", "DROP TABLE tasks", "DROP TABLE projects"]),
    ],
)
def test_initial_revision_only_changes_repo_tables(direction, expected):
    revision = ScriptDirectory(str(MIGRATIONS)).get_revision("0001")
    assert revision.down_revision is None
    output = StringIO()
    migration = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output}
    )
    with Operations.context(migration):
        getattr(revision.module, direction)()
    statements = [item.strip() for item in output.getvalue().split(";") if item.strip()]
    assert len(statements) == len(expected)
    assert all(item.startswith(prefix) for item, prefix in zip(statements, expected))
