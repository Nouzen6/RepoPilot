from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, field_validator


class RepositoryImportStatus(StrEnum):
    IMPORTING = "importing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RepositoryImportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    repo_url: str
    status: RepositoryImportStatus
    commit_hash: str | None
    branch: str | None
    error_code: str | None
    started_at: datetime
    finished_at: datetime | None

    @field_validator("started_at", "finished_at")
    @classmethod
    def as_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        # SQLite drops the offset from timestamps written in UTC.
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
