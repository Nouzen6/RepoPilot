from fastapi import APIRouter, HTTPException, status, Query, Path
from app.schemas.project import ProjectCreate
from app.schemas.common import ErrorResponse

router = APIRouter(
    prefix="/projects",
    tags=["Projects"]
)

projects = [
    {
        "id": 1,
        "name": "personal-rag",
        "language": "Python"
    },
    {
        "id": 2,
        "name": "learning-assistant",
        "language": "Python"
    },
    {
        "id": 3,
        "name": "swe-agent",
        "language": "Python"
    }
]

@router.get("")
def get_projects(limit: int = Query(default=10, ge=1, le=100)):
    return projects[:limit]

@router.get(
    "/{project_id}",
    responses={
        404: {
            "model": ErrorResponse,
            "description": "Project not found"
        }
    }
)
def get_project(project_id: int = Path(gt=0)):
    for project in projects:
        if project["id"] == project_id:
            return project
    raise HTTPException(
        status_code=404,
        detail="Project not found"
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(project: ProjectCreate):
    new_project = project.model_dump()
    new_project["id"] = len(projects) + 1
    projects.append(new_project)
    return new_project