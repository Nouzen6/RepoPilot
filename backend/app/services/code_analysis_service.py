"""从已成功导入的固定 Git 提交生成内部代码结构，不写入数据库。"""

from collections import Counter
from contextlib import closing
from hashlib import sha256
from time import monotonic

from sqlalchemy.orm import Session

from app.infrastructure.python_worker import PythonWorker
from app.infrastructure.repository_scanner import ScanLimits
from app.schemas.code_structure import AnalyzedFile, CodeAnalysis
from app.schemas.repository_scan import ScannedFile
from app.services.repository_import_service import RepositoryConsistencyError
from app.services.repository_scan_service import scan_import

FILE_TIMEOUT = 5.0
ANALYSIS_TIMEOUT = 60.0
MAX_TOTAL_RESULT_BYTES = 32 * 1024 * 1024


def analyze_import(
    session: Session, import_id: int, *, limits: ScanLimits = ScanLimits()
) -> CodeAnalysis:
    """扫描和解析分开计时。仅保留已通过 #022 过滤的 Python 原始字节。"""
    blobs: dict[str, bytes] = {}

    def collect(item: ScannedFile, data: bytes) -> None:
        if item.language == "Python":
            if item.relative_path in blobs:
                raise RepositoryConsistencyError("Duplicate snapshot path.")
            blobs[item.relative_path] = data

    # 复用原有短事务、来源校验及 Git 限制。扫描结束即关闭 Git 管道。
    scan = scan_import(session, import_id, limits=limits, on_file=collect)
    python_files = [item for item in scan.files if item.language == "Python"]
    skipped = Counter(scan.skipped_by_reason)
    other = scan.accepted_count - len(python_files)
    if other:
        skipped["non_python"] = other

    files: list[AnalyzedFile] = []
    reason = scan.limit_reason
    deadline = monotonic() + ANALYSIS_TIMEOUT
    remaining = MAX_TOTAL_RESULT_BYTES
    with closing(PythonWorker()) as worker:
        for item in python_files:
            seconds = deadline - monotonic()
            if seconds <= 0:
                reason = reason or "analysis_timeout"
                break
            data = blobs.pop(item.relative_path, None)
            if (data is None or len(data) != item.size_bytes
                    or sha256(data).hexdigest() != item.content_hash):
                raise RepositoryConsistencyError("Snapshot content mismatch.")
            result, size = worker.parse(data, min(seconds, FILE_TIMEOUT))
            if size > remaining:
                reason = reason or "analysis_output_limit"
                break
            remaining -= size
            files.append(AnalyzedFile(
                relative_path=item.relative_path, content_hash=item.content_hash,
                blob_id=item.blob_id, structure=result,
            ))
            if result.error_code not in (None, "syntax_error"):
                reason = reason or result.error_code

    if len(files) < len(python_files):
        skipped["not_analyzed"] = len(python_files) - len(files)
    failed = sum(f.structure.error_code is not None for f in files)
    passed = len(files) - failed
    if reason:
        status = "incomplete"
    elif failed:
        status = "partial" if passed else "failed"
    else:
        status = "succeeded"

    # 类别互斥，异步是属性。import a, b 计为一条语句、两个导入项。
    kinds: Counter[str] = Counter()
    async_count = 0
    for file in files:
        for symbol in file.structure.symbols:
            kinds[symbol.kind] += 1
            async_count += int(symbol.is_async)
    return CodeAnalysis(
        project_id=scan.project_id, import_id=scan.import_id, commit_hash=scan.commit_hash,
        status=status, limit_reason=reason, python_file_count=len(python_files),
        parsed_count=passed, failed_count=failed, skipped_count=skipped.total(),
        skipped_by_reason=dict(sorted(skipped.items())), files=files,
        class_count=kinds["class"], function_count=kinds["function"],
        method_count=kinds["method"], nested_function_count=kinds["nested_function"],
        async_count=async_count,
        import_statement_count=sum(f.structure.import_statement_count for f in files),
    )
