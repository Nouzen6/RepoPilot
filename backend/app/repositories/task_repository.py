from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Task


def create_task(
    session: Session, *, project_id: int, title: str, description: str
) -> Task:
    task = Task(project_id=project_id, title=title, description=description)
    session.add(task)
    session.flush()
    return task


def get_task(session: Session, task_id: int) -> Task | None:
    return session.get(Task, task_id)


def get_task_for_update(session: Session, task_id: int) -> Task | None:
    statement = (
        select(Task)
        .where(Task.id == task_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return session.scalar(statement)


def list_tasks(session: Session) -> Sequence[Task]:
    return session.scalars(select(Task).order_by(Task.id)).all()


def update_status(session: Session, task: Task, status: str) -> None:
    task.status = status
    session.flush()
