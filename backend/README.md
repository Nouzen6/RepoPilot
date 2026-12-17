# RepoPilot 后端

FastAPI 提供 Health、Projects 和 Tasks 接口。Projects 与 Tasks 使用 PostgreSQL 持久化，Health 无需数据库连接。

## 本地启动

在项目根目录 repopilot 中准备 .env。如果文件尚不存在，可以复制 .env.example 再设置非空本地密码和可用的 POSTGRES_HOST_PORT。保留已有配置。本机当前使用 15432，容器内部端口是 5432。

```powershell
docker compose up -d
docker compose ps
cd backend
uv sync --locked
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:app --reload
```

在 Windows 上如果 uv 未找到 Python 3.11，可以为 uv sync --locked 指定 --python 和本机解释器的完整路径。Alembic 读取 repopilot/.env，应用启动时不会自动迁移。

全新数据库的 GET /projects 和 GET /tasks 返回空列表。先创建项目，再用响应中的项目 ID 创建任务。已提交的记录在重启服务后仍可查询。

## 测试

```powershell
uv run --locked --no-sync python -m pytest -v
```

默认 API 测试使用独立的内存 SQLite，每个测试都有独立数据库。测试示例项目只存在于夹具中。真实 PostgreSQL 验收单独在临时库执行。

## PostgreSQL 并发验收

启动本地 PostgreSQL、准备项目 `.env` 后，在 `backend/` 显式运行：

```powershell
uv run --locked --no-sync python -m pytest integration_tests/postgres_concurrency.py -v -s
```

数据库角色需要在本机实例上创建测试库的权限。测试使用唯一命名的临时库，通过 Alembic 迁移并启动本地 Uvicorn，再通过真实 HTTP 和 PostgreSQL 锁等待观测验证并发及回滚。结束后关闭服务、释放连接，只删除本次创建的临时库。默认 pytest 不收集该文件。

本地环境变量会覆盖项目 `.env`，运行前请确认连接指向本机。
