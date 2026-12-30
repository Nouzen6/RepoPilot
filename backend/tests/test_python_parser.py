"""只解析字符串，所有表达式均应保持为语法，不可求值。"""

import ast
from contextlib import closing

import pytest

from app.infrastructure import python_worker as worker
from app.infrastructure.python_parser import parse_python


def test_scopes_kinds_and_repeated_names():
    result = parse_python('''"""模块"""
class A(Base[T], mixins.Log):
    """类说明"""
    def run(self):
        if enabled:
            async def validate(): pass
        class Local:
            def run(self): pass
    @classmethod
    def create(cls): pass
    @staticmethod
    async def load(): pass
class B:
    def run(self): pass
if flag:
    def foo(): pass
else:
    def foo(): pass
async def fetch(): pass
''')
    assert result.docstring == "模块"
    assert [(s.qualified_name, s.kind, s.method_kind, s.is_async) for s in result.symbols] == [
        ("A", "class", None, False),
        ("A.run", "method", "instance", False),
        ("A.run.validate", "nested_function", None, True),
        ("A.run.Local", "class", None, False),
        ("A.run.Local.run", "method", "instance", False),
        ("A.create", "method", "class", False),
        ("A.load", "method", "static", True),
        ("B", "class", None, False),
        ("B.run", "method", "instance", False),
        ("foo", "function", None, False),
        ("foo", "function", None, False),
        ("fetch", "function", None, True),
    ]
    symbols = result.symbols
    assert symbols[0].bases == ["Base[T]", "mixins.Log"]
    assert symbols[0].docstring == "类说明"
    assert symbols[4].parent_name == "A.run.Local"
    assert symbols[1].parameters[0].name == "self"
    assert symbols[5].parameters[0].name == "cls"
    assert symbols[6].parameters == []
    assert [s.definition_line for s in symbols if s.name == "foo"] == [16, 18]


def test_parameters_right_alignment_and_annotations():
    symbol, = parse_python("""
def f(a, b: int = 2, /, c: list[str] | None = None, *xs: float,
      required, optional=None, **kw: object) -> dict[str, list[int]]:
    pass
""").symbols
    assert [(p.name, p.kind, p.annotation, p.has_default, p.default)
            for p in symbol.parameters] == [
        ("a", "positional_only", None, False, None),
        ("b", "positional_only", "int", True, "2"),
        ("c", "positional_or_keyword", "list[str] | None", True, "None"),
        ("xs", "var_positional", "float", False, None),
        ("required", "keyword_only", None, False, None),
        ("optional", "keyword_only", None, True, "None"),
        ("kw", "var_keyword", "object", False, None),
    ]
    assert symbol.return_annotation == "dict[str, list[int]]"


def test_decorators_and_multiline_positions():
    source = """# 中文
@(
    wrapper
)
@register(
    '中文',
)
async def example(
    arg: int = factory(),
):
    return arg

@single
class A: pass
def b(): pass
"""
    func, cls, plain = parse_python("\ufeff" + source.replace("\n", "\r\n")).symbols
    assert (func.start_line, func.definition_line, func.end_line) == (2, 8, 11)
    assert func.decorators == ["wrapper", "register('中文')"]
    assert func.parameters[0].default == "factory()"
    assert (cls.start_line, cls.definition_line, cls.end_line) == (13, 14, 14)
    assert (plain.start_line, plain.definition_line, plain.end_line) == (15, 15, 15)


def test_import_statements_and_items():
    result = parse_python("""import os, sys
import numpy as np
from fastapi import APIRouter
from app.services import task_service
from . import utils
from module import *
class A:
    def run(self):
        from ..models import Project as P
""")
    assert result.import_statement_count == 7
    assert [(i.module, i.name, i.alias, i.level, i.line_number, i.scope)
            for i in result.imports] == [
        (None, "os", None, 0, 1, None), (None, "sys", None, 0, 1, None),
        (None, "numpy", "np", 0, 2, None), ("fastapi", "APIRouter", None, 0, 3, None),
        ("app.services", "task_service", None, 0, 4, None),
        (None, "utils", None, 1, 5, None), ("module", "*", None, 0, 6, None),
        ("models", "Project", "P", 2, 9, "A.run"),
    ]


def test_docstring_limit_and_empty():
    empty = parse_python("")
    assert not empty.symbols and not empty.imports and empty.error_code is None
    symbol, = parse_python("def f():\n    '" + "中" * 1300 + "'").symbols
    assert symbol.docstring == "中" * 1024


def test_safe_syntax_error():
    result = parse_python("pass\ndef private_marker(:\n")
    assert (result.error_code, result.error_line, result.error_column) == ("syntax_error", 2, 20)
    assert "private_marker" not in result.model_dump_json()


@pytest.mark.parametrize(("source", "reason"), [
    ("x = " + "1+" * 150 + "1", "depth_limit"),
    ("pass\n" * 50_000, "node_limit"),
    ("(" * 250 + "1" + ")" * 250, "depth_limit"),
])
def test_resource_limits(source, reason):
    assert parse_python(source).error_code == reason


def test_recursion_and_system_failure_are_distinct(monkeypatch):
    def crash(*args, **kwargs):
        raise RecursionError

    monkeypatch.setattr(ast, "parse", crash)
    assert parse_python("pass").error_code == "recursion_limit"

    def failed(*args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(ast, "parse", failed)
    with pytest.raises(MemoryError):
        parse_python("pass")


def test_worker_timeout_and_restart():
    # 极短时限覆盖真实子进程的冷启动。下一次请求应使用新的进程。
    with closing(worker.PythonWorker()) as child:
        result, _ = child.parse(b"pass\n" * 50_000, 0.000001)
        assert result.error_code == "timeout" and child.process is None
        result, _ = child.parse(b"def ok(): pass", 5)
        assert result.symbols[0].name == "ok"
    assert child.process is None


def test_start_failure_is_not_syntax(monkeypatch):
    def fail():
        raise OSError("internal marker")

    monkeypatch.setattr(worker, "_start", fail)
    with pytest.raises(worker.ParserWorkerError) as caught:
        worker.PythonWorker().parse(b"", 1)
    assert "internal marker" not in str(caught.value)


def test_duplicate_definitions_inside_nested_class():
    result = parse_python("""class Outer:
    class Inner:
        @builtins.staticmethod
        def f(): pass
        @builtins.classmethod
        def f(cls): pass
""")
    first, second = result.symbols[-2:]
    assert first.qualified_name == second.qualified_name == "Outer.Inner.f"
    assert (first.method_kind, first.definition_line) == ("static", 4)
    assert (second.method_kind, second.definition_line) == ("class", 6)


def test_large_results_and_integer_limits_do_not_break_next_file():
    # 十六进制可通过语法检查，但转换为十进制文本时可能超过 Python 限制。
    with closing(worker.PythonWorker()) as child:
        for value in (b"0x" + b"f" * 4096, b"9" * 5000):
            result, _ = child.parse(b"def f(x=" + value + b"): pass", 5)
            assert result.error_code == "integer_limit"
        result, _ = child.parse(b"def f(): pass\n" * 10_000, 5)
        assert result.error_code == "output_limit"
        result, _ = child.parse(b"def recovered(): pass", 5)
        assert result.symbols[0].name == "recovered"
