from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Project


def create_project(session: Session, *, name: str, repo_url: str, language: str) -> Project:
    project = Project(name=name, repo_url=repo_url, language=language)
    session.add(project)
    session.flush()
    return project


def get_project(session: Session, project_id: int) -> Project | None:
    return session.get(Project, project_id)


def get_project_for_update(session: Session, project_id: int) -> Project | None:
    return session.get(Project, project_id, with_for_update=True, populate_existing=True)


def list_projects(session: Session, limit: int) -> Sequence[Project]:
    return session.scalars(select(Project).order_by(Project.id).limit(limit)).all()
