# RepoPilot 后端

后端提供健康检查、项目管理、任务状态转换和仓库导入 API。项目、任务和导入记录由 PostgreSQL 保存。固定提交扫描和 Python AST 分析通过内部服务调用。

## 本地运行

首次配置请参阅[根目录启动说明](../README.md#快速启动)。在项目根目录准备 `.env` 并启动数据库，再从 `backend/` 运行以下命令。

~~~powershell
uv sync --locked
uv run --locked --no-sync alembic upgrade head
uv run --locked --no-sync alembic current
uv run --locked --no-sync uvicorn app.main:app --reload
~~~

- 数据库配置按源码位置读取根目录 `.env`。同名环境变量优先，容器内端口为 5432。
- `GET /health` 只验证服务进程。可用 `uv run --locked --no-sync alembic check` 检查模型与实际表结构是否一致。
- 从项目根目录也可执行 `uv run --project backend --locked --no-sync uvicorn app.main:app --app-dir backend`。
- 新数据库不会自动填充示例数据。创建任务时使用真实项目 ID，初始状态为 pending。允许 pending 转为 running 或 cancelled，running 转为 succeeded、failed 或 cancelled。终态不可变，非法转换返回 409。

## 仓库导入和分析

项目的仓库地址使用公开的 GitHub HTTPS 地址。调用 `POST /projects/{project_id}/imports` 后，检查记录状态。可通过 `GET /imports/{import_id}` 查询详情。默认仓库目录为项目根目录下的 `workspace/repositories/{project_id}/`，可将 `REPOPILOT_WORKSPACE_ROOT` 设为本机绝对路径。

对已成功导入的记录，可向 `app.services.repository_scan_service.scan_import` 或 `app.services.code_analysis_service.analyze_import` 传入无活动事务的 Session 和导入 ID。两者按记录中的提交读取对象。分析结果可能包含源代码字面量，请勿把完整结果写入日志。

## 默认测试

~~~powershell
uv run --locked --no-sync python -m pytest -q
~~~

默认测试采用隔离 SQLite 和临时 Git 仓库。它们不会验证 PostgreSQL 行锁。

## PostgreSQL 专项测试

在本地启动数据库后，确认连接指向本机的 `repopilot` 开发环境。测试角色需要创建和清理临时数据库的权限。以下命令从 `backend/` 执行。

~~~powershell
uv run --locked --no-sync python -m pytest integration_tests/postgres_concurrency.py integration_tests/postgres_repository_imports.py integration_tests/postgres_import_api.py -q -s --tb=short -p no:cacheprovider
~~~

专项测试在独立临时库内执行迁移、并发写入、状态转换、导入记录和 HTTP 测试，结束时关闭服务并清理本次创建的库。不要在生产实例上执行。
