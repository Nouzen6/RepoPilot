from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.project import ProjectCreate, ProjectRead
from app.services import project_service

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.get("", response_model=list[ProjectRead])
def get_projects(
    session: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
):
    return project_service.get_projects(session, limit)


@router.get(
    "/{project_id}",
    response_model=ProjectRead,
    responses={404: {"model": ErrorResponse, "description": "Project not found"}},
)
def get_project(
    project_id: Annotated[int, Path(gt=0)], session: Annotated[Session, Depends(get_db)]
):
    try:
        return project_service.get_project(session, project_id)
    except project_service.ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("", status_code=status.HTTP_201_CREATED, response_model=ProjectRead)
def create_project(project: ProjectCreate, session: Annotated[Session, Depends(get_db)]):
    return project_service.create_project(session, project)
