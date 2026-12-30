# RepoPilot

面向代码库理解、自动修复与证据验证的软件工程智能体。

修复建议需要回答三个问题：依据哪一版代码、改动涉及哪些定义、测试结论是否仍然适用。RepoPilot 从固定 Git 提交出发，把项目、任务、仓库导入记录和代码结构关联起来，为后续检索和修复验证提供可追溯的输入。

**当前进度**　已完成后端基础、任务管理、仓库导入、固定提交扫描和 Python 静态解析。混合检索、Agent 自动修复、沙箱和证据验证仍在规划中。

## 当前能力

- **项目与任务**　创建项目和任务，查询列表与详情。任务状态转换由服务层校验，PostgreSQL 行锁保护同一任务的并发更新。
- **仓库导入**　支持公开 GitHub HTTPS 仓库。数据库记录导入状态、提交 ID、分支或错误码，工作目录按项目 ID 隔离。
- **固定版本扫描**　从指定提交读取 Git 对象，过滤敏感文件名、符号链接、子模块、二进制内容和超限文件，保留相对路径、blob ID 和原始字节的 SHA-256。
- **Python 结构分析**　用标准库 AST 提取类、函数、作用域、参数、装饰器、导入项和行号。解析在独立进程中进行，不导入或执行目标模块。

## 架构

~~~mermaid
flowchart TD
    Client[HTTP 客户端] --> Router[FastAPI 路由与 Pydantic 校验]
    Router --> Service[项目、任务与导入服务]
    Service --> Repo[Repository 数据访问]
    Repo --> DB[(PostgreSQL)]
    Service --> Git[Git Client 与 Workspace]
    Analysis[内部分析服务] -->|读取导入记录| Repo
    Analysis --> Scanner[固定提交扫描]
    Scanner -->|读取提交树与 blob| Git
    Scanner -->|通过过滤的 Python 字节| AST[隔离的 AST 解析进程]
    AST --> Result[文件与符号元数据]
~~~

| 层次 | 技术 |
| --- | --- |
| 后端 | Python 3.11、FastAPI、Pydantic、Uvicorn |
| 数据 | SQLAlchemy、psycopg、PostgreSQL 17、Alembic |
| 代码分析 | Git CLI、Python ast 与 tokenize |
| 工程 | Docker Compose、uv、pytest |

数据库镜像包含 pgvector。当前业务不需要向量索引。

## 目录

~~~text
RepoPilot/
├── compose.yaml           PostgreSQL 服务与数据卷
├── .env.example           配置模板
├── backend/
│   ├── app/
│   │   ├── api/           HTTP 路由
│   │   ├── core/          配置
│   │   ├── db/            Engine、Session 与 Base
│   │   ├── infrastructure/  Git、工作区、扫描与解析
│   │   ├── models/        ORM 模型
│   │   ├── repositories/  数据访问
│   │   ├── schemas/       请求、响应及分析结果
│   │   ├── services/      业务规则与事务
│   │   └── main.py        应用入口
│   ├── alembic/           迁移脚本
│   ├── tests/             默认测试
│   ├── integration_tests/ PostgreSQL 专项测试
│   ├── pyproject.toml
│   └── uv.lock
└── workspace/             本地生成，Git 忽略
~~~

## 快速启动

需要 Python 3.11、uv、Git 和带 Compose 的 Docker。以下命令使用 PowerShell。

~~~powershell
git clone https://github.com/Nouzen6/RepoPilot.git
Set-Location RepoPilot
if (!(Test-Path .env)) { Copy-Item .env.example .env }
~~~

在根目录的 `.env` 设置唯一、非空的 `POSTGRES_PASSWORD` 和可用的 `POSTGRES_HOST_PORT`。例如宿主机可选 15432，容器内部始终为 5432。已有数据卷请使用初始化时的凭据。系统环境变量优先于文件配置。

首次启动本地数据库并应用迁移。已有同名容器时，先用 `docker compose ps` 确认归属，健康的现有服务可直接复用。

~~~powershell
docker compose config --quiet
docker compose up -d --wait
Set-Location backend
uv sync --locked
uv run --locked --no-sync alembic upgrade head
uv run --locked --no-sync uvicorn app.main:app --reload
~~~

访问 [Swagger UI](http://127.0.0.1:8000/docs)、[OpenAPI](http://127.0.0.1:8000/openapi.json) 或 [健康检查](http://127.0.0.1:8000/health)。应用启动不会自动迁移。新数据库的项目和任务列表为空。

## API

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 进程健康检查 |
| GET / POST | `/projects` | 列出或创建项目 |
| GET | `/projects/{project_id}` | 项目详情 |
| GET / POST | `/tasks` | 列出或创建任务 |
| GET | `/tasks/{task_id}` | 任务详情 |
| PATCH | `/tasks/{task_id}/status` | 更新任务状态 |
| GET / POST | `/projects/{project_id}/imports` | 查看历史或同步导入 |
| GET | `/imports/{import_id}` | 导入详情 |

创建项目时提供名称和仓库 URL。使用返回的项目 ID 发起导入。HTTP 201 表示已创建导入记录，仍需检查响应中的 `status` 和 `error_code`。扫描及 AST 分析目前仅提供内部 Python 服务。

## 测试

在 `backend/` 运行默认测试。默认套件使用临时 Git 仓库和隔离 SQLite，无需开发数据库或 GitHub 连接。

~~~powershell
uv run --locked --no-sync python -m pytest -q
~~~

本次迁移验收通过 296 项默认测试和 59 项 PostgreSQL 专项测试。专项测试需要本地数据库和创建临时库的权限，详见[后端运行与测试说明](backend/README.md)。

## 开发路线和边界

| 阶段 | 状态 | 内容 |
| --- | --- | --- |
| Stage 01 | 已完成 | FastAPI 基础、参数校验与接口测试 |
| Stage 02 | 已完成 | 持久化、数据库迁移、任务状态机与并发验证 |
| Stage 03 | 开发中 | 已实现仓库导入、扫描、Python 结构解析。后续开发分块与混合检索 |
| 后续阶段 | 规划中 | Agent 工作流、代码修改、沙箱执行与证据验证 |

当前面向本地开发，尚无身份认证和权限控制。导入为同步操作，任务状态不会触发真实 Agent。解析子进程有时间和输出限制，尚无操作系统级资源沙箱。文件名过滤无法发现全部敏感内容，分析结果中的默认值和文档字符串也可能包含敏感信息。
