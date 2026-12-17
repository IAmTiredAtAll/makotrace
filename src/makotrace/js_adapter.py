"""JS / Vue / HTML-script 适配器（P2 多语言第一刀）。

目标：不转换代码，直接读 JS 语法树，映射到 makoTrace 现有模型
（FunctionInfo / CallEdge），与 Python 结果合并为同一张图。

解析后端：tree-sitter-javascript（由 `js_parser.py` 转成 ESTree 兼容 AST）。
可选安装：`pip install -e ".[js]"`；未安装时 Python 功能照常，JS 单元计入 errors。

解析范围（诚实边界）：
- .js / .mjs：整文件按 ES Module 解析；支持可选链 `?.`、空值合并 `??`、
  逻辑赋值、类字段等现代语法。**不支持 TypeScript**（语法错误如实报告）。
- .vue：切出 <script> 块解析（模板与样式不参与逻辑追踪）；支持 options API
  （data/生命周期/methods/computed/watch）与顶层函数、const 箭头函数、class
- .html：提取无 src 属性的 <script> 块（跳过 text/template 类块）
- this.method() 在同文件方法表内解析（Vue 组件/类）；命名导入跨文件解析（相对路径）；
  命名空间导入（import * as m）解析成员；外部模块与别名导入（@/...）标注 unresolved
- 可选链 / 空值合并：边的 confidence 只表示「目标是否确定」；conditional/condition 只表示
  「是否识别到受支持的短路守卫」。**conditional=False 不代表必定执行**（if/return/异常未建模）
- 类表达式按变量名登记；私有方法只在所属类内解析；类字段/静态块分别归
  `C.<instance_init>` / `C.<static_init>` 执行节点
- const x = factory(fn) 的直接回调记为 x.callback_1；其他匿名回调内的调用归属最近具名函数
- 可选收集器产出基础函数内数据流；不追踪通用对象类型/别名和完整响应式依赖
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .model import RESOLVED, UNRESOLVED, CallEdge, DataEdge, DataNode, FunctionInfo
from .js_parser import HAS_JS_PARSER, HAS_TS_PARSER, JSNode, JSParseError, SourceLocation, parse_js

# 语言判定由 scanner.source_lang 完成；这里只处理非 Python 单元
FUNC_TYPES = {"FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"}
VUE_SECTIONS = {"methods", "computed", "watch"}

_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.S | re.I)
_JS_MIME_TYPES = {"module", "text/javascript", "application/javascript",
                  "text/ecmascript", "application/ecmascript"}

# 标准全局：与 Python 适配器的 builtins 跳过策略一致，不产生边
_JS_GLOBALS: Set[str] = {
    "console", "window", "document", "location", "history", "navigator",
    "setTimeout", "setInterval", "clearTimeout", "clearInterval",
    "requestAnimationFrame", "cancelAnimationFrame", "fetch", "alert",
    "confirm", "prompt", "localStorage", "sessionStorage",
    "Math", "JSON", "Object", "Array", "String", "Number", "Boolean",
    "Date", "RegExp", "Promise", "Map", "Set", "Symbol", "Proxy", "Reflect",
    "isNaN", "isFinite", "parseInt", "parseFloat", "encodeURIComponent",
    "decodeURIComponent", "getApp", "getCurrentPages", "require", "module",
}
_PLATFORM_API = {"uni", "wx", "plus"}  # uni-app / 小程序平台 API

# V-1：常见 JS 内建/宿主方法名清单。对象来源未知时方法名命中本清单 → external=True
# （启发式识别，confidence 仍为 unresolved；自定义同名方法可能被误标，见 docs/validation.md）
_JS_BUILTIN_METHODS = {
    # Array
    "push", "pop", "shift", "unshift", "slice", "splice", "concat", "join",
    "indexOf", "lastIndexOf", "includes", "forEach", "map", "filter",
    "reduce", "reduceRight", "find", "findIndex", "findLast", "some", "every",
    "sort", "reverse", "flat", "flatMap", "at", "entries", "keys", "values",
    # String / Number
    "trim", "trimStart", "trimEnd", "split", "replace", "replaceAll", "repeat",
    "padStart", "padEnd", "startsWith", "endsWith", "toLowerCase", "toUpperCase",
    "charAt", "charCodeAt", "codePointAt", "match", "matchAll", "normalize",
    "toString", "toFixed", "toPrecision", "toLocaleString",
    # Object / Promise / DOM 常用
    "hasOwnProperty", "then", "catch", "finally",
    "addEventListener", "removeEventListener", "getAttribute", "setAttribute",
    "querySelector", "querySelectorAll", "createElement", "appendChild",
    "removeChild", "getContext",
}


# ---------------------------------------------------------------- 文本切块

class _ScriptAttributes(HTMLParser):
    def __init__(self):
        super().__init__()
        self.attrs: Dict[str, Optional[str]] = {}

    def handle_starttag(self, tag, attrs):
        self.attrs = dict(attrs)


def _script_blocks_full(text: str, lang: str,
                        errors: Optional[List[str]] = None) -> List[Tuple[str, int, str, int]]:
    """内部版脚本切块：额外返回脚本首行的零基起始列。"""
    if lang in ("js", "ts", "tsx"):
        return [(text, 1, lang, 0)]
    blocks: List[Tuple[str, int, str, int]] = []
    for m in _SCRIPT_RE.finditer(text):
        parser = _ScriptAttributes()
        parser.feed("<script" + m.group(1) + ">")
        attrs, body = parser.attrs, m.group(2)
        if "src" in attrs:
            continue                     # 外链脚本，无内联逻辑
        start = m.start(2)
        base_line = text[:start].count(chr(10)) + 1
        line_start = text.rfind(chr(10), 0, start) + 1
        # Tree-sitter 的列号是零基 UTF-8 字节列，不能用 Python 字符数。
        base_column = len(text[line_start:start].encode("utf-8"))
        script_lang = (attrs.get("lang") or "js").lower()
        if script_lang in {"js", "javascript"}:
            script_lang = "js"
        elif script_lang in {"ts", "typescript"}:
            script_lang = "ts"
        elif script_lang == "tsx":
            script_lang = "tsx"
        else:
            if errors is not None:
                errors.append(f"L{base_line}: 不支持 script lang={script_lang}（支持 js/ts/tsx）")
            continue
        if script_lang in ("ts", "tsx") and not HAS_TS_PARSER:
            if errors is not None:
                errors.append(f"L{base_line}: script lang={script_lang} 需要"
                              f" tree-sitter-typescript（pip install 'makotrace[js]'）")
            continue
        mime_type = (attrs.get("type") or "").split(";", 1)[0].strip().lower()
        if mime_type and mime_type not in _JS_MIME_TYPES:
            continue                     # JSON、模板、importmap 等数据块
        blocks.append((body, base_line, script_lang, base_column))
    return blocks


def extract_script_blocks(text: str, lang: str,
                          errors: Optional[List[str]] = None) -> List[Tuple[str, int, str]]:
    """返回 [(JS/TS 源码, 起始行号, 块级语言)]。

    vue/html 提取 script 块（块级语言取 lang 属性，js/ts/tsx）；js/ts/tsx 文件原样返回。
    首行内联块的行列偏移由内部分析路径自行保留，公开三元组形状保持不变。
    """
    return [(body, base_line, script_lang)
            for body, base_line, script_lang, _ in _script_blocks_full(text, lang, errors)]


# ---------------------------------------------------------------- AST 工具

def _children(node: Any) -> List[Any]:
    out = []
    for name, value in vars(node).items():
        if name in ("loc", "range", "tokens", "comments"):
            continue
        if isinstance(getattr(value, "type", None), str):
            out.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(getattr(item, "type", None), str):
                    out.append(item)
    return out


def _shift_first_line_columns(node: Any, offset: int, seen: Optional[Set[int]] = None) -> None:
    """把脚本首行内联起始列的偏移加到所有位于相对第 1 行的 AST 位置。"""
    if node is None or offset <= 0:
        return
    if seen is None:
        seen = set()
    if id(node) in seen:
        return
    seen.add(id(node))
    loc = getattr(node, "loc", None)
    if loc is not None:
        if loc.start.line == 1:
            loc.start.column += offset
        if loc.end.line == 1:
            loc.end.column += offset
    for child in _children(node):
        _shift_first_line_columns(child, offset, seen)


def _type(node: Any) -> str:
    return getattr(node, "type", "")


def _prop_key(prop: Any) -> Optional[str]:
    if getattr(prop, "computed", False):
        return None
    key = getattr(prop, "key", None)
    if key is None:
        return None
    if _type(key) == "Identifier":
        return key.name
    if _type(key) == "Literal":
        return str(key.value)
    return None


def _binary_prec(op: str) -> int:
    """JS 运算符优先级（MDN 表，二元/逻辑/三元）。数值越大结合越紧。"""
    table = {"??": 4, "||": 4, "&&": 5, "|": 6, "^": 7, "&": 8,
             "==": 9, "!=": 9, "===": 9, "!==": 9, "<": 10, ">": 10,
             "<=": 10, ">=": 10, "instanceof": 10, "in": 10,
             "<<": 11, ">>": 11, ">>>": 11, "+": 12, "-": 12,
             "*": 13, "/": 13, "%": 13, "**": 14}
    return table.get(op, 9)


def _expr_repr(node: Any, prec: int = 0) -> str:
    """常见表达式的简化表示（够悬停看懂即可，不求完整 unparse）。

    prec 为父上下文的运算符优先级：子表达式优先级更低时加括号，
    保证摘要不改变原语义（如 (a ?? 0) + 1 不得折叠成 a ?? 0 + 1）。
    简化占位（{...} / [...] / `...`）视为原子，不参与括号。
    """
    if node is None:
        return ""
    # 源码括号不进 AST，无法区分 (a+b)*2 与 a+(b*2) 的原文形式；宁可多括号
    # 不可少括号（少括号会改变语义），低优先级子表达式一律显式加括号。
    text = _expr_repr_raw(node, prec)
    if _type(node) in ("BinaryExpression", "LogicalExpression") and prec > 0:
        return f"({text})"
    return text


def _expr_repr_raw(node: Any, prec: int = 0) -> str:
    t = _type(node)
    if t == "Identifier":
        return node.name
    if t == "Literal":
        if getattr(node, "regex", None):
            return "/.../"
        value = node.value
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "true" if value else "false"
        return repr(value) if isinstance(value, str) else str(value)
    if t == "ThisExpression":
        return "this"
    if t == "ChainExpression":
        return _expr_repr(node.expression)
    if t == "MemberExpression":
        obj = _expr_repr(node.object)
        optional = bool(getattr(node, "optional", False))
        if node.computed:
            sep = "?." if optional else ""
            return f"{obj}{sep}[{_expr_repr(node.property)}]"
        sep = "?." if optional else "."
        prop = node.property.name if _type(node.property) == "Identifier" else "?"
        return f"{obj}{sep}{prop}"
    if t in ("CallExpression", "NewExpression"):
        prefix = "new " if t == "NewExpression" else ""
        optional = "?." if t == "CallExpression" and getattr(node, "optional", False) else ""
        return f"{prefix}{_expr_repr(node.callee)}{optional}(...)"
    if t == "TemplateLiteral":
        return "`...`"
    if t == "ObjectExpression":
        return "{...}"
    if t == "ArrayExpression":
        return "[...]"
    if t in ("BinaryExpression", "LogicalExpression"):
        left = _expr_repr(node.left, _binary_prec(node.operator))
        right = _expr_repr(node.right, _binary_prec(node.operator) + 1)  # 左结合
        return f"{left} {node.operator} {right}"
    if t == "UnaryExpression":
        arg = _expr_repr(node.argument, 17)          # 一元运算符优先级高于任何二元
        if _type(node.argument) in ("BinaryExpression", "LogicalExpression"):
            arg = arg[1:-1] if arg.startswith("(") and arg.endswith(")") else arg
        return f"{node.operator}({arg})" if _type(node.argument) in ("BinaryExpression", "LogicalExpression") else f"{node.operator}{arg}"
    if t == "AwaitExpression":
        return f"await {_expr_repr(node.argument)}"
    if t == "UpdateExpression":
        return f"{_expr_repr(node.argument)}{node.operator}"
    if t == "ConditionalExpression":
        # 分支都是简单形式（字面量/标识符）时拼真值——忠实呈现而非编造占位
        # 变量；含复杂子表达式（调用/对象等）时退占位 cond ? a : b（不知取值）
        def _simple(x):
            return _type(x) in ("Identifier", "Literal") or (
                _type(x) == "UnaryExpression" and _type(x.argument) == "Literal")
        if _simple(node.test) and _simple(node.consequent) and _simple(node.alternate):
            return f"{_expr_repr(node.test)} ? {_expr_repr(node.consequent)} : {_expr_repr(node.alternate)}"
        return "cond ? a : b"
    if t == "SequenceExpression":
        return "<expr>"
    if t in FUNC_TYPES:
        return "fn"
    return "<expr>"


def _param_repr(param: Any) -> str:
    t = _type(param)
    if t == "Identifier":
        return param.name
    if t == "AssignmentPattern":
        return f"{_expr_repr(param.left)}={_expr_repr(param.right)}"
    if t == "RestElement":
        return "..." + _expr_repr(param.argument)
    if t in ("ObjectPattern", "ArrayPattern"):
        return "<pattern>"
    return "?"


_CONTROL_MAP = {
    "IfStatement": "if",
    "ForStatement": "for",
    "ForOfStatement": "for",
    "ForInStatement": "for",
    "WhileStatement": "while",
    "DoWhileStatement": "while",
    "ReturnStatement": "return",
    "TryStatement": "try",
    "SwitchStatement": "switch",
}


def _owned_nodes(func_node: Any, function_nodes: Set[int]):
    """调用点和控制结构共用边界，独立函数体只由自己的符号统计。"""
    for child in _children(func_node):
        if id(child) in function_nodes or _type(child) in {"ClassDeclaration", "ClassExpression"}:
            continue
        yield child
        yield from _owned_nodes(child, function_nodes)


def _count_control(func_node: Any, function_nodes: Set[int]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for child in _owned_nodes(func_node, function_nodes):
        kind = _CONTROL_MAP.get(_type(child))
        if kind:
            counts[kind] = counts.get(kind, 0) + 1
    return counts


def _fingerprint(node: Any) -> str:
    """结构指纹：剥离 loc/range 后序列化哈希；注释本就不在 AST 中。"""
    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: strip(v) for k, v in value.items() if k not in ("loc", "range", "tokens")}
        if isinstance(value, list):
            return [strip(x) for x in value]
        return value

    data = strip(node.toDict())
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 单元分析

@dataclass
class _JSSymbol:
    qual: str
    node: Any
    base_line: int
    class_name: Optional[str] = None
    this_context: Optional[str] = None


# None 表示名字已绑定，但其调用目标未知（参数、普通变量、重赋值等）。
Binding = Optional[Tuple[str, str]]   # (symbol_id, function | class)


class _JSUnit:
    def __init__(self, key: str, lang: str):
        self.key = key
        self.lang = lang
        self.symbols: List[_JSSymbol] = []
        self.function_nodes: Set[int] = set()
        self.symbol_names: Set[str] = set()
        self.this_tables: Dict[str, Dict[str, str]] = {}
        self.exports: Dict[str, Tuple[str, str]] = {}
        self.imports: Dict[str, Tuple[str, str]] = {}
        self.scopes: Dict[int, Dict[str, Binding]] = {0: {}}
        self.parents: Dict[int, Optional[int]] = {0: None}
        self.function_scopes: Set[int] = {0}
        self.call_scopes: Dict[int, int] = {}
        self.call_this: Dict[int, Optional[str]] = {}
        self.node_symbols: Dict[int, str] = {}
        # 每个节点的词法作用域，用于判断 Math 等名字是否被词法绑定遮蔽。
        self.node_scopes: Dict[int, int] = {}
        # 文件里若有人改写 Math 或 Math.*，保守地禁用内置限幅推断。
        self.mutated_math = False

    def new_scope(self, parent: int, function: bool = False) -> int:
        scope = len(self.scopes)
        self.scopes[scope] = {}
        self.parents[scope] = parent
        if function:
            self.function_scopes.add(scope)
        return scope

    def lookup(self, name: str, scope: int) -> Tuple[bool, Binding]:
        while True:
            if name in self.scopes[scope]:
                return True, self.scopes[scope][name]
            parent = self.parents[scope]
            if parent is None:
                return False, None
            scope = parent


def _sid(unit: _JSUnit, qual: str) -> str:
    return f"{unit.key}::{qual}"


def _join(prefix: str, name: str) -> str:
    return f"{prefix}.{name}" if prefix else name


def _pattern_names(node: Any) -> List[str]:
    """只收集绑定位置的名字，不把解构的属性键误认成变量。"""
    t = _type(node)
    if t == "Identifier":
        return [node.name]
    if t == "AssignmentPattern":
        return _pattern_names(node.left)
    if t == "RestElement":
        return _pattern_names(node.argument)
    if t == "Property":
        return _pattern_names(node.value)
    names: List[str] = []
    if t in {"ObjectPattern", "ArrayPattern"}:
        for child in _children(node):
            names.extend(_pattern_names(child))
    return names


def _bind(unit: _JSUnit, scope: int, name: str, target: Binding) -> None:
    bindings = unit.scopes[scope]
    # 多次声明/赋值无法在当前模型里可靠区分，保守地留为未定。
    bindings[name] = None if name in bindings else target


def _callback_base(callee: Any) -> str:
    """匿名回调归属名：用被调表达式做稳定前缀，不依赖函数名语义。"""
    text = _expr_repr(callee)
    text = re.sub(r"[^0-9A-Za-z_$.]", "_", text).strip("._")
    return text[:80] or "callback"


def _module_has_code(root: Any) -> bool:
    """是否有不属于任何函数/类符号的模块顶层可执行语句。

    顶层函数、类、仅以函数/类初始化的 const 声明已由自己的符号覆盖；纯导入与
    纯导出清单没有新的写入，不必再合成模块符号。其余顶层语句（含顶层 watch、
    顶层赋值、变量初始化表达式）归 `<module>`，避免与函数混在一起。
    """
    for statement in getattr(root, "body", []) or []:
        t = _type(statement)
        if t in ("ImportDeclaration", "EmptyStatement"):
            continue
        if t in ("FunctionDeclaration", "ClassDeclaration"):
            continue
        if t in ("ExportNamedDeclaration",):
            decl = getattr(statement, "declaration", None)
            if decl is None:
                continue
            if _type(decl) in ("FunctionDeclaration", "ClassDeclaration"):
                continue
            if _type(decl) == "VariableDeclaration" and all(
                    getattr(d, "init", None) is None
                    or _type(d.init) in FUNC_TYPES or _type(d.init) in ("ClassExpression", "ClassDeclaration")
                    for d in decl.declarations):
                continue
            return True
        if t == "ExportDefaultDeclaration":
            # Vue options API 的 export default { ... } 方法已各自登记；
            # 不在这里合成模块符号，避免把对象方法算作模块顶层写入。
            continue
        if t == "VariableDeclaration" and all(
                getattr(d, "init", None) is None
                or _type(d.init) in FUNC_TYPES or _type(d.init) in ("ClassExpression", "ClassDeclaration")
                for d in statement.declarations):
            continue
        return True
    return False


def _collect_function_symbols(unit: _JSUnit, root: Any, base_line: int) -> None:
    """一次遍历建立符号、词法作用域与调用上下文；注册后只遍历函数的子节点。"""

    def function(node: Any, qual: str, scope: int, this_context: Optional[str],
                 binding_name: Optional[str] = None,
                 class_name: Optional[str] = None) -> str:
        loc = node.loc
        suffix = f"@L{loc.start.line + base_line - 1}C{loc.start.column}"
        while qual in unit.symbol_names:
            qual += suffix
        unit.symbol_names.add(qual)
        unit.function_nodes.add(id(node))
        sid = _sid(unit, qual)
        unit.node_symbols[id(node)] = sid
        unit.symbols.append(_JSSymbol(qual, node, base_line, class_name, this_context))
        if binding_name:
            _bind(unit, scope, binding_name, (sid, "function"))
        inner = unit.new_scope(scope, function=True)
        # 具名函数表达式的内部名字仅在自身作用域可见。
        if _type(node) == "FunctionExpression" and node.id is not None:
            _bind(unit, inner, node.id.name, (sid, "function"))
        for param in node.params:
            for name in _pattern_names(param):
                _bind(unit, inner, name, None)
        for child in _children(node):
            visit(child, qual, inner, this_context)
        return sid

    def initializer(name: str, values: List[Any], context: str, class_qual: str,
                    scope: int) -> None:
        """类字段 / 静态块不是普通方法；用 <instance_init>/<static_init> 执行节点承载调用。"""
        first, last = values[0], values[-1]
        start = getattr(first, "loc", None)
        end = getattr(last, "loc", None)
        if start is not None and end is not None:
            loc = SourceLocation(start.start, end.end)
        else:
            loc = start
        body_node = JSNode("BlockStatement", loc, body=list(values))
        qual = _join(class_qual, name)
        suffix = f"@L{loc.start.line + base_line - 1}C{loc.start.column}" if loc else ""
        while qual in unit.symbol_names:
            qual += suffix
        unit.symbol_names.add(qual)
        unit.function_nodes.add(id(body_node))
        sid = _sid(unit, qual)
        unit.node_symbols[id(body_node)] = sid
        unit.symbols.append(_JSSymbol(qual, body_node, base_line, class_qual, context))
        for value in values:
            if _type(value) == "StaticBlock":
                # static block 有自己的词法作用域和 var 作用域；块内函数也带类上下文限定名。
                var_scope = unit.new_scope(scope, function=True)
                block_scope = unit.new_scope(var_scope)
                for statement in value.body:
                    visit(statement, qual, block_scope, context)
            else:
                visit(value, qual, scope, context)

    def class_symbol(node: Any, name: str, scope: int, this_context: Optional[str],
                     prefix: str = "") -> str:
        """登记类符号、方法与字段执行节点；ClassDeclaration / ClassExpression 共用。"""
        qual = _join(prefix, name)
        sid = _sid(unit, qual)
        unit.node_symbols[id(node)] = sid
        _bind(unit, scope, name, (sid, "class"))
        # extends 表达式可能包含调用。
        if getattr(node, "superClass", None) is not None:
            visit(node.superClass, prefix, scope, this_context)
        instance_values: List[Any] = []
        static_values: List[Any] = []
        for member in node.body.body:
            member_type = _type(member)
            if member_type == "MethodDefinition":
                method_name = _prop_key(member)
                if method_name is None:
                    continue
                context = qual + ".<static>" if member.static else qual
                method_sid = function(member.value, _join(qual, method_name), scope,
                                      context, class_name=qual)
                if member.kind == "method":
                    unit.this_tables.setdefault(context, {})[method_name] = method_sid
            elif member_type == "PropertyDefinition":
                field_name = _prop_key(member)
                value = getattr(member, "value", None)
                if value is None:
                    continue
                context = qual + ".<static>" if getattr(member, "static", False) else qual
                if field_name is not None and _type(value) in FUNC_TYPES:
                    # 函数值字段不在类求值/实例初始化时执行，登记为独立函数符号。
                    field_context = context if _type(value) == "ArrowFunctionExpression" else None
                    field_sid = function(value, _join(qual, field_name), scope,
                                         field_context, class_name=qual)
                    unit.this_tables.setdefault(context, {})[field_name] = field_sid
                    continue
                if getattr(member, "static", False):
                    static_values.append(value)
                else:
                    instance_values.append(value)
            elif member_type == "StaticBlock":
                static_values.append(member)
            # 其余类字段/未知成员没有可归属的调用，保持显式跳过。
        if instance_values:
            initializer("<instance_init>", instance_values, qual, qual, scope)
        if static_values:
            initializer("<static_init>", static_values, qual + ".<static>", qual, scope)
        return sid

    def visit(node: Any, prefix: str, scope: int, this_context: Optional[str],
              hint: Optional[str] = None, vue_options: bool = False) -> None:
        t = _type(node)
        unit.node_scopes[id(node)] = scope
        if t == "ExportDefaultDeclaration":
            decl = node.declaration
            if _type(decl) in FUNC_TYPES:
                name = decl.id.name if getattr(decl, "id", None) is not None else "default"
                binding = name if _type(decl) == "FunctionDeclaration" and decl.id is not None else None
                function(decl, name, scope, None, binding_name=binding)
            elif _type(decl) == "ClassExpression":
                # `export default class {}` 在 tree-sitter 里是匿名的 class 表达式
                name = decl.id.name if getattr(decl, "id", None) is not None else "default"
                class_symbol(decl, name, scope, None)
            else:
                visit(decl, prefix, scope, this_context, vue_options=unit.lang == "vue")
            return
        if t == "FunctionDeclaration":
            name = node.id.name
            function(node, _join(prefix, name), scope, None, binding_name=name)
            return
        if t in FUNC_TYPES:
            # 未命名的回调/函数值不再并入外层函数：独立符号、独立作用域、原始行列。
            loc = getattr(node, "loc", None)
            if getattr(node, "id", None) is not None:
                label = node.id.name
            elif loc is not None:
                label = f"anonymous@L{loc.start.line + base_line - 1}C{loc.start.column}"
            else:
                label = "anonymous"
            owner = prefix or "<module>"
            context = this_context if t == "ArrowFunctionExpression" else None
            function(node, _join(owner, label), scope, context)
            return
        if t in {"BlockStatement", "CatchClause", "ForStatement", "ForOfStatement", "ForInStatement", "SwitchStatement"}:
            scope = unit.new_scope(scope)
            if t == "CatchClause":
                for name in _pattern_names(node.param):
                    _bind(unit, scope, name, None)
        if t == "ClassDeclaration":
            name = node.id.name if node.id is not None else "default"
            class_symbol(node, name, scope, this_context, prefix)
            return
        if t == "VariableDeclaration":
            target_scope = scope
            if node.kind == "var":
                while target_scope not in unit.function_scopes:
                    target_scope = unit.parents[target_scope]
            for decl in node.declarations:
                names = _pattern_names(decl.id)
                init = decl.init
                name = decl.id.name if _type(decl.id) == "Identifier" else None
                if name and _type(init) == "ClassExpression":
                    # `const C = class {}`：类符号用变量名，而不是匿名里的 default
                    class_symbol(init, name, target_scope, this_context, prefix)
                elif name and _type(init) in FUNC_TYPES:
                    context = this_context if _type(init) == "ArrowFunctionExpression" else None
                    function(init, _join(prefix, name), target_scope, context, binding_name=name)
                else:
                    for bound in names:
                        _bind(unit, target_scope, bound, None)
                    if init is not None:
                        visit(init, prefix, scope, this_context,
                              hint=_join(prefix, name) if name else None)
                # 默认值中的调用也属于当前函数。
                visit(decl.id, prefix, scope, this_context)
            return
        if t == "ObjectExpression":
            object_prefix = hint or prefix
            for prop in node.properties:
                key = _prop_key(prop)
                value = getattr(prop, "value", None)
                if key is None or value is None:
                    for child in _children(prop):
                        visit(child, object_prefix, scope, this_context)
                    continue
                qual = _join(object_prefix, key)
                if _type(value) in FUNC_TYPES:
                    context = "<vue>" if vue_options and key != "setup" else None
                    if _type(value) == "ArrowFunctionExpression":
                        context = this_context
                    sid = function(value, qual, scope, context)
                    if vue_options and object_prefix == "methods" and prop.kind == "init":
                        unit.this_tables.setdefault("<vue>", {})[key] = sid
                else:
                    visit(value, qual, scope, this_context,
                          vue_options=vue_options and (key in VUE_SECTIONS or object_prefix != ""))
            return
        if t in {"CallExpression", "NewExpression"}:
            unit.call_scopes[id(node)] = scope
            unit.call_this[id(node)] = this_context
            visit(node.callee, prefix, scope, this_context)
            callback_index = 0
            callback_base = _callback_base(node.callee)
            for arg in node.arguments:
                if _type(arg) in FUNC_TYPES:
                    callback_index += 1
                    context = this_context if _type(arg) == "ArrowFunctionExpression" else None
                    if hint:
                        qual = _join(hint, f"callback_{callback_index}")
                    else:
                        owner = prefix or "<module>"
                        qual = _join(owner, f"{callback_base}.callback_{callback_index}")
                    function(arg, qual, scope, context)
                else:
                    visit(arg, prefix, scope, this_context, vue_options=vue_options)
            return
        if t in {"AssignmentExpression", "UpdateExpression"}:
            target = node.left if t == "AssignmentExpression" else node.argument
            root_target = target
            while _type(root_target) == "MemberExpression":
                root_target = root_target.object
            if _type(root_target) == "Identifier" and root_target.name == "Math":
                unit.mutated_math = True
            for name in _pattern_names(target):
                binding_scope = scope
                while name not in unit.scopes[binding_scope] and unit.parents[binding_scope] is not None:
                    binding_scope = unit.parents[binding_scope]
                unit.scopes[binding_scope][name] = None
        for child in _children(node):
            visit(child, prefix, scope, this_context)

    visit(root, "", 0, None)
    if _module_has_code(root):
        # 模块顶层散语句（含顶层 watch / 赋值 / 变量初始化）独立归 `<module>`。
        body_node = JSNode("BlockStatement", getattr(root, "loc", None),
                           body=list(getattr(root, "body", []) or []))
        qual = "<module>"
        if qual in unit.symbol_names:
            loc = getattr(body_node, "loc", None)
            suffix = (f"@L{loc.start.line + base_line - 1}C{loc.start.column}"
                      if loc is not None else "")
            qual += suffix
        unit.symbol_names.add(qual)
        sid = _sid(unit, qual)
        unit.node_symbols[id(body_node)] = sid
        unit.symbols.append(_JSSymbol(qual, body_node, base_line, None, None))


def _collect_imports(unit: _JSUnit, tree: Any) -> None:
    """符号就绪后登记显式导出，私有顶层函数不能被凭空跨文件解析。"""
    for child in tree.body:
        t = _type(child)
        if t == "ImportDeclaration":
            module = child.source.value
            for spec in child.specifiers:
                imported = "*"
                if _type(spec) == "ImportSpecifier":
                    imported = spec.imported.name
                elif _type(spec) == "ImportDefaultSpecifier":
                    imported = "default"
                unit.imports[spec.local.name] = (module, imported)
        elif t == "ExportDefaultDeclaration":
            decl = child.declaration
            sid = unit.node_symbols.get(id(decl))
            if sid:
                kind = "class" if _type(decl) in ("ClassDeclaration", "ClassExpression") else "function"
                unit.exports["default"] = (sid, kind)
            elif _type(decl) == "Identifier":
                target = unit.scopes[0].get(decl.name)
                if target:
                    unit.exports["default"] = target
        elif t == "ExportNamedDeclaration" and child.source is None:
            decl = child.declaration
            names: List[Tuple[str, str]] = []
            if _type(decl) in {"FunctionDeclaration", "ClassDeclaration"}:
                names.append((decl.id.name, decl.id.name))
            elif _type(decl) == "VariableDeclaration":
                for variable in decl.declarations:
                    names.extend((name, name) for name in _pattern_names(variable.id))
            for spec in child.specifiers:
                names.append((spec.local.name, spec.exported.name))
            for local, exported in names:
                target = unit.scopes[0].get(local)
                if target:
                    unit.exports[exported] = target


def _resolve_js_path(spec: str, importer_key: str, keys: Set[str]) -> Optional[str]:
    if not spec.startswith("."):
        return None
    base_dir = posixpath.dirname(importer_key)
    joined = posixpath.normpath(posixpath.join(base_dir, spec))
    for cand in (joined, joined + ".js", joined + ".mjs", joined + ".ts",
                 joined + ".tsx", joined + ".vue", joined + ".html",
                 joined + "/index.js", joined + "/index.ts", joined + "/index.vue"):
        if cand in keys:
            return cand
    return None


def _known_target(call: Any, target: Tuple[str, str], raw: str,
                  note: str) -> Tuple[Optional[str], str, str, str, str, bool]:
    sid, kind = target
    if kind == "class" and _type(call) != "NewExpression":
        return None, kind, UNRESOLVED, raw, "ES 类需要通过 new 构造", False
    return sid, kind, RESOLVED, raw, note, False


def _resolve_call(call: Any, unit: _JSUnit, units: Dict[str, _JSUnit],
                  keys: Set[str]) -> Tuple[Optional[str], str, str, str, str, bool]:
    """返回 (callee_id, target_kind, confidence, raw, note, external)。

    external（V-1）：True 表示「已知外部特征」（外部模块 / 平台 API /
    未知对象上的常见内建方法名）；confidence 仍为 unresolved，不冒充确定。
    """
    callee = call.callee
    t = _type(callee)
    scope = unit.call_scopes[id(call)]

    if t == "Identifier":
        name = callee.name
        bound, target = unit.lookup(name, scope)
        if bound:
            if target is None:
                return None, "function", UNRESOLVED, name, "局部绑定的目标未知（参数、普通变量或重赋值）", False
            return _known_target(call, target, name, "词法作用域解析")
        if name in unit.imports:
            module, imported = unit.imports[name]
            target_key = _resolve_js_path(module, unit.key, keys)
            if target_key is None:
                note = "外部模块" if not module.startswith(".") else f"相对导入 {module} 未在扫描范围内"
                return (None, "function", UNRESOLVED, name,
                        f"导入自 {module}，{note}", not module.startswith("."))
            other = units.get(target_key)
            if other is not None and imported == "*":
                return None, "function", UNRESOLVED, name, "命名空间导入需通过成员访问解析", False
            if other is not None and imported in other.exports:
                return _known_target(call, other.exports[imported], name, "跨文件导入解析")
            if other is not None and imported == "default":
                return None, "function", UNRESOLVED, name, f"{module} 的默认导出不是函数（可能是组件对象）", False
            return None, "function", UNRESOLVED, name, f"{module} 中未见导出 {imported}", False
        if name in _JS_GLOBALS:
            return None, "builtin", "", name, "", False
        return None, "function", UNRESOLVED, name, "目标无法静态确定（未绑定名/回调参数）", False

    if t == "MemberExpression" and callee.computed:
        return (None, "function", UNRESOLVED, _expr_repr(callee),
                "动态成员访问（计算属性），目标无法静态确定", False)

    if t == "MemberExpression" and not callee.computed:
        prop = callee.property.name if _type(callee.property) == "Identifier" else None
        obj = callee.object
        raw = _expr_repr(callee)          # 保留 `?.` / 动态对象原文，便于对照源码
        if prop is None:
            return None, "function", UNRESOLVED, raw, "动态成员调用", False
        if _type(obj) == "ThisExpression":
            context = unit.call_this[id(call)]
            hit = unit.this_tables.get(context, {}).get(prop)
            if hit:
                return hit, "function", RESOLVED, raw, "当前类/组件的方法调用", False
            return None, "function", UNRESOLVED, raw, "未见同名方法（可能是 data/computed 属性或外部注入）", False
        if _type(obj) == "Identifier":
            base = obj.name
            if unit.lookup(base, scope)[0]:
                if prop in _JS_BUILTIN_METHODS:
                    return (None, "function", UNRESOLVED, raw,
                            f"局部对象来源未知，方法名命中常见内建清单（{prop}），按外部处理", True)
                return None, "function", UNRESOLVED, raw, "局部对象来源未知（基础数据流不追踪对象类型）", False
            if base in unit.imports:
                module, imported = unit.imports[base]
                if imported != "*":
                    return None, "function", UNRESOLVED, raw, "非命名空间导入的成员访问", False
                target_key = _resolve_js_path(module, unit.key, keys)
                if target_key is None:
                    return (None, "function", UNRESOLVED, raw,
                            f"模块 {module} 不在扫描范围内", not module.startswith("."))
                other = units.get(target_key)
                if other is not None and prop in other.exports:
                    return _known_target(call, other.exports[prop], raw, "跨文件命名空间成员解析")
                return None, "function", UNRESOLVED, raw, f"{module} 中未见导出 {prop}", False
            if base in _PLATFORM_API:
                return None, "function", UNRESOLVED, raw, f"{base} 平台 API（uni-app/小程序）", True
            if base in _JS_GLOBALS:
                return None, "builtin", "", raw, "", False
            if prop in _JS_BUILTIN_METHODS:
                return (None, "function", UNRESOLVED, raw,
                        f"对象来源未知，方法名命中常见内建清单（{prop}），按外部处理", True)
            return None, "function", UNRESOLVED, raw, "对象来源未知（基础数据流不追踪对象类型）", False
        return None, "function", UNRESOLVED, raw, "对象来源未知", False

    return None, "other", UNRESOLVED, _expr_repr(callee), "调用目标为复杂表达式", False


# 表达式级短路：右侧（或 ?? 的右操作数）只有条件满足才会求值。
_SHORT_CIRCUIT = {
    "??": "为 null/undefined 时执行（?? 右操作数）",
    "&&": "为真时执行（&& 右操作数）",
    "||": "为假时执行（|| 右操作数）",
}


def _loc_line(node: Any) -> int:
    start = getattr(getattr(node, "loc", None), "start", None)
    return start.line if start else 0


def _spine_guards(node: Any) -> List[Dict[str, Any]]:
    """沿 object/callee 主轴收集已建立的可选链守卫（求值顺序），结构化。"""
    guards: List[Dict[str, Any]] = []
    while node is not None:
        t = _type(node)
        if t == "ChainExpression":
            break
        if t == "MemberExpression":
            if getattr(node, "optional", False):
                guards.append(_guard("optional_chain", _expr_repr(node.object),
                                     "positive", _loc_line(node), "可选链 ?. 短路"))
            node = node.object
        elif t in ("CallExpression", "NewExpression"):
            if t == "CallExpression" and getattr(node, "optional", False):
                guards.append(_guard("optional_chain", _expr_repr(node.callee),
                                     "positive", _loc_line(node), "可选调用 ?.() 短路"))
            node = node.callee
        else:
            break
    guards.reverse()
    return guards


def _call_guards(call: Any) -> List[Dict[str, Any]]:
    """收集这个调用自身的可选链短路条件（按求值顺序），结构化。

    先沿 callee 主轴收集更早建立的条件，再追加调用自己的可选调用守卫；
    遇到 ChainExpression（括号边界）停止，避免把 `(a?.b).c()` 误判成 `.c`
    也受 a 的短路保护。
    """
    guards = _spine_guards(call.callee)
    if _type(call) == "CallExpression" and getattr(call, "optional", False):
        guards.append(_guard("optional_chain", _expr_repr(call.callee),
                             "positive", _loc_line(call), "可选调用 ?.() 短路"))
    return guards


def _guard(kind: str, expr: str, branch: str, lineno: int, note: str = "") -> Dict[str, Any]:
    """结构化守卫（Round 2）：kind ∈ {if, ternary, loop, optional_chain, logical}。

    branch: positive=条件成立时执行；negative=条件不成立时执行（else / 三元否分支）。
    text 为兼容旧 `condition` 字段的可读串。
    """
    if kind == "optional_chain":
        text = f"{expr} 非空（{note or '可选链 ?. 短路'}）"
    else:
        prefix = {"if": "if", "ternary": "三元", "loop": "循环", "logical": "短路"}[kind]
        word = "为真时执行" if branch == "positive" else "为假时执行"
        text = f"{expr} {word}（{prefix}{('，' + note) if note else ''}）"
    return {"kind": kind, "expr": expr, "branch": branch, "lineno": lineno, "text": text}


def _loop_guard(node: Any) -> Dict[str, Any]:
    t = _type(node)
    if t in ("ForOfStatement", "ForInStatement"):
        left = _expr_repr(node.left) if node.left is not None else "?"
        right = _expr_repr(node.right) if node.right is not None else "?"
        kw = "of" if t == "ForOfStatement" else "in"
        expr = f"遍历 {left} {kw} {right}"
    elif t == "ForStatement":
        expr = _expr_repr(node.test) if node.test is not None else "for(;;) 无循环条件"
    else:
        expr = _expr_repr(node.test) if node.test is not None else "无条件循环"
    note = "循环体，可能不执行" + ("；do-while 至少执行一次" if t == "DoWhileStatement" else "")
    lineno = getattr(getattr(node, "loc", None), "start", None)
    return _guard("loop", expr, "positive",
                  lineno.line if lineno else 0, note)


def _iter_calls_with_conditions(func_node: Any, function_nodes: Set[int]):
    """产出 (call, guards)：guards 非空表示该调用只在某些条件下执行。

    Round 2：守卫升级为结构化列表——语句级（if / else / else-if / 三元 / 循环体）
    与表达式级（可选链、`??` / `&&` / `||` 短路右操作数）合并，按外层→内层排序。
    诚实边界：提前 return / 异常路径 / switch 分支尚未建模，guards 为空只表示
    未识别到已支持条件，不代表必定执行。

    与 `_owned_nodes` 使用同一套函数/类边界；每个 CallExpression 只产出一次。
    """
    def walk(node: Any, guards: List[Dict[str, Any]]):
        t = _type(node)
        if t == "IfStatement":
            test_repr = _expr_repr(node.test) if node.test is not None else "?"
            lineno_node = getattr(getattr(node, "loc", None), "start", None)
            lineno = lineno_node.line if lineno_node else 0
            walk_plain = list(guards)
            if node.test is not None:
                yield from walk(node.test, walk_plain)
            yield from walk(node.consequent,
                            guards + [_guard("if", test_repr, "positive", lineno)])
            if node.alternate is not None:
                negative = guards + [_guard("if", test_repr, "negative", lineno)]
                yield from walk(node.alternate, negative)
            return
        if t == "ConditionalExpression":
            test_repr = _expr_repr(node.test) if node.test is not None else "?"
            lineno_node = getattr(getattr(node, "loc", None), "start", None)
            lineno = lineno_node.line if lineno_node else 0
            if node.test is not None:
                yield from walk(node.test, list(guards))
            yield from walk(node.consequent,
                            guards + [_guard("ternary", test_repr, "positive", lineno)])
            yield from walk(node.alternate,
                            guards + [_guard("ternary", test_repr, "negative", lineno)])
            return
        if t in ("ForStatement", "ForInStatement", "ForOfStatement",
                 "WhileStatement", "DoWhileStatement"):
            loop_guards = guards + [_loop_guard(node)]
            if t == "ForStatement":
                for part in (node.init, node.test, node.update):
                    if part is not None:
                        yield from walk(part, list(guards))
            elif t in ("WhileStatement", "DoWhileStatement"):
                if node.test is not None:
                    yield from walk(node.test, list(guards))
            else:  # ForIn / ForOf：右侧可迭代对象在循环体外求值
                if node.right is not None:
                    yield from walk(node.right, list(guards))
            yield from walk(node.body, loop_guards)
            return
        if t in ("CallExpression", "NewExpression"):
            own = _call_guards(node) if t == "CallExpression" else []
            here = guards + own
            yield node, here
            if (id(node.callee) not in function_nodes
                    and _type(node.callee) not in {"ClassDeclaration", "ClassExpression"}):
                yield from walk(node.callee, guards)   # 被调表达式本身先求值
            for arg in node.arguments:                 # 参数只在调用真正发生时求值
                if id(arg) in function_nodes:
                    continue                           # 独立回调符号自带调用归属
                if _type(arg) in {"ClassDeclaration", "ClassExpression"}:
                    continue
                yield from walk(arg, here)
            return
        if t == "LogicalExpression" and getattr(node, "operator", "") in _SHORT_CIRCUIT:
            yield from walk(node.left, guards)
            lineno_node = getattr(getattr(node, "loc", None), "start", None)
            lineno = lineno_node.line if lineno_node else 0
            guard = _guard("logical", _expr_repr(node.left), "positive", lineno,
                           _SHORT_CIRCUIT[node.operator])
            yield from walk(node.right, guards + [guard])
            return
        if t == "MemberExpression":
            yield from walk(node.object, guards)   # 对象先求值
            # 同一 ChainExpression 里，object 上已建立的守卫会继续保护后续
            # 计算属性；括号产生的 ChainExpression 是边界，_spine_guards 会停止。
            prop_guards = guards + list(_spine_guards(node.object))
            if getattr(node, "optional", False):
                lineno_node = getattr(getattr(node, "loc", None), "start", None)
                prop_guards.append(_guard(
                    "optional_chain", _expr_repr(node.object), "positive",
                    _loc_line(node)))
            yield from walk(node.property, prop_guards)
            return
        if t == "ChainExpression":
            yield from walk(node.expression, guards)
            return
        if t == "TaggedTemplateExpression":
            yield from walk(node.tag, guards)
            yield from walk(node.quasi, guards)
            return
        for child in _children(node):
            if id(child) in function_nodes:
                continue
            if _type(child) in {"ClassDeclaration", "ClassExpression"}:
                continue
            yield from walk(child, guards)

    for child in _children(func_node):
        if id(child) in function_nodes:
            continue
        if _type(child) in {"ClassDeclaration", "ClassExpression"}:
            continue
        yield from walk(child, [])


def analyze_js_units(entries: List[Tuple[Path, str, str]],
                     data_nodes: Optional[List[DataNode]] = None,
                     data_edges: Optional[List[DataEdge]] = None,
                     config_root: Optional[Path] = None
                     ) -> Tuple[List[FunctionInfo], List[CallEdge], List[str]]:
    """分析所有 JS/Vue/HTML 单元，返回与 Python 管线同构的结果。

    entries: [(path, file_key, lang)]
    data_nodes / data_edges: 可选输出收集参数（GLM_VUE_DATAFLOW_TASK 约定）。
    两者同时提供时附带基础数据流分析并回填 CallEdge.param_map；缺省时保持旧行为。
    """
    if not HAS_JS_PARSER:
        return [], [], ["JS 解析需要可选依赖 tree-sitter：pip install 'makotrace[js]'"
                        "（tree-sitter + tree-sitter-javascript）"]

    units: Dict[str, _JSUnit] = {}
    nodes: List[FunctionInfo] = []
    edges: List[CallEdge] = []
    errors: List[str] = []

    for path, key, lang in entries:
        unit = _JSUnit(key, lang)
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (OSError, ValueError) as exc:
            errors.append(f"{key}: {exc}")
            continue
        try:
            block_errors: List[str] = []
            blocks = _script_blocks_full(text, lang, block_errors)
            errors.extend(f"{key}: {error}" for error in block_errors)
        except Exception as exc:  # 切块容错
            errors.append(f"{key}: {exc}")
            continue
        if not blocks:
            continue                          # 无 script 块（纯模板/样式）
        parsed_blocks = []
        for src, base_line, block_lang, base_column in blocks:
            if lang in ("ts", "tsx") and not HAS_TS_PARSER:
                errors.append(f"{key}: 需要 tree-sitter-typescript（pip install 'makotrace[js]'）")
                continue
            try:
                tree = parse_js(src, lang if lang in ("ts", "tsx") else block_lang)
            except JSParseError as parse_err:
                lineno = parse_err.line + base_line - 1
                errors.append(f"{key}: L{lineno}: JS/TS 解析失败（tree-sitter）: {parse_err}")
                continue
            _shift_first_line_columns(tree, base_column)
            parsed_blocks.append((tree, base_line))

        for tree, base_line in parsed_blocks:
            _collect_function_symbols(unit, tree, base_line)
        for tree, _ in parsed_blocks:
            _collect_imports(unit, tree)
        units[key] = unit

    keys = set(units)
    # JS 基础数据流（可选收集器启用时）：节点/边/param_map 一次性产出
    js_param_maps: Dict[int, List[Dict[str, str]]] = {}
    if data_nodes is not None and data_edges is not None:
        from .js_dataflow import analyze_js_dataflow
        js_nodes_map: Dict[str, DataNode] = {}
        js_edge_list: List[DataEdge] = []
        analyze_js_dataflow(units, keys, _resolve_call,
                            _iter_calls_with_conditions, _JS_GLOBALS,
                            js_nodes_map, js_edge_list, js_param_maps, config_root)
        data_nodes.extend(js_nodes_map.values())
        data_edges.extend(js_edge_list)
    for key in sorted(units):
        unit = units[key]
        for sym in unit.symbols:
            node = sym.node
            loc = getattr(node, "loc", None)
            lineno = (loc.start.line if loc else 1) + sym.base_line - 1
            end_line = loc.end.line + sym.base_line - 1 if loc else lineno
            params = [_param_repr(p) for p in getattr(node, "params", [])]
            nodes.append(FunctionInfo(
                symbol_id=_sid(unit, sym.qual),
                name=sym.qual.rsplit(".", 1)[-1],
                file=key,
                class_name=sym.class_name,
                params=params,
                lineno=lineno,
                end_lineno=end_line,
                control=_count_control(node, unit.function_nodes),
                fingerprint=_fingerprint(node),
                doc_summary=None,
                is_async=bool(getattr(node, "async", False)),
            ))
        for sym in unit.symbols:
            caller_id = _sid(unit, sym.qual)
            for call, guards in _iter_calls_with_conditions(sym.node, unit.function_nodes):
                callee_id, kind, confidence, raw, note, external = _resolve_call(call, unit, units, keys)
                if kind == "builtin":
                    continue
                args = []
                for a in call.arguments:
                    if _type(a) == "SpreadElement":
                        args.append("..." + _expr_repr(a.argument))
                    else:
                        args.append(_expr_repr(a))
                loc = getattr(call, "loc", None)
                # Guards, like call sites, must refer to original Vue/HTML lines.
                # Copy dictionaries: traversal may share an outer guard between calls.
                guards = [dict(g, lineno=g["lineno"] + sym.base_line - 1)
                          for g in guards]
                condition = "；".join(dict.fromkeys(g["text"] for g in guards))
                edges.append(CallEdge(
                    caller_id=caller_id,
                    callee_id=callee_id,
                    target_raw=raw,
                    confidence=confidence,
                    target_kind=kind,
                    args=args,
                    lineno=(loc.start.line if loc else 1) + sym.base_line - 1,
                    note=note,
                    conditional=bool(guards),
                    condition=condition,
                    guards=list(guards) or None,
                    external=external,
                    param_map=js_param_maps.get(id(call)),
                ))

    nodes.sort(key=lambda f: (f.file, f.lineno, f.name))
    edges.sort(key=lambda e: (e.caller_id, e.lineno))
    return nodes, edges, errors
