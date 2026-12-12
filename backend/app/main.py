import fastapi
from app.api.routes.health import router as health_router
from app.api.routes.projects import router as projects_router
from app.api.routes.tasks import router as tasks_router

app=fastapi.FastAPI(
    title="RepoPilot API",
    version="0.1.0",
)

app.include_router(health_router)
app.include_router(projects_router)
app.include_router(tasks_router)