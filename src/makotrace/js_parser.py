"""现代 JavaScript 解析后端：tree-sitter-javascript → ESTree 兼容 AST。

为什么换后端：
- 原 esprima 4.0.1 只到 ES2017，`?.` / `??` 直接抛解析错误；
- tree-sitter-javascript 覆盖 ES2020+ 常用语法（可选链、空值合并、类字段、逻辑赋值等，
  以实际语法树为准），且提供 Windows / Python 3.9 的官方 wheel，无需本地编译。

设计：
- 不重写、不删除用户源码中的 `?.` / `??`；直接解析原文，再把 CST 映射成
  ESTree 形状的只读节点（`type` / `loc` / 各字段），供 `js_adapter` 复用；
- 可选链保留为 ESTree 的 `ChainExpression` + `MemberExpression/CallExpression.optional`，
  `a?.b ?? c` 保留为 `LogicalExpression(operator="??")`；
- 解析失败（含 tree-sitter 的错误恢复）整个 script 块计入 errors，不产出半成品符号。

支持边界（诚实说明）：
- 仅 JavaScript（含 JSX 语法树，但 JSX 语义未映射）；TypeScript 语法会报错；
- 解析器版本锁定在已验证区间，语法树节点名变化时本模块需要同步；
- 本模块只负责「源码 → AST」，调用图语义仍在 `js_adapter.py`。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

try:  # 可选依赖：未安装时纯 Python 功能（scan / diff / Python calls）不受影响
    import tree_sitter_javascript
    from tree_sitter import Language, Parser
except ImportError:  # pragma: no cover - 由调用方按 HAS_JS_PARSER 报告
    tree_sitter_javascript = None
    Language = None  # type: ignore[assignment]
    Parser = None  # type: ignore[assignment]

try:  # Round 3：TypeScript / TSX 语法（同样是可选依赖）
    import tree_sitter_typescript
except ImportError:
    tree_sitter_typescript = None

PARSER_NAME = "tree-sitter-javascript"
PARSER_REQUIREMENT = "tree-sitter>=0.23.2,<0.24 与 tree-sitter-javascript>=0.23.1,<0.24"

_LOAD_ERROR: Optional[str] = None
_LANGUAGE: Any = None
_PARSER: Any = None

HAS_JS_PARSER = False
if Language is not None and Parser is not None:
    try:
        _LANGUAGE = Language(tree_sitter_javascript.language())
        _PARSER = Parser(_LANGUAGE)
        HAS_JS_PARSER = True
    except Exception as exc:  # pragma: no cover - ABI / wheel 不匹配
        _LOAD_ERROR = f"{type(exc).__name__}: {exc}"

_TS_PARSER: Any = None
_TSX_PARSER: Any = None
HAS_TS_PARSER = False
_TS_LOAD_ERROR: Optional[str] = None
if HAS_JS_PARSER and tree_sitter_typescript is not None:
    try:
        _TS_PARSER = Parser(Language(tree_sitter_typescript.language_typescript()))
        _TSX_PARSER = Parser(Language(tree_sitter_typescript.language_tsx()))
        HAS_TS_PARSER = True
    except Exception as exc:  # pragma: no cover
        _TS_LOAD_ERROR = f"{type(exc).__name__}: {exc}"


def backend_info() -> Dict[str, str]:
    """返回后端与版本信息，供 `calls` / 文档展示。"""
    info = {"name": PARSER_NAME, "requirement": PARSER_REQUIREMENT}
    if HAS_JS_PARSER:
        try:
            from importlib.metadata import version
            info["tree_sitter"] = version("tree-sitter")
            info["tree_sitter_javascript"] = version("tree-sitter-javascript")
        except Exception:  # pragma: no cover - 元数据缺失不影响解析
            pass
    elif _LOAD_ERROR:
        info["error"] = _LOAD_ERROR
    return info


class JSParseError(Exception):
    """源码存在语法错误；携带 script 内相对行号（1 基）。"""

    def __init__(self, message: str, line: int = 1, column: int = 1):
        super().__init__(message)
        self.line = line
        self.column = column


# ---------------------------------------------------------------- AST 节点

class Position:
    __slots__ = ("line", "column")

    def __init__(self, line: int, column: int):
        self.line = line        # 1 基，与 esprima 一致
        self.column = column    # 0 基，与 esprima 一致


class SourceLocation:
    __slots__ = ("start", "end")

    def __init__(self, start: Position, end: Position):
        self.start = start
        self.end = end


class JSNode:
    """ESTree 风格节点：`type` + 任意字段 + `loc`；`toDict()` 供结构指纹使用。"""

    def __init__(self, type: str, loc: Optional[SourceLocation] = None, **fields: Any):
        self.type = type
        self.loc = loc
        for name, value in fields.items():
            setattr(self, name, value)

    def toDict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"type": self.type}
        for name, value in vars(self).items():
            if name in ("type", "loc", "_write_text"):
                continue
            out[name] = _plain(value)
        return out

    def __repr__(self) -> str:  # 调试友好
        return f"<JSNode {self.type}>"


def _plain(value: Any) -> Any:
    if isinstance(value, JSNode):
        return value.toDict()
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


# ---------------------------------------------------------------- 字符串工具

_ESCAPE_RE = re.compile(r"\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", re.S)
_SIMPLE_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f",
                   "v": "\v", "0": "\0"}


def _decode_escape(match: "re.Match[str]") -> str:
    body = match.group(1)
    try:
        if body.startswith("u{"):
            return chr(int(body[2:-1], 16))
        if body.startswith("u") and len(body) == 5:
            return chr(int(body[1:], 16))
        if body.startswith("x") and len(body) == 3:
            return chr(int(body[1:], 16))
    except ValueError:
        return body
    return _SIMPLE_ESCAPES.get(body, body)


def _decode_string(raw: str) -> str:
    """把 JS 字符串字面量（含引号）解码成展示用值；不追求 100% 规范。"""
    if len(raw) >= 2 and raw[0] in "'\"" and raw[-1] == raw[0]:
        body = raw[1:-1]
    else:
        body = raw
    return _ESCAPE_RE.sub(_decode_escape, body)


# ---------------------------------------------------------------- CST → ESTree

_CHAIN_TYPES = ("member_expression", "subscript_expression", "call_expression")
_LOGICAL_OPERATORS = {"&&", "||", "??"}


class _Converter:
    def __init__(self, source: bytes):
        self.source = source

    # -- 基础 ---------------------------------------------------------

    def text(self, node: Any) -> str:
        return self.source[node.start_byte:node.end_byte].decode("utf-8", "replace")

    def loc(self, node: Any) -> SourceLocation:
        start_row, start_col = node.start_point
        end_row, end_col = node.end_point
        return SourceLocation(Position(start_row + 1, start_col),
                              Position(end_row + 1, end_col))

    def named(self, node: Any) -> List[Any]:
        return [child for child in node.named_children if child.type != "comment"]

    def has_token(self, node: Any, *types: str) -> bool:
        return any(child.type in types for child in node.children)

    def field(self, node: Any, name: str) -> Optional[Any]:
        return node.child_by_field_name(name)

    def first_named(self, node: Any) -> Optional[Any]:
        named = self.named(node)
        return named[0] if named else None

    def operator(self, node: Any) -> str:
        op = self.field(node, "operator")
        if op is not None:
            return self.text(op)
        for child in node.children:
            if not child.is_named and child.type not in ("(", ")", ",", "..."):
                return child.type
        return ""

    def node(self, type: str, ts: Any, **fields: Any) -> JSNode:
        result = JSNode(type, self.loc(ts), **fields)
        if type in ("AssignmentExpression", "UpdateExpression"):
            # Exact spelling for evidence only. Keep formatting out of fingerprints.
            result._write_text = self.text(ts)
        return result

    def unknown(self, ts: Any) -> JSNode:
        children = [self.any(child) for child in self.named(ts)]
        return self.node("UnknownExpression", ts, raw_type=ts.type,
                         children=[child for child in children if child is not None])

    def any(self, ts: Optional[Any]) -> Optional[JSNode]:
        if ts is None:
            return None
        if ts.type in _STATEMENT_TYPES:
            return self.statement(ts)
        return self.expr(ts)

    def strip_parens(self, ts: Optional[Any]) -> Optional[Any]:
        while ts is not None and ts.type == "parenthesized_expression":
            inner = self.named(ts)
            ts = inner[0] if inner else None
        return ts

    def maybe_expr(self, ts: Optional[Any]) -> Optional[JSNode]:
        if ts is None or ts.type == "empty_statement":
            return None
        return self.expr(self.strip_parens(ts))

    # -- 语句 ---------------------------------------------------------

    def program(self, root: Any) -> JSNode:
        return self.node("Program", root,
                         body=[self.statement(child) for child in self.named(root)],
                         sourceType="module")

    def statement(self, ts: Any) -> JSNode:
        t = ts.type
        if t == "expression_statement":
            return self.node("ExpressionStatement", ts,
                             expression=self.expr(self.first_named(ts)))
        if t == "empty_statement":
            return self.node("EmptyStatement", ts)
        if t == "statement_block":
            return self.node("BlockStatement", ts,
                             body=[self.statement(child) for child in self.named(ts)])
        if t in ("lexical_declaration", "variable_declaration"):
            if t == "variable_declaration":
                kind = "var"
            else:
                kind = "const" if self.has_token(ts, "const") else "let"
            return self.node("VariableDeclaration", ts, kind=kind,
                             declarations=[self.statement(child) for child in self.named(ts)
                                           if child.type == "variable_declarator"])
        if t == "variable_declarator":
            return self.node("VariableDeclarator", ts,
                             id=self.expr(self.field(ts, "name")),
                             init=self.expr(self.field(ts, "value")))
        if t in ("function_declaration", "generator_function_declaration"):
            return self.function(ts, "FunctionDeclaration")
        if t == "class_declaration":
            return self.class_node(ts, "ClassDeclaration")
        if t == "import_statement":
            return self.import_statement(ts)
        if t == "export_statement":
            return self.export_statement(ts)
        if t == "if_statement":
            alternate_ts = self.field(ts, "alternative")
            return self.node("IfStatement", ts,
                             test=self.expr(self.strip_parens(self.field(ts, "condition"))),
                             consequent=self.statement(self.field(ts, "consequence")),
                             alternate=self.else_clause(alternate_ts))
        if t == "else_clause":
            inner = self.named(ts)
            return self.statement(inner[0]) if inner else self.node("EmptyStatement", ts)
        if t in ("interface_declaration", "type_alias_declaration", "enum_declaration",
                 "function_signature", "abstract_class_declaration", "module_declaration",
                 "ambient_declaration", "import_alias"):
            # Round 3：TS 类型层与声明-only 语法，无运行时逻辑，跳过不产出符号
            # （enum 有编译产物，属后续单独处理项，见 docs/MODERN_JS.md）
            return self.node("EmptyStatement", ts)
        if t == "for_statement":
            return self.node("ForStatement", ts,
                             init=self.any(self.field(ts, "initializer")),
                             test=self.maybe_expr(self.field(ts, "condition")),
                             update=self.expr(self.field(ts, "increment")),
                             body=self.statement(self.field(ts, "body")))
        if t == "for_in_statement":
            is_of = self.has_token(ts, "of")
            left_ts = self.field(ts, "left")
            if (left_ts is not None
                    and left_ts.type not in ("lexical_declaration", "variable_declaration")
                    and self.has_token(ts, "const", "let", "var")):
                # tree-sitter 把 `for (const x of xs)` 的左值直接降成 pattern/identifier，
                # 丢失声明种类；补一个 VariableDeclaration，让适配层按块级作用域绑定。
                kind = "const" if self.has_token(ts, "const") else (
                    "var" if self.has_token(ts, "var") else "let")
                left = self.node("VariableDeclaration", left_ts, kind=kind,
                                 declarations=[self.node(
                                     "VariableDeclarator", left_ts,
                                     id=self.expr(left_ts), init=None)])
            else:
                left = self.any(left_ts)
            node = self.node("ForOfStatement" if is_of else "ForInStatement", ts,
                             left=left,
                             right=self.expr(self.field(ts, "right")),
                             body=self.statement(self.field(ts, "body")))
            setattr(node, "await", self.has_token(ts, "await"))
            return node
        if t == "while_statement":
            return self.node("WhileStatement", ts,
                             test=self.expr(self.strip_parens(self.field(ts, "condition"))),
                             body=self.statement(self.field(ts, "body")))
        if t == "do_statement":
            return self.node("DoWhileStatement", ts,
                             body=self.statement(self.field(ts, "body")),
                             test=self.expr(self.strip_parens(self.field(ts, "condition"))))
        if t == "return_statement":
            return self.node("ReturnStatement", ts,
                             argument=self.expr(self.field(ts, "argument") or self.first_named(ts)))
        if t == "throw_statement":
            return self.node("ThrowStatement", ts,
                             argument=self.expr(self.field(ts, "argument") or self.first_named(ts)))
        if t in ("break_statement", "continue_statement"):
            type_name = "BreakStatement" if t == "break_statement" else "ContinueStatement"
            return self.node(type_name, ts, label=self.expr(self.field(ts, "label")))
        if t == "try_statement":
            return self.node("TryStatement", ts,
                             block=self.statement(self.field(ts, "body")),
                             handler=self.catch_clause(self.field(ts, "handler")),
                             finalizer=self.finally_clause(self.field(ts, "finalizer")))
        if t == "catch_clause":
            return self.catch_clause(ts)
        if t == "switch_statement":
            return self.node("SwitchStatement", ts,
                             discriminant=self.expr(self.strip_parens(self.field(ts, "value"))),
                             cases=self.switch_body(self.field(ts, "body")))
        if t == "switch_body":
            return self.node("SwitchBody", ts,
                             cases=[self.statement(child) for child in self.named(ts)])
        if t in ("switch_case", "switch_default"):
            return self.node("SwitchCase", ts,
                             test=self.expr(self.field(ts, "value")),
                             consequent=[self.statement(child) for child in self.named(ts)
                                         if child.type in _STATEMENT_TYPES])
        if t == "labeled_statement":
            return self.node("LabeledStatement", ts,
                             label=self.expr(self.field(ts, "label")),
                             body=self.statement(self.field(ts, "body")))
        if t == "with_statement":
            return self.node("WithStatement", ts,
                             object=self.expr(self.field(ts, "object")),
                             body=self.statement(self.field(ts, "body")))
        if t == "debugger_statement":
            return self.node("DebuggerStatement", ts)
        return self.unknown(ts)

    def catch_clause(self, ts: Optional[Any]) -> Optional[JSNode]:
        if ts is None:
            return None
        return self.node("CatchClause", ts,
                         param=self.expr(self.field(ts, "parameter")),
                         body=self.statement(self.field(ts, "body")))

    def finally_clause(self, ts: Optional[Any]) -> Optional[JSNode]:
        if ts is None:
            return None
        return self.statement(self.field(ts, "body"))

    def else_clause(self, ts: Optional[Any]) -> Optional[JSNode]:
        if ts is None:
            return None
        if ts.type == "else_clause":
            inner = self.named(ts)
            return self.statement(inner[0]) if inner else None
        return self.statement(ts)

    def switch_body(self, ts: Optional[Any]) -> List[JSNode]:
        if ts is None:
            return []
        return [self.statement(child) for child in self.named(ts)]

    # -- 函数 / 类 -----------------------------------------------------

    def params(self, ts: Any) -> List[JSNode]:
        container = self.field(ts, "parameters")
        if container is not None:
            out = []
            for child in self.named(container):
                if child.type in ("required_parameter", "optional_parameter"):
                    # TS 包装节点：真正的作用模式在 pattern 字段，类型注解忽略
                    child = self.field(child, "pattern")
                    if child is None:
                        continue
                out.append(self.expr(child))
            return out
        single = self.field(ts, "parameter")     # 单参数箭头函数
        if single is not None and single.type in ("required_parameter", "optional_parameter"):
            single = self.field(single, "pattern")
        return [self.expr(single)] if single is not None else []

    def function(self, ts: Any, type_name: str) -> JSNode:
        name_ts = self.field(ts, "name")
        node = self.node(type_name, ts,
                         id=self.expr(name_ts) if name_ts is not None else None,
                         params=self.params(ts),
                         body=self.any(self.field(ts, "body")),
                         generator=self.has_token(ts, "*"),
                         expression=False)
        setattr(node, "async", self.has_token(ts, "async"))
        return node

    def method_value(self, ts: Any) -> JSNode:
        node = self.node("FunctionExpression", ts,
                         id=None,
                         params=self.params(ts),
                         body=self.any(self.field(ts, "body")),
                         generator=self.has_token(ts, "*"),
                         expression=False)
        setattr(node, "async", self.has_token(ts, "async"))
        return node

    def method_definition(self, ts: Any, in_class: bool) -> JSNode:
        key_ts = self.field(ts, "name")
        computed = key_ts is not None and key_ts.type == "computed_property_name"
        key = self.expr(self.named(key_ts)[0]) if computed else self.expr(key_ts)
        key_text = self.text(key_ts) if key_ts is not None else ""
        if self.has_token(ts, "get"):
            kind = "get"
        elif self.has_token(ts, "set"):
            kind = "set"
        elif in_class and key_text == "constructor":
            kind = "constructor"
        else:
            kind = "method" if in_class else "init"
        value = self.method_value(ts)
        if in_class:
            return self.node("MethodDefinition", ts, key=key, value=value,
                             kind=kind, computed=computed,
                             static=self.has_token(ts, "static"))
        return self.node("Property", ts, key=key, value=value, kind=kind,
                         computed=computed, shorthand=False)

    def class_node(self, ts: Any, type_name: str) -> JSNode:
        name_ts = self.field(ts, "name")
        heritage = next((child for child in self.named(ts)
                         if child.type == "class_heritage"), None)
        super_class = None
        if heritage is not None:
            inner = self.named(heritage)
            super_class = self.expr(inner[0]) if inner else None
        body_ts = self.field(ts, "body")
        members: List[JSNode] = []
        if body_ts is not None:
            for member in self.named(body_ts):
                if member.type == "method_definition":
                    members.append(self.method_definition(member, True))
                elif member.type in ("field_definition", "public_field_definition"):
                    # TS 类字段统一叫 public_field_definition（无论有无修饰符）
                    members.append(self.field_definition(member))
                elif member.type == "class_static_block":
                    block_ts = self.field(member, "body")
                    members.append(self.node(
                        "StaticBlock", member,
                        body=[self.statement(child) for child in self.named(block_ts)]
                        if block_ts is not None else []))
                elif member.type != "comment":
                    members.append(self.unknown(member))
        return self.node(type_name, ts,
                         id=self.expr(name_ts) if name_ts is not None else None,
                         superClass=super_class,
                         body=self.node("ClassBody", body_ts, body=members) if body_ts else None)

    def field_definition(self, ts: Any) -> JSNode:
        key_ts = self.field(ts, "property")
        computed = key_ts is not None and key_ts.type == "computed_property_name"
        key = self.expr(self.named(key_ts)[0]) if computed else self.expr(key_ts)
        return self.node("PropertyDefinition", ts, key=key,
                         value=self.expr(self.field(ts, "value")),
                         computed=computed, static=self.has_token(ts, "static"))

    # -- 导入导出 ------------------------------------------------------

    def import_statement(self, ts: Any) -> JSNode:
        source_ts = self.field(ts, "source")
        specifiers: List[JSNode] = []
        clause = next((child for child in self.named(ts)
                       if child.type == "import_clause"), None)
        if clause is not None:
            for child in self.named(clause):
                if child.type == "identifier":
                    specifiers.append(self.node("ImportDefaultSpecifier", child,
                                                local=self.expr(child)))
                elif child.type == "namespace_import":
                    local = self.named(child)
                    if local:
                        specifiers.append(self.node("ImportNamespaceSpecifier", child,
                                                    local=self.expr(local[0])))
                elif child.type == "named_imports":
                    for spec in self.named(child):
                        if spec.type != "import_specifier":
                            continue
                        imported_ts = self.field(spec, "name")
                        alias_ts = self.field(spec, "alias")
                        imported = self.expr(imported_ts)
                        specifiers.append(self.node("ImportSpecifier", spec,
                                                    imported=imported,
                                                    local=self.expr(alias_ts) if alias_ts is not None else imported))
        return self.node("ImportDeclaration", ts, specifiers=specifiers,
                         source=self.expr(source_ts))

    def export_statement(self, ts: Any) -> JSNode:
        source_ts = self.field(ts, "source")
        declaration_ts = self.field(ts, "declaration")
        value_ts = self.field(ts, "value")
        clause = next((child for child in self.named(ts)
                       if child.type == "export_clause"), None)
        namespace = next((child for child in self.named(ts)
                          if child.type == "namespace_export"), None)

        if self.has_token(ts, "default"):
            inner_ts = declaration_ts if declaration_ts is not None else value_ts
            return self.node("ExportDefaultDeclaration", ts,
                             declaration=self.any(inner_ts))
        if declaration_ts is not None:
            return self.node("ExportNamedDeclaration", ts,
                             declaration=self.statement(declaration_ts),
                             specifiers=[], source=None)
        if clause is not None:
            specifiers = []
            for spec in self.named(clause):
                if spec.type != "export_specifier":
                    continue
                local_ts = self.field(spec, "name")
                alias_ts = self.field(spec, "alias")
                local = self.expr(local_ts)
                specifiers.append(self.node(
                    "ExportSpecifier", spec, local=local,
                    exported=self.expr(alias_ts) if alias_ts is not None else local))
            return self.node("ExportNamedDeclaration", ts,
                             declaration=None, specifiers=specifiers,
                             source=self.expr(source_ts) if source_ts is not None else None)
        if namespace is not None:
            inner = self.named(namespace)
            return self.node("ExportAllDeclaration", ts,
                             source=self.expr(source_ts),
                             exported=self.expr(inner[0]) if inner else None)
        return self.node("ExportAllDeclaration", ts,
                         source=self.expr(source_ts), exported=None)

    # -- 表达式 -------------------------------------------------------

    def expr(self, ts: Optional[Any], chain_wrap: bool = True) -> Optional[JSNode]:
        if ts is None:
            return None
        t = ts.type
        if t in _CHAIN_TYPES:
            return self.chain_node(ts, chain_wrap)
        if t == "parenthesized_expression":
            # 括号是可选链的语义边界：括号内始终是独立表达式，需自己包 ChainExpression
            inner = self.named(ts)
            return self.expr(inner[0], True) if inner else None
        if t in ("as_expression", "satisfies_expression", "type_assertion",
                 "non_null_expression"):
            # TS 语法糖：这些节点没有命名字段，表达式是首个非类型子节点
            # （type_assertion 的 type_arguments 也是命名子节点，需跳过）
            for child in self.named(ts):
                if child.type not in ("type_arguments", "type_annotation"):
                    return self.expr(child)
            return None
        if t == "type_identifier":
            return self.node("Identifier", ts, name=self.text(ts))
        if t in ("identifier", "property_identifier", "private_property_identifier",
                 "shorthand_property_identifier", "statement_identifier"):
            return self.node("Identifier", ts, name=self.text(ts))
        if t == "number":
            return self.node("Literal", ts, value=self.number_value(ts), raw=self.text(ts))
        if t == "string":
            raw = self.text(ts)
            return self.node("Literal", ts, value=_decode_string(raw), raw=raw)
        if t in ("true", "false"):
            return self.node("Literal", ts, value=(t == "true"), raw=t)
        if t == "null":
            return self.node("Literal", ts, value=None, raw="null")
        if t == "regex":
            pattern_ts = self.field(ts, "pattern")
            flags_ts = self.field(ts, "flags")
            raw = self.text(ts)
            return self.node("Literal", ts, value=self.text(pattern_ts) if pattern_ts else raw,
                             raw=raw,
                             regex={"pattern": self.text(pattern_ts) if pattern_ts else "",
                                    "flags": self.text(flags_ts) if flags_ts else ""})
        if t == "template_string":
            return self.template_literal(ts)
        if t == "this":
            return self.node("ThisExpression", ts)
        if t == "super":
            return self.node("Super", ts)
        if t == "array":
            return self.node("ArrayExpression", ts, elements=self.sequence_elements(ts))
        if t == "object":
            return self.object_expression(ts)
        if t == "pair":
            key_ts = self.field(ts, "key")
            computed = key_ts is not None and key_ts.type == "computed_property_name"
            key = self.expr(self.named(key_ts)[0]) if computed else self.expr(key_ts)
            return self.node("Property", ts, key=key,
                             value=self.expr(self.field(ts, "value")),
                             kind="init", computed=computed, shorthand=False)
        if t == "shorthand_property_identifier":
            ident = self.node("Identifier", ts, name=self.text(ts))
            return self.node("Property", ts, key=ident, value=ident,
                             kind="init", computed=False, shorthand=True)
        if t == "method_definition":
            return self.method_definition(ts, False)
        if t == "spread_element":
            return self.node("SpreadElement", ts,
                             argument=self.expr(self.named(ts)[0] if self.named(ts) else None))
        if t == "new_expression":
            return self.node("NewExpression", ts,
                             callee=self.expr(self.field(ts, "constructor")),
                             arguments=self.arguments(self.field(ts, "arguments")))
        if t == "binary_expression":
            op = self.operator(ts)
            type_name = "LogicalExpression" if op in _LOGICAL_OPERATORS else "BinaryExpression"
            return self.node(type_name, ts, operator=op,
                             left=self.expr(self.field(ts, "left")),
                             right=self.expr(self.field(ts, "right")))
        if t == "unary_expression":
            return self.node("UnaryExpression", ts, operator=self.operator(ts),
                             argument=self.expr(self.field(ts, "argument") or self.first_named(ts)),
                             prefix=True)
        if t == "update_expression":
            argument_ts = self.field(ts, "argument")
            prefix = bool(ts.children) and ts.children[0].type in ("++", "--")
            return self.node("UpdateExpression", ts, operator=self.operator(ts),
                             argument=self.expr(argument_ts), prefix=prefix)
        if t == "assignment_expression":
            return self.node("AssignmentExpression", ts, operator="=",
                             left=self.expr(self.field(ts, "left")),
                             right=self.expr(self.field(ts, "right")))
        if t == "augmented_assignment_expression":
            return self.node("AssignmentExpression", ts, operator=self.operator(ts),
                             left=self.expr(self.field(ts, "left")),
                             right=self.expr(self.field(ts, "right")))
        if t == "ternary_expression":
            return self.node("ConditionalExpression", ts,
                             test=self.expr(self.field(ts, "condition")),
                             consequent=self.expr(self.field(ts, "consequence")),
                             alternate=self.expr(self.field(ts, "alternative")))
        if t == "sequence_expression":
            return self.node("SequenceExpression", ts,
                             expressions=[self.expr(child) for child in self.named(ts)])
        if t == "await_expression":
            inner = self.named(ts)
            return self.node("AwaitExpression", ts,
                             argument=self.expr(inner[0]) if inner else None)
        if t == "yield_expression":
            inner = self.named(ts)
            return self.node("YieldExpression", ts,
                             argument=self.expr(inner[0]) if inner else None,
                             delegate=self.has_token(ts, "*"))
        if t in ("arrow_function", "function_expression", "generator_function"):
            type_name = "ArrowFunctionExpression" if t == "arrow_function" else "FunctionExpression"
            node = self.function(ts, type_name)
            if t == "arrow_function":
                node.expression = getattr(node, "body", None) is not None \
                    and node.body.type != "BlockStatement"
            return node
        if t in ("class", "class_declaration"):
            return self.class_node(ts, "ClassExpression" if t == "class" else "ClassDeclaration")
        if t == "assignment_pattern":
            return self.node("AssignmentPattern", ts,
                             left=self.expr(self.field(ts, "left")),
                             right=self.expr(self.field(ts, "right")))
        if t == "rest_pattern":
            inner = self.named(ts)
            return self.node("RestElement", ts,
                             argument=self.expr(inner[0]) if inner else None)
        if t == "object_pattern":
            return self.node("ObjectPattern", ts,
                             properties=[self.pattern_property(child) for child in self.named(ts)])
        if t == "array_pattern":
            return self.node("ArrayPattern", ts, elements=self.sequence_elements(ts))
        if t == "pair_pattern":
            return self.pattern_property(ts)
        if t == "shorthand_property_identifier_pattern":
            ident = self.node("Identifier", ts, name=self.text(ts))
            return self.node("Property", ts, key=ident, value=ident,
                             kind="init", computed=False, shorthand=True)
        if t == "computed_property_name":
            inner = self.named(ts)
            return self.expr(inner[0]) if inner else None
        if t == "optional_chain":
            return None
        return self.unknown(ts)

    def pattern_property(self, ts: Any) -> JSNode:
        if ts.type == "rest_pattern":
            return self.expr(ts)
        key_ts = self.field(ts, "key")
        computed = key_ts is not None and key_ts.type == "computed_property_name"
        key = self.expr(self.named(key_ts)[0]) if computed else self.expr(key_ts)
        return self.node("Property", ts, key=key,
                         value=self.expr(self.field(ts, "value")),
                         kind="init", computed=computed, shorthand=False)

    def object_expression(self, ts: Any) -> JSNode:
        properties: List[JSNode] = []
        for child in self.named(ts):
            if child.type == "comment":
                continue
            properties.append(self.expr(child))
        return self.node("ObjectExpression", ts, properties=properties)

    def sequence_elements(self, ts: Any) -> List[Optional[JSNode]]:
        """数组/数组解构：按逗号位置保留空位（ESTree 的 null 元素）。

        不能只看 named children：`[,1]` 与 `[1]` 的命名子节点相同。这里按 CST 的
        逗号切槽；末尾逗号（`[1,]`）不产生空位，中间连续逗号（`[1,,]`）产生空位。
        """
        elements: List[Optional[JSNode]] = []
        current: List[Any] = []

        def flush() -> None:
            if current:
                elements.append(self.expr(current[0]))
                current.clear()
            else:
                elements.append(None)

        for child in ts.children:
            if child.type == "comment":
                continue
            if child.type == ",":
                flush()
            elif child.type in ("[", "]"):
                continue
            else:
                current.append(child)
        if current:
            elements.append(self.expr(current[0]))
        return elements

    def template_literal(self, ts: Any) -> JSNode:
        quasis: List[str] = []
        expressions: List[JSNode] = []
        for child in self.named(ts):
            if child.type == "template_substitution":
                inner = self.named(child)
                if inner:
                    expressions.append(self.expr(inner[0]))
            else:
                quasis.append(self.text(child))
        return self.node("TemplateLiteral", ts, quasis=quasis, expressions=expressions)

    def arguments(self, ts: Optional[Any]) -> List[JSNode]:
        if ts is None:
            return []
        if ts.type == "arguments":
            return [self.expr(child) for child in self.named(ts)]
        return [self.expr(ts)]          # 标签模板等

    def chain_node(self, ts: Any, chain_wrap: bool) -> JSNode:
        t = ts.type
        optional = self.has_token(ts, "optional_chain")
        if t == "member_expression":
            built = self.node("MemberExpression", ts,
                              object=self.expr(self.field(ts, "object"), False),
                              property=self.expr(self.field(ts, "property")),
                              computed=False, optional=optional)
        elif t == "subscript_expression":
            built = self.node("MemberExpression", ts,
                              object=self.expr(self.field(ts, "object"), False),
                              property=self.expr(self.field(ts, "index")),
                              computed=True, optional=optional)
        else:  # call_expression
            args_ts = self.field(ts, "arguments")
            if args_ts is not None and args_ts.type == "template_string":
                return self.node("TaggedTemplateExpression", ts,
                                 tag=self.expr(self.field(ts, "function")),
                                 quasi=self.expr(args_ts))
            built = self.node("CallExpression", ts,
                              callee=self.expr(self.field(ts, "function"), False),
                              arguments=self.arguments(args_ts),
                              optional=optional)
        if chain_wrap and self.spine_has_optional(ts):
            return self.node("ChainExpression", ts, expression=built)
        return built

    def spine_has_optional(self, ts: Any) -> bool:
        current = ts
        while current is not None and current.type in _CHAIN_TYPES:
            if self.has_token(current, "optional_chain"):
                return True
            field_name = "function" if current.type == "call_expression" else "object"
            current = self.field(current, field_name)
        return False

    def number_value(self, ts: Any) -> Any:
        raw = self.text(ts).replace("_", "")
        try:
            return int(raw, 0)
        except ValueError:
            pass
        try:
            return float(raw)
        except ValueError:
            return raw


_STATEMENT_TYPES = {
    "expression_statement", "empty_statement", "statement_block",
    "lexical_declaration", "variable_declaration", "variable_declarator",
    "function_declaration", "generator_function_declaration", "class_declaration",
    "import_statement", "export_statement", "if_statement", "else_clause",
    "for_statement", "for_in_statement", "while_statement", "do_statement",
    "return_statement", "throw_statement", "break_statement", "continue_statement",
    "try_statement", "catch_clause", "switch_statement", "switch_body",
    "switch_case", "switch_default", "labeled_statement", "with_statement",
    "debugger_statement",
    # TypeScript（Round 3）：类型/声明-only 语句由 statement() 跳过
    "interface_declaration", "type_alias_declaration", "enum_declaration",
    "function_signature", "abstract_class_declaration", "module_declaration",
    "ambient_declaration", "import_alias",
}


# ---------------------------------------------------------------- 公共入口

def parse_js(source: str, lang: str = "js") -> JSNode:
    """解析一段 JavaScript / TypeScript，返回 Program 节点；语法错误抛 JSParseError。

    lang: "js"（默认）| "ts" | "tsx"
    """
    parser = _PARSER
    if lang in ("ts", "tsx"):
        if not HAS_TS_PARSER:
            detail = f"（{_TS_LOAD_ERROR}）" if _TS_LOAD_ERROR else ""
            raise JSParseError(
                f"未安装 TypeScript 解析后端 tree-sitter-typescript{detail}"
                f"；pip install 'makotrace[js]'", 1)
        parser = _TS_PARSER if lang == "ts" else _TSX_PARSER
    elif not HAS_JS_PARSER:  # pragma: no cover - 调用方通常先检查
        detail = f"（{_LOAD_ERROR}）" if _LOAD_ERROR else ""
        raise JSParseError(f"未安装 JS 解析后端 {PARSER_NAME}{detail}", 1)

    data = source.encode("utf-8")
    tree = parser.parse(data)
    root = tree.root_node
    if root.has_error:
        error_node = _first_error(root)
        if error_node is not None:
            line = error_node.start_point[0] + 1
            column = error_node.start_point[1] + 1
            snippet = _snippet(source, line)
            raise JSParseError(f"语法错误（{error_node.type}）：{snippet}", line, column)
        raise JSParseError("语法错误（解析器标记 has_error，但未定位到错误节点）", 1)
    return _Converter(data).program(root)


def comment_spans(source: str, lang: str = "js"):
    """Yield real comment tokens; strings, regexes and template text stay excluded."""
    parser = _TS_PARSER if lang == "ts" else _TSX_PARSER if lang == "tsx" else _PARSER
    if parser is None:
        return
    data = source.encode("utf-8")
    stack = [parser.parse(data).root_node]
    while stack:
        node = stack.pop()
        if node.type == "comment":
            raw = data[node.start_byte:node.end_byte].decode("utf-8")
            body = raw[2:-2] if raw.startswith("/*") else raw[2:]
            yield node.start_point[0] + 1, node.end_point[0] + 1, node.start_point[1], body
        else:
            stack.extend(reversed(node.named_children))


def _first_error(root: Any) -> Optional[Any]:
    """按源码顺序找第一个 ERROR / missing 节点。"""
    best = None
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            if best is None or (node.start_byte, node.end_byte) < (best.start_byte, best.end_byte):
                best = node
        stack.extend(node.children)
    return best


def _snippet(source: str, line: int) -> str:
    lines = source.splitlines()
    if 1 <= line <= len(lines):
        text = lines[line - 1].strip()
        return text[:120] + ("…" if len(text) > 120 else "")
    return ""
