from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Identity, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RepositoryImport(Base):
    __tablename__ = "repository_imports"
    __table_args__ = (
        CheckConstraint(
            "repo_url LIKE 'https://github.com/%/%' AND repo_url NOT LIKE '%@%' "
            "AND repo_url NOT LIKE '%?%' AND repo_url NOT LIKE '%#%'",
            name="ck_repository_imports_url",
        ),
        CheckConstraint(
            "(status = 'importing' AND finished_at IS NULL AND commit_hash IS NULL "
            "AND branch IS NULL AND error_code IS NULL) OR "
            "(status = 'succeeded' AND finished_at IS NOT NULL AND commit_hash IS NOT NULL "
            "AND length(commit_hash) IN (40, 64) AND error_code IS NULL) OR "
            "(status = 'failed' AND finished_at IS NOT NULL AND error_code IS NOT NULL "
            "AND length(trim(error_code)) > 0 AND commit_hash IS NULL AND branch IS NULL)",
            name="ck_repository_imports_state",
        ),
        CheckConstraint(
            "commit_hash ~ '^[0-9a-f]+$'", name="ck_repository_imports_hash"
        ).ddl_if(dialect="postgresql"),
        Index("ix_repository_imports_project_id", "project_id", "id"),
        Index(
            "uq_repository_imports_active_project", "project_id", unique=True,
            postgresql_where=text("status IN ('importing', 'succeeded')"),
            sqlite_where=text("status IN ('importing', 'succeeded')"),
        ),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    repo_url: Mapped[str] = mapped_column(String(2048))
    status: Mapped[str] = mapped_column(String(20))
    commit_hash: Mapped[str | None] = mapped_column(String(64))
    branch: Mapped[str | None] = mapped_column(String(255))
    error_code: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
