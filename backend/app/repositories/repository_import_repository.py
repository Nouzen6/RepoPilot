import re
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import RepositoryImport
from app.schemas.repository_import import RepositoryImportStatus as Status


class InvalidImportTransitionError(Exception):
    pass


def create_import(session: Session, project_id: int, repo_url: str) -> RepositoryImport:
    record = RepositoryImport(
        project_id=project_id, repo_url=repo_url, status=Status.IMPORTING,
        started_at=datetime.now(UTC),
    )
    session.add(record)
    session.flush()
    return record


def get_import(session: Session, import_id: int) -> RepositoryImport | None:
    return session.get(RepositoryImport, import_id, populate_existing=True)


def _history(project_id: int):
    return (
        select(RepositoryImport)
        .where(RepositoryImport.project_id == project_id)
        .order_by(RepositoryImport.id.desc())
        .execution_options(populate_existing=True)
    )


def list_imports(session: Session, project_id: int) -> Sequence[RepositoryImport]:
    return session.scalars(_history(project_id)).all()


def latest_import(session: Session, project_id: int) -> RepositoryImport | None:
    return session.scalar(_history(project_id).limit(1))


def active_import(session: Session, project_id: int) -> RepositoryImport | None:
    return session.scalar(_history(project_id).where(RepositoryImport.status == Status.IMPORTING))


def latest_success(session: Session, project_id: int) -> RepositoryImport | None:
    query = _history(project_id).where(RepositoryImport.status == Status.SUCCEEDED)
    return session.scalar(query.limit(1))


def _pending(session: Session, import_id: int) -> RepositoryImport:
    record = session.get(RepositoryImport, import_id, with_for_update=True, populate_existing=True)
    if record is None or record.status != Status.IMPORTING:
        raise InvalidImportTransitionError("Expected a pending import.")
    return record


def succeed(session: Session, import_id: int, commit_hash: str, branch: str | None) -> RepositoryImport:
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit_hash):
        raise ValueError("Expected a full Git commit hash.")
    record = _pending(session, import_id)
    record.status = Status.SUCCEEDED
    record.commit_hash = commit_hash
    record.branch = branch
    record.finished_at = datetime.now(UTC)
    session.flush()
    return record


def fail(session: Session, import_id: int, error_code: str) -> RepositoryImport:
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", error_code):
        raise ValueError("Expected an import error code.")
    record = _pending(session, import_id)
    record.status = Status.FAILED
    record.error_code = error_code
    record.finished_at = datetime.now(UTC)
    session.flush()
    return record
