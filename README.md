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

Stage 01：后端基础。

已实现：

- 基于 FastAPI 的 REST API。
- Project 项目创建与查询。
- Task 任务创建与查询。
- 基于有限状态机的任务状态管理。
- Pydantic 请求数据校验。
- Service 层业务逻辑封装。
- 自定义业务异常与 HTTP 状态码映射。
- Swagger / OpenAPI 接口文档。
- pytest 自动化测试与测试数据隔离。
- 全部 25 种任务状态转换组合的测试覆盖。

当前使用内存列表存储项目和任务，尚未接入数据库或真实 Agent 执行系统。

## 技术栈

| 类别 | 当前使用 |
| --- | --- |
| 编程语言 | Python 3.11 |
| 后端框架 | FastAPI |
| ASGI Server | Uvicorn |
| 数据校验 | Pydantic |
| 包与环境管理 | uv |
| 自动化测试 | pytest、TestClient |
| 版本控制 | Git |

后续计划引入 PostgreSQL、SQLAlchemy、Alembic、LangGraph、Tree-sitter、pgvector、Docker 和 React。

## 项目结构

```text
repopilot/
├── README.md
└── backend/
    ├── app/
    │   ├── main.py
    │   ├── api/
    │   │   └── routes/
    │   │       ├── health.py
    │   │       ├── projects.py
    │   │       └── tasks.py
    │   ├── schemas/
    │   │   ├── common.py
    │   │   ├── project.py
    │   │   └── task.py
    │   └── services/
    │       └── task_service.py
    ├── tests/
    │   ├── conftest.py
    │   ├── test_health.py
    │   ├── test_projects.py
    │   └── test_tasks.py
    ├── pyproject.toml
    └── uv.lock
```

## 快速启动

环境要求：Python 3.11、uv、Git。

克隆仓库：

```bash
git clone https://github.com/Nouzen6/ai-agent-learning.git
cd ai-agent-learning/projects/repopilot/backend
```

同步依赖：

```bash
uv sync --locked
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
uv run python -m pytest -v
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

最近一次独立复验中，93 项正式测试全部通过。后续修改需要重新运行回归测试确认。

## 开发路线

- [ ] Stage 01 — 后端基础与工程初始化（收尾中）
- [ ] Stage 02 — 数据库与任务管理
- [ ] Stage 03 — 代码库理解与混合检索
- [ ] Stage 04 — Agent 工作流与运行时
- [ ] Stage 05 — Git 与代码修改
- [ ] Stage 06 — 沙箱执行与证据验证
- [ ] Stage 07 — 完整自动修复闭环
- [ ] Stage 08 — 前端与可观测性
- [ ] Stage 09 — 基准测试与性能优化
- [ ] Stage 10 — 部署与项目交付

## 已知限制

- 暂未实现数据库持久化。
- 暂未实现生产级并发控制。
- 暂未接入真实 Agent 调度与执行。
- 暂未实现身份认证和权限管理。
- 测试通过仅证明被验证的行为符合预期，不代表系统不存在其他缺陷。

## Project Status

Under active development.