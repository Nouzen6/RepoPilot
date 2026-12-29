from typing import Literal

from pydantic import BaseModel, Field


class ScannedFile(BaseModel):
    """单文件元数据。保留 blob ID 便于以后按版本读取，不返回源码。"""

    relative_path: str
    filename: str
    extension: str
    language: str
    size_bytes: int
    line_count: int
    content_hash: str
    blob_id: str


class RepositoryScan(BaseModel):
    project_id: int = Field(strict=True, gt=0)
    import_id: int = Field(strict=True, gt=0)
    commit_hash: str
    complete: bool
    limit_reason: Literal[
        "tree_bytes", "tree_entries", "path_bytes", "read_bytes",
        "accepted_files", "accepted_bytes", "timeout",
    ] | None
    accepted_count: int
    skipped_count: int
    accepted_bytes: int
    read_bytes: int
    files: list[ScannedFile]
    skipped_by_reason: dict[str, int]
