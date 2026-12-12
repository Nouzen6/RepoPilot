
from fastapi import APIRouter, HTTPException, Path, status

from app.schemas.common import ErrorResponse
from app.schemas.task import (
    TaskCreate,
    TaskRead,
    TaskStatusUpdate
)
from app.services import task_service


router = APIRouter(
    prefix="/tasks",
    tags=["Tasks"]
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TaskRead,
    responses={
        404: {
            "model": ErrorResponse,
            "description": "Project not found"
        }
    }
)
def create_task(task: TaskCreate):
    try:
        return task_service.create_task(task)

    except task_service.ProjectNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc)
        ) from exc


@router.get("", response_model=list[TaskRead])
def get_tasks():
    return task_service.get_tasks()


@router.get(
    "/{task_id}",
    response_model=TaskRead,
    responses={
        404: {
            "model": ErrorResponse,
            "description": "Task not found"
        }
    }
)
def get_task(task_id: int = Path(gt=0)):
    try:
        return task_service.get_task(task_id)

    except task_service.TaskNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc)
        ) from exc


@router.patch(
    "/{task_id}/status",
    response_model=TaskRead,
    responses={
        404: {
            "model": ErrorResponse,
            "description": "Task not found"
        },
        409: {
            "model": ErrorResponse,
            "description": "Invalid task status transition"
        }
    }
)
def update_task_status(
    status_update: TaskStatusUpdate,
    task_id: int = Path(gt=0)
):
    try:
        return task_service.update_task_status(
            task_id,
            status_update.status
        )

    except task_service.TaskNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc)
        ) from exc

    except task_service.InvalidTaskTransitionError as exc:
        raise HTTPException(
            status_code=409,
            detail=str(exc)
        ) from exc
