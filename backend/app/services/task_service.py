from sqlalchemy.orm import Session

from app.repositories import project_repository, task_repository
from app.schemas.task import TaskCreate, TaskRead, TaskStatus
from app.services.project_service import ProjectNotFoundError


ALLOWED_TRANSITIONS = {
    TaskStatus.PENDING: {TaskStatus.RUNNING, TaskStatus.CANCELLED},
    TaskStatus.RUNNING: {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED},
    TaskStatus.SUCCEEDED: set(),
    TaskStatus.FAILED: set(),
    TaskStatus.CANCELLED: set(),
}


class TaskNotFoundError(Exception):
    pass


class InvalidTaskTransitionError(Exception):
    pass


def create_task(session: Session, payload: TaskCreate) -> TaskRead:
    with session.begin():
        if project_repository.get_project(session, payload.project_id) is None:
            raise ProjectNotFoundError("Project not found")
        task = task_repository.create_task(
            session, project_id=payload.project_id, title=payload.title,
            description=payload.description,
        )
        return TaskRead.model_validate(task)


def get_tasks(session: Session) -> list[TaskRead]:
    return [TaskRead.model_validate(task) for task in task_repository.list_tasks(session)]


def get_task(session: Session, task_id: int) -> TaskRead:
    task = task_repository.get_task(session, task_id)
    if task is None:
        raise TaskNotFoundError("Task not found")
    return TaskRead.model_validate(task)


def update_task_status(session: Session, task_id: int, new_status: TaskStatus) -> TaskRead:
    with session.begin():
        task = task_repository.get_task_for_update(session, task_id)
        if task is None:
            raise TaskNotFoundError("Task not found")
        current_status = TaskStatus(task.status)
        if new_status not in ALLOWED_TRANSITIONS[current_status]:
            raise InvalidTaskTransitionError(
                f"Cannot transition from {current_status.value} to {new_status.value}"
            )
        task_repository.update_status(session, task, new_status.value)
        return TaskRead.model_validate(task)
