from sqlalchemy.orm import Session

from app.repositories import project_repository
from app.schemas.project import ProjectCreate, ProjectRead


class ProjectNotFoundError(Exception):
    pass


def create_project(session: Session, payload: ProjectCreate) -> ProjectRead:
    with session.begin():
        project = project_repository.create_project(
            session, name=payload.name, repo_url=payload.repo_url, language=payload.language
        )
        return ProjectRead.model_validate(project)


def get_project(session: Session, project_id: int) -> ProjectRead:
    project = project_repository.get_project(session, project_id)
    if project is None:
        raise ProjectNotFoundError("Project not found")
    return ProjectRead.model_validate(project)


def get_projects(session: Session, limit: int) -> list[ProjectRead]:
    return [
        ProjectRead.model_validate(project)
        for project in project_repository.list_projects(session, limit)
    ]
