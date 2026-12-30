"""单文件静态分析。只处理文本和语法树，不加载目标模块。"""

import ast
import tokenize
from io import StringIO

from app.schemas.code_structure import CodeSymbol, ImportRecord, Parameter, PythonStructure

MAX_NODES = 50_000
MAX_DEPTH = 100
MAX_DOCSTRING = 1024
Definition = ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def _tree_limit(tree: ast.Module) -> str | None:
    # 显式栈先检查整棵树（包括表达式），避免递归遍历过深。
    stack = [(tree, 0)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if count > MAX_NODES:
            return "node_limit"
        if depth > MAX_DEPTH:
            return "depth_limit"
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return None


def _docstring(node: ast.Module | Definition) -> str | None:
    value = ast.get_docstring(node, clean=False)
    if value is None:
        return None
    # 字符串转义可能产生孤立代理码位，避免无法序列化为 UTF-8。
    return value[:MAX_DOCSTRING].encode("utf-8", "backslashreplace").decode()


def _parameters(args: ast.arguments) -> list[Parameter]:
    result = []

    def add(arg: ast.arg, kind: str, default: ast.expr | None = None) -> None:
        # 仅将表达式转成语法文本。显式 None 是 Constant 节点，不是缺省哨兵。
        result.append(Parameter(
            name=arg.arg, kind=kind, has_default=default is not None,
            annotation=ast.unparse(arg.annotation) if arg.annotation else None,
            default=ast.unparse(default) if default is not None else None,
        ))

    positional = args.posonlyargs + args.args
    # 两种位置参数共用 defaults，默认值与最右边的参数对齐。
    defaults = [None] * (len(positional) - len(args.defaults)) + args.defaults
    for i, (arg, default) in enumerate(zip(positional, defaults, strict=True)):
        kind = "positional_only" if i < len(args.posonlyargs) else "positional_or_keyword"
        add(arg, kind, default)
    if args.vararg:
        add(args.vararg, "var_positional")
    for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        add(arg, "keyword_only", default)
    if args.kwarg:
        add(args.kwarg, "var_keyword")
    return result


def _decorator_lines(source: str) -> dict[int, int]:
    # @ 后可换行再写表达式，decorator_list[0].lineno 不一定是 @ 所在行。
    # 只认逻辑行首的 @，忽略括号中的换行、注释和矩阵乘法。
    starts = {}
    first = None
    at_start = True
    for token in tokenize.generate_tokens(StringIO(source).readline):
        if token.type == tokenize.NEWLINE:
            at_start = True
        elif at_start and token.type not in (
            tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT, tokenize.NL
        ):
            at_start = False
            if token.string == "@":
                first = first or token.start[0]
            elif first is not None:
                starts[token.start[0]] = first
                first = None
    return starts


class _OutputLimit(Exception):
    pass


class _Visitor(ast.NodeVisitor):
    def __init__(self, starts: dict[int, int]):
        self.starts = starts
        self.parents: list[CodeSymbol] = []
        self.result = PythonStructure()
        self.remaining = 2_000_000

    def _charge(self, *names: str | None) -> None:
        # 长作用域或 from 模块名可被重复数万次，在 JSON 序列化前限制放大。
        self.remaining -= sum(len(name) for name in names if name)
        if self.remaining < 0:
            raise _OutputLimit

    def _definition(self, node: Definition) -> None:
        parent = self.parents[-1] if self.parents else None
        scope = parent.qualified_name if parent else None
        # if、try 等语句不引入词法作用域，只有类和函数进入栈。
        decorators = [ast.unparse(expr) for expr in node.decorator_list]
        kind = "function"
        method = None
        if isinstance(node, ast.ClassDef):
            kind = "class"
        elif parent and parent.kind == "class":
            kind = "method"
            # 只按直接写出的装饰器判断，不尝试运行代码或推断别名绑定。
            method = "instance"
            for decorator in decorators:
                if decorator in ("staticmethod", "builtins.staticmethod"):
                    method = "static"
                    break
                if decorator in ("classmethod", "builtins.classmethod"):
                    method = "class"
                    break
        elif parent:
            kind = "nested_function"

        self._charge(scope, scope, node.name)
        symbol = CodeSymbol(
            name=node.name, parent_name=scope, kind=kind, method_kind=method,
            qualified_name=f"{scope}.{node.name}" if scope else node.name,
            is_async=isinstance(node, ast.AsyncFunctionDef),
            start_line=self.starts.get(node.lineno, node.lineno),
            definition_line=node.lineno, end_line=node.end_lineno,
            decorators=decorators,
            docstring=_docstring(node),
        )
        if isinstance(node, ast.ClassDef):
            symbol.bases = [ast.unparse(base) for base in node.bases]
        else:
            symbol.parameters = _parameters(node.args)
            if node.returns:
                symbol.return_annotation = ast.unparse(node.returns)

        self.result.symbols.append(symbol)
        self.parents.append(symbol)
        # 递归处理定义体中的语句，离开定义后恢复外层作用域。
        for statement in node.body:
            self.visit(statement)
        self.parents.pop()

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = _definition

    def _import(self, node: ast.Import | ast.ImportFrom) -> None:
        self.result.import_statement_count += 1
        for item in node.names:
            self._charge(node.module if isinstance(node, ast.ImportFrom) else None,
                         self.parents[-1].qualified_name if self.parents else None)
            self.result.imports.append(ImportRecord(
                module=node.module if isinstance(node, ast.ImportFrom) else None,
                level=node.level if isinstance(node, ast.ImportFrom) else 0,
                name=item.name, alias=item.asname, line_number=node.lineno,
                scope=self.parents[-1].qualified_name if self.parents else None,
            ))

    visit_Import = visit_ImportFrom = _import


def parse_python(source: str) -> PythonStructure:
    """解析单个 UTF-8 文本。仓库中的不可信输入由独立进程调用本函数。"""
    source = source.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    try:
        tree = ast.parse(source, filename="<snapshot>")
        if reason := _tree_limit(tree):
            return PythonStructure(error_code=reason)
        visitor = _Visitor(_decorator_lines(source))
        visitor.visit(tree)
        result = visitor.result
        result.docstring = _docstring(tree)
        result.symbols.sort(key=lambda item: item.start_line)
        result.imports.sort(key=lambda item: item.line_number)
        return result
    except SyntaxError as exc:
        # 不返回 msg、text 或 traceback，它们可能含源码或凭据。
        code = "depth_limit" if exc.msg == "too many nested parentheses" else "syntax_error"
        if exc.msg.startswith("Exceeds the limit") and "integer string conversion" in exc.msg:
            code = "integer_limit"
        return PythonStructure(error_code=code, error_line=exc.lineno, error_column=exc.offset)
    except ValueError as exc:
        # 大型十六进制常量可通过 ast.parse，但 unparse 转为十进制时仍受解释器限制。
        if str(exc).startswith("Exceeds the limit") and "integer string conversion" in str(exc):
            return PythonStructure(error_code="integer_limit")
        raise
    except _OutputLimit:
        return PythonStructure(error_code="output_limit")
    except RecursionError:
        return PythonStructure(error_code="recursion_limit")
