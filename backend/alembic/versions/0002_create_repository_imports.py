"""Create repository import history."""

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repository_imports",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("repo_url", sa.String(2048), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("commit_hash", sa.String(64)),
        sa.Column("branch", sa.String(255)),
        sa.Column("error_code", sa.String(64)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "repo_url LIKE 'https://github.com/%/%' AND repo_url NOT LIKE '%@%' "
            "AND repo_url NOT LIKE '%?%' AND repo_url NOT LIKE '%#%'",
            name="ck_repository_imports_url",
        ),
        sa.CheckConstraint(
            "(status = 'importing' AND finished_at IS NULL AND commit_hash IS NULL "
            "AND branch IS NULL AND error_code IS NULL) OR "
            "(status = 'succeeded' AND finished_at IS NOT NULL AND commit_hash IS NOT NULL "
            "AND length(commit_hash) IN (40, 64) AND error_code IS NULL) OR "
            "(status = 'failed' AND finished_at IS NOT NULL AND error_code IS NOT NULL "
            "AND length(trim(error_code)) > 0 AND commit_hash IS NULL AND branch IS NULL)",
            name="ck_repository_imports_state",
        ),
        sa.CheckConstraint(
            "commit_hash ~ '^[0-9a-f]+$'", name="ck_repository_imports_hash"
        ),
    )
    op.create_index("ix_repository_imports_project_id", "repository_imports", ["project_id", "id"])
    op.create_index(
        "uq_repository_imports_active_project", "repository_imports", ["project_id"],
        unique=True, postgresql_where=sa.text("status IN ('importing', 'succeeded')"),
        sqlite_where=sa.text("status IN ('importing', 'succeeded')"),
    )


def downgrade() -> None:
    op.drop_index("uq_repository_imports_active_project", table_name="repository_imports")
    op.drop_index("ix_repository_imports_project_id", table_name="repository_imports")
    op.drop_table("repository_imports")
