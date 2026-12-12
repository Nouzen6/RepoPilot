from app.api.routes.projects import projects
from app.schemas.task import TaskCreate, TaskStatus


tasks = []

ALLOWED_TRANSITIONS = {
    TaskStatus.PENDING: {
        TaskStatus.RUNNING,
        TaskStatus.CANCELLED
    },

    TaskStatus.RUNNING: {
        TaskStatus.SUCCEEDED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED
    },

    TaskStatus.SUCCEEDED: set(),

    TaskStatus.FAILED: set(),

    TaskStatus.CANCELLED: set()
}

class ProjectNotFoundError(Exception):
    pass


class TaskNotFoundError(Exception):
    pass

class InvalidTaskTransitionError(Exception):
    pass

def create_task(task: TaskCreate):
    exists = any(
        project["id"] == task.project_id
        for project in projects
    )

    if not exists:
        raise ProjectNotFoundError("Project not found")

    new_task = task.model_dump()

    new_task["id"] = len(tasks) + 1
    new_task["status"] = TaskStatus.PENDING

    tasks.append(new_task)

    return new_task


def get_tasks():
    return tasks


def get_task(task_id: int):
    for task in tasks:
        if task["id"] == task_id:
            return task

    raise TaskNotFoundError("Task not found")

def update_task_status(task_id: int, new_status: TaskStatus):
    task = get_task(task_id)

    current_status = task["status"]

    if new_status not in ALLOWED_TRANSITIONS[current_status]:
        raise InvalidTaskTransitionError(
            f"Cannot transition from "
            f"{current_status.value} to {new_status.value}"
        )

    task["status"] = new_status

    return task