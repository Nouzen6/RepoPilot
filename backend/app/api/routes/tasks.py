from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.task import TaskCreate, TaskRead, TaskStatusUpdate
from app.services import task_service
from app.services.project_service import ProjectNotFoundError

router = APIRouter(prefix="/tasks", tags=["Tasks"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TaskRead,
    responses={404: {"model": ErrorResponse, "description": "Project not found"}},
)
def create_task(task: TaskCreate, session: Annotated[Session, Depends(get_db)]):
    try:
        return task_service.create_task(session, task)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("", response_model=list[TaskRead])
def get_tasks(session: Annotated[Session, Depends(get_db)]):
    return task_service.get_tasks(session)


@router.get(
    "/{task_id}",
    response_model=TaskRead,
    responses={404: {"model": ErrorResponse, "description": "Task not found"}},
)
def get_task(task_id: Annotated[int, Path(gt=0)], session: Annotated[Session, Depends(get_db)]):
    try:
        return task_service.get_task(session, task_id)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch(
    "/{task_id}/status",
    response_model=TaskRead,
    responses={
        404: {"model": ErrorResponse, "description": "Task not found"},
        409: {"model": ErrorResponse, "description": "Invalid task status transition"},
    },
)
def update_task_status(
    status_update: TaskStatusUpdate,
    task_id: Annotated[int, Path(gt=0)],
    session: Annotated[Session, Depends(get_db)],
):
    try:
        return task_service.update_task_status(session, task_id, status_update.status)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except task_service.InvalidTaskTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
