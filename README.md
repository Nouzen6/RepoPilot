# RepoPilot

**Evidence-Driven Software Engineering Agent**

基于证据驱动的软件工程智能体：面向代码库理解、自动修复与修复结果验证。

## 项目简介

RepoPilot 旨在构建一个能够理解软件代码库、分析开发任务、生成代码修改方案，并通过隔离执行环境和测试证据验证修复结果的 AI Agent 系统。

与仅依赖大语言模型生成代码的方案不同，RepoPilot 计划将代码检索、任务规划、代码修改、测试执行和证据验证整合为完整的软件工程工作流。

## 核心设计目标

- **Repository Understanding**：通过代码结构分析与混合检索理解代码库。
- **Agent Workflow**：实现可追踪的任务规划、工具调用与执行流程。
- **Automated Repair**：根据问题描述定位缺陷并生成代码修改。
- **Sandbox Execution**：在受控的隔离环境中执行代码与测试。
- **Evidence Verification**：将测试结果、执行命令、环境信息与代码快照关联，避免使用过期证据判断修复结果。

以上为项目整体设计目标，当前尚未全部实现。

## 当前开发进度

已完成 Stage 01 后端基础与 Stage 02 数据库和任务管理。

已实现：

- 基于 FastAPI 的 REST API。
- Project 项目创建与查询。
- Task 任务创建与查询。
- 基于有限状态机的任务状态管理。
- Pydantic 请求数据校验。
- Service 层管理业务规则和事务，Repository 层通过 SQLAlchemy 读写 PostgreSQL。
- 自定义业务异常与 HTTP 状态码映射。
- Swagger / OpenAPI 接口文档。
- pytest 自动化测试与测试数据隔离。
- 全部 25 种任务状态转换组合的测试覆盖。

项目和任务持久化到 PostgreSQL。新库从空列表开始，测试示例项目只在隔离夹具中创建。真实 Agent 执行仍在规划中。

## 技术栈

| 类别 | 当前使用 |
| --- | --- |
| 编程语言 | Python 3.11 |
| 后端框架 | FastAPI |
| ASGI Server | Uvicorn |
| 数据库与迁移 | PostgreSQL、SQLAlchemy、Alembic |
| 数据校验 | Pydantic |
| 包与环境管理 | uv |
| 自动化测试 | pytest、TestClient |
| 版本控制 | Git |

PostgreSQL 开发环境由 Docker Compose 提供，已安装 pgvector 扩展。LangGraph、Tree-sitter、向量检索和 React 留待后续阶段。

## 项目结构

```text
repopilot/
├── README.md
├── .env.example
├── compose.yaml
└── backend/
    ├── alembic.ini
    ├── alembic/
    │   └── versions/
    ├── app/
    │   ├── main.py
    │   ├── api/
    │   │   └── routes/
    │   │       ├── health.py
    │   │       ├── projects.py
    │   │       └── tasks.py
    │   ├── core/
    │   ├── db/
    │   ├── models/
    │   ├── repositories/
    │   ├── schemas/
    │   │   ├── common.py
    │   │   ├── project.py
    │   │   └── task.py
    │   └── services/
    │       ├── project_service.py
    │       └── task_service.py
    ├── integration_tests/
    │   └── postgres_concurrency.py
    ├── tests/
    │   ├── conftest.py
    │   ├── test_db_config.py
    │   ├── test_db_migration.py
    │   ├── test_db_models.py
    │   ├── test_db_session.py
    │   ├── test_health.py
    │   ├── test_persistence.py
    │   ├── test_projects.py
    │   └── test_tasks.py
    ├── pyproject.toml
    └── uv.lock
```

## 快速启动

本地运行需要 Python 3.11、uv、Git 和带 Compose 的 Docker。

克隆仓库：

```bash
git clone https://github.com/Nouzen6/ai-agent-learning.git
cd ai-agent-learning/projects/repopilot
```

在项目目录准备本地 .env。仅在文件不存在时从 .env.example 复制，设置非空密码和可用宿主机端口，已有文件请保留。启动数据库并从 backend 应用迁移：

```bash
docker compose up -d --wait
docker compose ps
cd backend
uv sync --locked
uv run --locked alembic upgrade head
```

启动后端：

```bash
uv run uvicorn app.main:app --reload
```

访问接口文档：

- Swagger UI：http://127.0.0.1:8000/docs
- OpenAPI：http://127.0.0.1:8000/openapi.json

## API 接口

| Method | Endpoint | Description |
| --- | --- | --- |
| GET | /health | 服务健康检查 |
| GET | /projects | 查询项目列表 |
| GET | /projects/{project_id} | 查询指定项目 |
| POST | /projects | 创建项目 |
| GET | /tasks | 查询任务列表 |
| GET | /tasks/{task_id} | 查询指定任务 |
| POST | /tasks | 创建任务 |
| PATCH | /tasks/{task_id}/status | 更新任务状态 |

## 任务状态机

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running
    pending --> cancelled
    running --> succeeded
    running --> failed
    running --> cancelled
    succeeded --> [*]
    failed --> [*]
    cancelled --> [*]
```

任务创建后默认为 pending。

succeeded、failed 和 cancelled 为终止状态，不允许再次转换。

非法状态转换返回 HTTP 409 Conflict。

当前状态更新仅用于任务管理基础功能，不代表真实 Agent 已执行或完成修复。

## 自动化测试

在 backend 目录运行：

```bash
uv run --locked --no-sync python -m pytest -v
```

测试范围包括：

- Health API。
- Projects API。
- Tasks API。
- 请求体类型与边界值校验。
- 严格整数输入校验。
- 全部 25 种状态转换组合。
- 非法操作的数据完整性验证。
- Fixture 测试数据隔离。

默认测试使用隔离 SQLite 或离线验证，不要求本地 PostgreSQL 或真实密码。真实 PostgreSQL 并发与回滚测试使用临时库，详见[后端验收说明](backend/README.md#postgresql-并发验收)。

## 开发路线

- [x] Stage 01 — 后端基础与工程初始化
- [x] Stage 02 — 数据库与任务管理
- [ ] Stage 03 — 代码库理解与混合检索
- [ ] Stage 04 — Agent 工作流与运行时
- [ ] Stage 05 — Git 与代码修改
- [ ] Stage 06 — 沙箱执行与证据验证
- [ ] Stage 07 — 完整自动修复闭环
- [ ] Stage 08 — 前端与可观测性
- [ ] Stage 09 — 基准测试与性能优化
- [ ] Stage 10 — 部署与项目交付

## 已知限制

- 数据库迁移需显式运行，应用启动不会自动建表或迁移。
- 任务状态更新使用 PostgreSQL 行锁，生产环境的并发容量和超时策略仍待验证。
- 暂未接入真实 Agent 调度与执行。
- 暂未实现身份认证和权限管理。
- 测试通过仅证明被验证的行为符合预期，不代表系统不存在其他缺陷。

## Project Status

Under active development.