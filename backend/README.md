# RepoPilot

Evidence-driven Software Engineering Agent

后端采用模块化单体架构。应用入口预留在 `app/main.py`，API 路由预留在 `app/api/routes/`。

## 本地环境

在本目录使用 Python 3.11 和 uv。将示例中的解释器路径替换为本机 Python 3.11 的完整路径。

```powershell
uv sync --locked --no-python-downloads --python "C:\path\to\python.exe"
uv run --locked python --version
```

`pyproject.toml` 声明项目的 Python 及依赖要求。`uv.lock` 记录解析后的具体版本，`.venv/` 保存本地虚拟环境。
