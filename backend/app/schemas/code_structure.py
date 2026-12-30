"""仅供内部分析使用。签名、装饰器、文档都可能包含敏感字面量。"""

from typing import Literal

from pydantic import BaseModel, Field


class Parameter(BaseModel):
    name: str
    kind: Literal["positional_only", "positional_or_keyword", "var_positional",
                  "keyword_only", "var_keyword"]
    annotation: str | None = Field(repr=False)
    has_default: bool
    default: str | None = Field(repr=False)


class CodeSymbol(BaseModel):
    # 同名定义各占一项。位置由外层文件、定义行和作用域共同描述。
    name: str
    qualified_name: str
    parent_name: str | None
    kind: Literal["class", "function", "method", "nested_function"]
    method_kind: Literal["instance", "static", "class"] | None = None
    is_async: bool
    start_line: int
    definition_line: int
    end_line: int
    parameters: list[Parameter] = Field(default_factory=list, repr=False)
    return_annotation: str | None = Field(default=None, repr=False)
    decorators: list[str] = Field(repr=False)
    bases: list[str] = Field(default_factory=list, repr=False)
    docstring: str | None = Field(repr=False)


class ImportRecord(BaseModel):
    # 每个导入项一条。普通 import 的完整模块名在 name，from 的来源在 module。
    module: str | None
    name: str
    alias: str | None
    level: int
    line_number: int
    scope: str | None


class PythonStructure(BaseModel):
    symbols: list[CodeSymbol] = Field(default_factory=list, repr=False)
    imports: list[ImportRecord] = Field(default_factory=list, repr=False)
    import_statement_count: int = 0
    docstring: str | None = Field(default=None, repr=False)
    error_code: Literal["syntax_error", "node_limit", "depth_limit", "recursion_limit",
                        "timeout", "output_limit", "integer_limit"] | None = None
    error_line: int | None = None
    error_column: int | None = None


class AnalyzedFile(BaseModel):
    relative_path: str
    blob_id: str
    content_hash: str
    structure: PythonStructure


class CodeAnalysis(BaseModel):
    project_id: int
    import_id: int
    commit_hash: str
    status: Literal["succeeded", "partial", "failed", "incomplete"]
    limit_reason: str | None
    python_file_count: int
    parsed_count: int
    failed_count: int
    skipped_count: int
    skipped_by_reason: dict[str, int]
    class_count: int
    function_count: int
    method_count: int
    nested_function_count: int
    async_count: int  # 跨类别属性，不能再加到符号总数里。
    import_statement_count: int
    files: list[AnalyzedFile] = Field(repr=False)
