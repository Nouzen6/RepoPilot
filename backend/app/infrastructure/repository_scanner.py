"""固定提交扫描。只处理 Git 对象，永远不把树里的路径传给文件系统。"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath, PureWindowsPath
from time import monotonic

from app.infrastructure import git_client as git
from app.schemas.repository_scan import RepositoryScan, ScannedFile


@dataclass(frozen=True)
class ScanLimits:
    # 已接受的文本和实际读取的原始数据分别计费，避免大量伪装文件耗尽资源。
    max_file_bytes: int = 512 * 1024
    max_files: int = 10_000
    max_total_bytes: int = 50 * 1024 * 1024
    max_read_bytes: int = 64 * 1024 * 1024
    max_tree_bytes: int = 16 * 1024 * 1024
    max_entries: int = 100_000
    timeout_seconds: float = 60

    def __post_init__(self):
        for name, value in vars(self).items():
            if name == "timeout_seconds":
                if type(value) not in (int, float) or not 0 < value <= 3600:
                    raise ValueError("Invalid scan timeout.")
            elif type(value) is not int or value < 0:
                raise ValueError("Invalid scan limit.")


LANGUAGES = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".java": "Java", ".go": "Go",
    ".md": "Markdown", ".sql": "SQL", ".yaml": "YAML", ".yml": "YAML", ".toml": "TOML",
}
SPECIAL = {"dockerfile": "Dockerfile", "requirements.txt": "Requirements"}
EXCLUDED = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    "dist", "build", ".idea", ".vscode", ".mypy_cache", ".ruff_cache", ".tox", ".next",
}
# 对路径中每一段都先检查敏感名称，包括看似合法的 credentials.yaml 和 key.pem.py。
SENSITIVE = re.compile(
    r"(^|[._-])(credentials?|secrets?|passwords?|tokens?|api[_-]?keys?|service[_-]?accounts?|"
    r"private[_-]?keys?|id_rsa|id_dsa|id_ecdsa|id_ed25519|netrc|npmrc|pypirc)([._-]|$)"
    r"|\.(env|pem|key|p12|pfx|ppk|crt|cer|der|jks|keystore|db|sqlite3?|log)([._-]|$)"
)


def _classify(entry: git.TreeEntry) -> tuple[PurePosixPath, str] | str:
    """返回相对路径和语言，或单个跳过原因，确保每条记录只统计一次。"""
    if entry.mode == b"120000":
        return "symlink"
    if entry.mode == b"160000":
        return "submodule"
    if entry.mode not in (b"100644", b"100755"):
        return "non_regular"
    try:
        name = entry.path.decode("utf-8")
    except UnicodeDecodeError:
        return "invalid_path_encoding"
    parts = name.casefold().split("/")
    if (not name.isprintable() or any(c in name for c in '\\:*?"<>|')
            or any(not p or p.endswith((".", " ")) or PureWindowsPath(p).is_reserved()
                   for p in parts)):
        return "unsafe_path"
    if any(p in EXCLUDED for p in parts[:-1]):
        return "excluded_directory"
    if any(SENSITIVE.search(p) or p.startswith(".env") or p in {".aws", ".ssh", ".gnupg"}
           for p in parts):
        return "sensitive"
    path = PurePosixPath(name)
    language = SPECIAL.get(parts[-1]) or LANGUAGES.get(path.suffix.lower())
    return (path, language) if language else "unsupported_type"


def _metadata(path: PurePosixPath, language: str, oid: str, data: bytes) -> ScannedFile | str:
    # UTF-16/32 BOM、无效 UTF-8 与含 NUL 或异常控制字符的二进制分别统计。
    if data.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")):
        return "unsupported_encoding"
    if re.search(rb"[\x00-\x08\x0b\x0e-\x1f\x7f]", data):
        return "binary"
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "unsupported_encoding"
    # LF、CRLF、CR 均视为一个换行，尾部不多算一行。空文本为 0 行。
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.count("\n") + int(bool(normalized) and not normalized.endswith("\n"))
    return ScannedFile(
        relative_path=str(path), filename=path.name, extension=path.suffix.lower(),
        language=language, size_bytes=len(data), line_count=lines,
        content_hash=sha256(data).hexdigest(), blob_id=oid,
    )


FileConsumer = Callable[[ScannedFile, bytes], None]


def scan_repository(
    path: Path, commit_hash: str, *, project_id: int, import_id: int,
    limits: ScanLimits = ScanLimits(), on_file: FileConsumer | None = None,
) -> RepositoryScan:
    """达到总预算返回部分结果。仓库、提交或对象损坏则向上抛出 Git 异常。"""
    deadline = monotonic() + limits.timeout_seconds
    files: list[ScannedFile] = []
    skipped: Counter[str] = Counter()
    accepted_bytes = read_bytes = 0
    reason = None
    try:
        with git.open_snapshot(
            path, commit_hash, deadline=deadline, max_tree_bytes=limits.max_tree_bytes,
            max_entries=limits.max_entries,
        ) as (entries, reader):
            for entry in entries:
                if monotonic() >= deadline:
                    raise git.GitTimeoutError("Scan deadline exceeded.")
                candidate = _classify(entry)
                if isinstance(candidate, str):
                    skipped[candidate] += 1
                    continue
                if len(files) >= limits.max_files:
                    raise git.SnapshotLimitError("accepted_files")
                data = reader.read_blob(entry.oid, limits.max_file_bytes,
                                        limits.max_read_bytes - read_bytes)
                if data is None:
                    skipped["file_too_large"] += 1
                    continue
                read_bytes += len(data)
                item = _metadata(*candidate, entry.oid, data)
                if isinstance(item, str):
                    skipped[item] += 1
                    continue
                if accepted_bytes + item.size_bytes > limits.max_total_bytes:
                    raise git.SnapshotLimitError("accepted_bytes")
                files.append(item)
                accepted_bytes += item.size_bytes
                # 仅将通过过滤与预算检查的同一份 blob 交给内部分析器，不重新读取工作树。
                if on_file is not None:
                    on_file(item, data)
    except git.SnapshotLimitError as exc:
        reason = str(exc)
    except git.GitTimeoutError:
        reason = "timeout"

    files.sort(key=lambda item: item.relative_path)
    return RepositoryScan(
        project_id=project_id, import_id=import_id, commit_hash=commit_hash,
        complete=reason is None, limit_reason=reason, accepted_count=len(files),
        skipped_count=skipped.total(), accepted_bytes=accepted_bytes, read_bytes=read_bytes,
        files=files, skipped_by_reason=dict(sorted(skipped.items())),
    )
