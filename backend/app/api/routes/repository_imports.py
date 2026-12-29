from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.infrastructure.git_client import InvalidRepositoryURLError
from app.schemas.common import ErrorResponse
from app.schemas.repository_import import RepositoryImportRead
from app.services import repository_import_service as service
from app.services.project_service import ProjectNotFoundError

router = APIRouter(
    tags=["Repository Imports"],
    responses={500: {"model": ErrorResponse, "description": "Database or consistency error"}},
)

# 每个请求独立获取 Session，事务边界由 Service 控制。
DatabaseSession = Annotated[Session, Depends(get_db)]
PositiveId = Annotated[int, Path(gt=0)]


@router.post(
    "/projects/{project_id}/imports",
    status_code=status.HTTP_201_CREATED,
    response_model=RepositoryImportRead,
    responses={
        201: {
            "description": "Import record created. Check status and error_code for the Git result.",
            "headers": {"Location": {"description": "Import detail path", "schema": {"type": "string"}}},
        },
        404: {"model": ErrorResponse, "description": "Project not found"},
        409: {"model": ErrorResponse, "description": "Import in progress or already succeeded"},
    },
)
def create_repository_import(
    project_id: PositiveId, session: DatabaseSession, response: Response
) -> RepositoryImportRead:
    """同步导入项目仓库。项目 ID 或项目中保存的仓库地址无效时返回 422。"""
    try:
        record = service.import_repository(session, project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found") from exc
    except service.ImportInProgressError as exc:
        raise HTTPException(status_code=409, detail="Import already in progress") from exc
    except service.RepositoryAlreadyImportedError as exc:
        raise HTTPException(status_code=409, detail="Repository already imported") from exc
    except InvalidRepositoryURLError as exc:
        # 与 FastAPI 的 HTTPValidationError 共用结构，避免回显可能含凭据的地址。
        issue = {
            "loc": ["project", "repo_url"],
            "msg": "Expected a public GitHub HTTPS repository URL",
            "type": "value_error",
        }
        raise HTTPException(status_code=422, detail=[issue]) from exc
    except service.RepositoryConsistencyError as exc:
        raise HTTPException(status_code=500, detail="Cannot confirm import outcome") from exc

    # 即使 Git 失败，已持久化的记录也有独立的详情地址。
    response.headers["Location"] = f"/imports/{record.id}"
    return record


@router.get(
    "/projects/{project_id}/imports",
    response_model=list[RepositoryImportRead],
    responses={404: {"model": ErrorResponse, "description": "Project not found"}},
)
def list_repository_imports(
    project_id: PositiveId, session: DatabaseSession
) -> list[RepositoryImportRead]:
    try:
        return service.list_repository_imports(session, project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found") from exc


@router.get(
    "/imports/{import_id}",
    response_model=RepositoryImportRead,
    responses={404: {"model": ErrorResponse, "description": "Repository import not found"}},
)
def get_repository_import(import_id: PositiveId, session: DatabaseSession) -> RepositoryImportRead:
    try:
        return service.get_repository_import(session, import_id)
    except service.RepositoryImportNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Repository import not found") from exc
