from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes.health import router as health_router
from app.api.routes.projects import router as projects_router
from app.api.routes.repository_imports import router as repository_imports_router
from app.api.routes.tasks import router as tasks_router

app = FastAPI(title="RepoPilot API", version="0.1.0")


@app.exception_handler(SQLAlchemyError)
async def database_error(_request: Request, _error: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": "Database operation failed"})


app.include_router(health_router)
app.include_router(projects_router)
app.include_router(tasks_router)
# 导入历史按项目查询，单条详情按导入 ID 查询，共用一个路由组。
app.include_router(repository_imports_router)
