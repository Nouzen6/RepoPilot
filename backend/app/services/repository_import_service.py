from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.infrastructure import git_client as git
from app.infrastructure.workspace import WorkspaceError, get_repository_path
from app.repositories import project_repository
from app.repositories import repository_import_repository as imports
from app.schemas.repository_import import RepositoryImportRead
from app.services.project_service import ProjectNotFoundError


class RepositoryImportNotFoundError(Exception):
    pass


class ImportInProgressError(Exception):
    pass


class RepositoryAlreadyImportedError(Exception):
    pass


class RepositoryConsistencyError(Exception):
    pass


ERROR_CODES = {
    git.GitTimeoutError: "GIT_TIMEOUT",
    git.GitNotInstalledError: "GIT_NOT_INSTALLED",
    git.InvalidRepositoryURLError: "INVALID_REPOSITORY_URL",
    git.EmptyRepositoryError: "EMPTY_REPOSITORY",
    git.RepositoryAlreadyExistsError: "REPOSITORY_ALREADY_EXISTS",
    WorkspaceError: "WORKSPACE_ERROR",
}


def list_repository_imports(session: Session, project_id: int) -> list[RepositoryImportRead]:
    # 先确认项目存在，区分不存在的项目与尚未导入的项目。
    if project_repository.get_project(session, project_id) is None:
        raise ProjectNotFoundError("Project not found")
    records = imports.list_imports(session, project_id)
    return [RepositoryImportRead.model_validate(record) for record in records]


def get_repository_import(session: Session, import_id: int) -> RepositoryImportRead:
    # 在 Session 内转换数据库快照，详情查询无需检查当前磁盘或 Git 状态。
    record = imports.get_import(session, import_id)
    if record is None:
        raise RepositoryImportNotFoundError("Repository import not found")
    return RepositoryImportRead.model_validate(record)


def _start(session: Session, project_id: int) -> RepositoryImportRead:
    attempt = None
    try:
        with session.begin():
            project = project_repository.get_project_for_update(session, project_id)
            if project is None:
                raise ProjectNotFoundError("Project not found")
            git.validate_repository_url(project.repo_url)
            if imports.active_import(session, project_id):
                raise ImportInProgressError("An import is already in progress.")
            if imports.latest_success(session, project_id):
                raise RepositoryAlreadyImportedError("Repository already imported.")
            record = imports.create_import(session, project_id, project.repo_url)
            attempt = RepositoryImportRead.model_validate(record)
    except SQLAlchemyError as exc:
        # A failing after_commit hook can leave the session bound to a closed transaction.
        session.reset()
        # 预留记录尚未生成时，交给应用统一处理数据库异常。
        if attempt is None:
            raise
        # 提交结果不确定时，独立复查成功后才允许下载。
        if _read_back(session, attempt.id) != attempt:
            raise RepositoryConsistencyError("Cannot confirm import reservation.") from exc
    return attempt


def _read_back(session: Session, import_id: int) -> RepositoryImportRead:
    # A fresh session avoids stale identity-map state after an uncertain commit.
    try:
        with Session(session.get_bind().engine) as reader:
            record = imports.get_import(reader, import_id)
            if record is None:
                raise RepositoryConsistencyError("Import record not found.")
            return RepositoryImportRead.model_validate(record)
    except SQLAlchemyError as exc:
        raise RepositoryConsistencyError("Cannot verify import state.") from exc


def _version(project_id: int, repo_url: str) -> tuple[str, str | None]:
    path = get_repository_path(project_id)
    if not git.has_expected_origin(path, repo_url):
        raise RepositoryConsistencyError("Repository origin mismatch.")
    return git.get_commit_hash(path), git.get_current_branch(path)


def check_import(session: Session, import_id: int) -> RepositoryImportRead:
    """Read-only inspection. Never infer abandonment from elapsed time."""
    record = _read_back(session, import_id)
    try:
        path = get_repository_path(record.project_id)
        if record.status == "succeeded":
            version = _version(record.project_id, record.repo_url)
            if version != (record.commit_hash, record.branch):
                raise RepositoryConsistencyError("Repository version mismatch.")
        elif record.status == "importing" and path.exists():
            raise RepositoryConsistencyError("Published directory awaits confirmation.")
    except (git.GitError, WorkspaceError) as exc:
        raise RepositoryConsistencyError("Cannot verify local repository.") from exc
    return record


def import_repository(session: Session, project_id: int) -> RepositoryImportRead:
    if type(project_id) is not int or project_id <= 0:
        raise ValueError("Project ID must be a positive integer.")
    if session.in_transaction():
        raise ValueError("Repository import requires a session without an active transaction.")
    attempt = _start(session, project_id)

    # No ORM attributes are accessed during the network operation.
    commit_hash = branch = error_code = None
    try:
        git.clone_repository(attempt.repo_url, project_id)
        commit_hash, branch = _version(project_id, attempt.repo_url)
        if branch is not None and len(branch) > 255:
            error_code = "BRANCH_TOO_LONG"
    except (git.GitError, WorkspaceError) as exc:
        error_code = ERROR_CODES.get(type(exc), "GIT_COMMAND_FAILED")
    except RepositoryConsistencyError:
        error_code = "ORIGIN_MISMATCH"

    result = None
    try:
        with session.begin():
            if error_code is not None:
                record = imports.fail(session, attempt.id, error_code)
            elif commit_hash is not None:
                record = imports.succeed(session, attempt.id, commit_hash, branch)
            else:
                raise RepositoryConsistencyError("Missing Git version.")
            if (record.project_id, record.repo_url) != (project_id, attempt.repo_url):
                raise RepositoryConsistencyError("Import ownership mismatch.")
            result = RepositoryImportRead.model_validate(record)
        return result
    except (SQLAlchemyError, imports.InvalidImportTransitionError) as exc:
        session.reset()
        actual = _read_back(session, attempt.id)
        if actual == result:
            return actual
        raise RepositoryConsistencyError("Import outcome needs inspection.") from exc
