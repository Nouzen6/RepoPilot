"""复用受超时控制的子进程，避免在服务进程中解析不可信 AST。"""

import os
import subprocess
import sys
from pathlib import Path
from threading import Event, Timer

from app.infrastructure.python_parser import parse_python
from app.schemas.code_structure import PythonStructure

MAX_RESULT_BYTES = 2 * 1024 * 1024
BACKEND = Path(__file__).resolve().parents[2]


class ParserWorkerError(Exception):
    """启动、通信或解释器故障不能当成 Python 语法错误。"""


def _serve() -> None:
    # 子进程按长度读取原始字节；只返回单行 JSON，绝不反序列化 pickle。
    stream = sys.stdin.buffer
    while header := stream.readline():
        size = int(header)
        data = stream.read(size)
        if len(data) != size:
            raise EOFError
        result = parse_python(data.decode("utf-8"))
        payload = result.model_dump_json().encode()
        if len(payload) > MAX_RESULT_BYTES:
            payload = b'{"error_code":"output_limit"}'
        sys.stdout.buffer.write(payload + b"\n")
        sys.stdout.buffer.flush()


def _start() -> subprocess.Popen:
    # -I 忽略用户导入路径。只加入受信任的后端目录，不将目标仓库放入 sys.path。
    command = [
        sys.executable, "-I", "-B", "-W", "ignore", "-c",
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from app.infrastructure.python_worker import _serve; _serve()",
        str(BACKEND),
    ]
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE"}}
    return subprocess.Popen(
        command, cwd=BACKEND, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


class PythonWorker:
    """一次仓库分析复用一个进程。超时只终止本次的子进程，下个文件重新启动。"""

    def __init__(self):
        self.process: subprocess.Popen | None = None

    def close(self) -> None:
        process, self.process = self.process, None
        if process is not None:
            with process:
                if process.poll() is None:
                    process.kill()

    def parse(self, data: bytes, timeout: float) -> tuple[PythonStructure, int]:
        try:
            if self.process is None:
                self.process = _start()
        except OSError:
            raise ParserWorkerError("Cannot start Python parser.") from None
        process = self.process
        expired = Event()

        def interrupt():
            expired.set()
            process.kill()

        # 阻塞在管道写入或读取时也能中止，不依赖 AST 主动检查时间。
        timer = Timer(timeout, interrupt)
        timer.start()
        try:
            process.stdin.write(f"{len(data)}\n".encode() + data)
            process.stdin.flush()
            line = process.stdout.readline(MAX_RESULT_BYTES + 1)
        except OSError:
            line = b""
        finally:
            timer.cancel()
            timer.join()
        if expired.is_set():
            self.close()
            return PythonStructure(error_code="timeout"), 0
        if not line.endswith(b"\n"):
            raise ParserWorkerError("Parser process or output stream failed.")
        try:
            return PythonStructure.model_validate_json(line), len(line) - 1
        except ValueError:
            raise ParserWorkerError("Invalid parser response.") from None
