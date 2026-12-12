from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.routes.projects import projects
from app.services.task_service import tasks


@pytest.fixture
def client():
    projects_backup = deepcopy(projects)
    tasks_backup = deepcopy(tasks)

    try:
        with TestClient(app) as test_client:
            yield test_client

    finally:
        projects.clear()
        projects.extend(projects_backup)

        tasks.clear()
        tasks.extend(tasks_backup)