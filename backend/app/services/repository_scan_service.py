from sqlalchemy.orm import Session

from app.infrastructure import git_client as git
from app.infrastructure.repository_scanner import FileConsumer, ScanLimits, scan_repository
from app.infrastructure.workspace import get_repository_path
from app.schemas.repository_import import RepositoryImportStatus
from app.schemas.repository_scan import RepositoryScan
from app.services.repository_import_service import (
    RepositoryConsistencyError,
    get_repository_import,
)


class ImportNotReadyError(Exception):
    pass


def scan_import(
    session: Session, import_id: int, *, limits: ScanLimits = ScanLimits(),
    on_file: FileConsumer | None = None,
) -> RepositoryScan:
    """按成功的导入记录扫描。调用者提供没有活动事务的 Session。"""
    if type(import_id) is not int or import_id <= 0:
        raise ValueError("Expected a positive import ID.")
    if session.in_transaction():
        raise ValueError("Scanning requires a session without an active transaction.")

    # 短事务只取 Pydantic 快照，不在 Git 扫描期间占用连接或持有行锁。
    with session.begin():
        record = get_repository_import(session, import_id)
    if record.status != RepositoryImportStatus.SUCCEEDED or record.commit_hash is None:
        raise ImportNotReadyError("Expected a successful repository import.")

    # 项目 ID 决定目录。HEAD 可以继续前进，扫描版本始终取自导入记录。
    path = get_repository_path(record.project_id)
    if not git.has_expected_origin(path, record.repo_url):
        raise RepositoryConsistencyError("Repository origin mismatch.")
    return scan_repository(
        path, record.commit_hash, project_id=record.project_id, import_id=record.id,
        limits=limits, on_file=on_file,
    )
