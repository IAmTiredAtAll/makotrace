"""调用图与基础数据流提取（Week 2）。

对应 Notion Week 2 全部五项：
- 识别可静态确定的直接函数调用；无法确认的目标按三档可信度标记，不假装确定
- 调用边记录实参表达式、调用源位置，并携带可解析的实参 → 形参映射
- 简单变量赋值、显式属性读写（self.*）、直接返回、简单返回值接收（dataflow.py）
- 统一输出函数/数据节点与调用/读写/传参/返回边的 JSON（CallGraphResult）
- 版本间节点与边对比由 graph.py 按 payload 进行

解析规则（MVP 边界，诚实优先）：
- 同文件顶层函数直接调用、同类 self 方法调用               → resolved
- import 本地模块 / from 本地模块 import 函数（绝对导入）   → resolved（跨文件）
- from .mod import name / from ..mod import name（相对导入）→ resolved（按本文件包路径精确定位）
- from . import mod 后的 mod.f()、from . import name 的包内定义 → resolved
- 本地类构造 ClassName(...)                                → resolved，指向类符号
- x = ClassName(...) 后的 x.m(...)                          → possible（类型追踪，未运行验证）
- 参数函数 callback(x)、未知对象方法、外部模块函数           → unresolved（说明原因）
- builtins（print/len 等）不产生边
- 模块级调用不记录；lambda 体内调用归属最近具名函数并注明延迟执行；* 导入不展开；
  绝对导入同名模块冲突取首个

相对导入边界：只在本轮已扫描文件里按「当前文件包路径 + level 上溯 + 模块名」精确匹配，
不用同名 stem 兜底（嵌套包各有 b.py 时不会串包）；目标在扫描根之外、缺失、歧义、
星号导入或动态重导出，一律保留 unresolved 并写明原因，绝不读盘外文件或 import 被分析项目。
这是基础静态解析，不是完整 Python 名字绑定器：循环导入、显式重导出、运行时 sys.path
与 importlib 动态导入都不在保证范围内。
"""

from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

from .dataflow import analyze_function, collect_var_types, param_names, typed_method_target
from .model import (
    POSSIBLE,
    RESOLVED,
    UNRESOLVED,
    CallEdge,
    CallGraphResult,
    DataEdge,
    FunctionInfo,
)
from .js_adapter import analyze_js_units
from .scanner import (
    extract_function_nodes,
    extract_functions,
    file_key,
    iter_source_files,
    source_lang,
)

_BUILTINS: Set[str] = set(dir(builtins))

# V-1：常见标准库/内建类型方法名清单。对象来源未知时方法名命中本清单 → external=True。
# 诚实边界：这是按方法名的启发式识别，用户自定义同名方法可能被误标为外部
# （confidence 仍为 unresolved，不冒充确定，只是归类）。
_STDLIB_METHOD_NAMES: Set[str] = {
    # list / dict / set
    "append", "extend", "insert", "pop", "remove", "clear", "index", "count",
    "sort", "reverse", "copy",
    "get", "setdefault", "keys", "values", "items", "update", "fromkeys",
    "add", "discard", "union", "intersection", "difference",
    # str
    "strip", "lstrip", "rstrip", "split", "rsplit", "splitlines", "join",
    "replace", "startswith", "endswith", "lower", "upper", "title",
    "capitalize", "casefold", "format", "encode", "decode", "find", "rfind",
    "isdigit", "isalpha", "isspace", "islower", "isupper",
    # 文件 / IO
    "read", "write", "readline", "readlines", "writelines", "close", "flush",
    "seek", "tell",
    # re
    "search", "match", "findall", "finditer", "sub", "subn", "compile",
    "group", "groups", "groupdict",
    # pathlib / hashlib / datetime / json 常用
    "isfile", "isdir", "exists", "mkdir", "joinpath", "glob", "resolve",
    "read_text", "write_text", "sha256", "md5", "hexdigest",
    "now", "strftime", "strptime", "dump", "dumps", "load", "loads",
}
_SKIP_DEF_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

ResolveFn = Callable[[ast.Call], Tuple[Optional[str], str, str, str, str]]


@dataclass
class _FileTable:
    """单文件的符号表与导入信息（调用目标解析用）。"""

    key: str
    tree: ast.Module
    top_funcs: Dict[str, str] = field(default_factory=dict)   # 顶层函数名 → symbol_id
    methods: Dict[str, Dict[str, str]] = field(default_factory=dict)  # 类限定名 → {方法名 → symbol_id}
    class_names: Set[str] = field(default_factory=set)        # 顶层类名（构造调用解析）
    # 名字 → (level, 模块名, 原名)。level=0 为绝对导入；>0 为相对导入，具体文件在
    # 解析阶段按本文件包路径定位（扫描全部文件结束后才可能知道目标是否存在）。
    from_imports: Dict[str, Tuple[int, str, str]] = field(default_factory=dict)
    module_imports: Dict[str, str] = field(default_factory=dict)  # 别名 → 绝对模块顶层名
    # from . import b / from .. import b as m：别名 → (level, 子模块名)。
    # 它可能是子模块（b.helper()），也可能是包 __init__.py 里的定义（b()）。
    rel_modules: Dict[str, Tuple[int, str]] = field(default_factory=dict)
    # (level, 模块名) 的星号导入；名字来源无法静态展开，只用于给 unresolved 补原因。
    star_imports: List[Tuple[int, str]] = field(default_factory=list)


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return "<expr>"


def _build_file_table(tree: ast.Module, key: str) -> _FileTable:
    table = _FileTable(key=key, tree=tree)
    for qual, class_name, node in extract_function_nodes(tree):
        if class_name is not None:
            table.methods.setdefault(class_name, {})[node.name] = f"{key}::{qual}"
        elif "." not in qual:
            table.top_funcs[node.name] = f"{key}::{qual}"
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef):
            table.class_names.add(stmt.name)
    return table


def _collect_imports(tree: ast.Module, table: _FileTable) -> None:
    """收集导入记录；相对导入只记 level + 模块名，留到扫描完成后再定位。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                table.module_imports[alias.asname or top] = top
        elif isinstance(node, ast.ImportFrom):
            level = node.level or 0
            module = node.module or ""
            for alias in node.names:
                if alias.name == "*":
                    table.star_imports.append((level, module))
                    continue
                name = alias.asname or alias.name
                if level == 0:
                    if not module:
                        continue
                    table.from_imports[name] = (0, module, alias.name)
                elif module:
                    # from .b import helper / from ..b import helper as h
                    table.from_imports[name] = (level, module, alias.name)
                else:
                    # from . import b / from .. import b as module
                    table.rel_modules[name] = (level, alias.name)


def _rel_text(level: int, module: str) -> str:
    """相对导入的可读写法，如 "..b" / "."。"""
    return "." * level + module


def _package_parts(key: str) -> List[str]:
    """文件 key 对应的包目录层级；顶层文件返回 []。"""
    return key.split("/")[:-1]


def _relative_target_key(
    current_key: str,
    level: int,
    module: str,
    files: Dict[str, "_FileTable"],
) -> Tuple[Optional[str], str]:
    """相对导入 → 已扫描文件的 key；返回 (key, 失败原因)。

    只在本轮已扫描文件里按「当前文件包路径 + level 上溯 + 模块名」精确匹配：
    - 不用同名 stem 兜底，嵌套包各有 b.py 时不会串包；
    - 目标不在已扫描文件内时返回 None，绝不读盘外文件、不 import 被分析项目。
    包目录优先于同名模块（与 Python 导入器一致：先找 __init__.py）。
    """
    parts = _package_parts(current_key)
    up = max(level - 1, 0)
    if up > len(parts):
        return None, "超出扫描根"
    base = parts[: len(parts) - up] if up else list(parts)
    if module:
        base = base + [part for part in module.split(".") if part]
    if not base:
        if "__init__.py" in files:
            return "__init__.py", ""
        return None, "无法确定包路径"
    rel = "/".join(base)
    for candidate in (rel + "/__init__.py", rel + ".py"):
        if candidate in files:
            return candidate, ""
    return None, "目标不在本次扫描范围内"


def _lookup_in_key(
    key: str,
    target_name: str,
    files: Dict[str, "_FileTable"],
) -> Optional[Tuple[str, str]]:
    """在指定文件里查找顶层函数/类；返回 (callee_id, target_kind) 或 None。"""
    other = files.get(key)
    if other is None:
        return None
    if target_name in other.top_funcs:
        return other.top_funcs[target_name], "function"
    if target_name in other.class_names:
        return f"{key}::{target_name}", "class"
    return None


def _has_imported_binding(key: str, name: str, files: Dict[str, "_FileTable"]) -> bool:
    """Known package bindings take precedence over a same-named submodule.

    Unexpanded reexports and simple assignments are bindings too: their attributes
    remain unknown rather than being redirected to a different module.
    """
    other = files.get(key)
    if other is None:
        return False
    if (_lookup_in_key(key, name, files) is not None or name in other.from_imports
            or name in other.module_imports or name in other.rel_modules):
        return True
    for stmt in other.tree.body:
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(stmt, ast.AnnAssign) else []
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            return True
    return False


def _build_module_map(files: Dict[str, "_FileTable"]) -> Dict[str, str]:
    """模块名 → 文件 key：优先完整点分路径，退化到文件 stem。"""
    module_map: Dict[str, str] = {}
    for key in sorted(files):
        dotted = key[:-3].replace("/", ".") if key.endswith(".py") else key.replace("/", ".")
        module_map.setdefault(dotted, key)
        module_map.setdefault(dotted.rsplit(".", 1)[-1], key)
    return module_map


def _lookup_other(
    module_name: str,
    target_name: str,
    module_map: Dict[str, str],
    files: Dict[str, "_FileTable"],
) -> Optional[Tuple[str, str]]:
    """在本地模块中查找名字；返回 (callee_id, target_kind) 或 None。"""
    key = _module_key(module_name, module_map, files)
    if key is None:
        return None
    return _lookup_in_key(key, target_name, files)


def _module_key(
    module_name: str,
    module_map: Dict[str, str],
    files: Dict[str, "_FileTable"],
) -> Optional[str]:
    """绝对模块名 → 已扫描文件 key（含包 __init__.py）；找不到返回 None。"""
    key = module_map.get(module_name)
    if key is None and module_name:
        candidate = module_name.replace(".", "/") + "/__init__.py"
        if candidate in files:
            key = candidate
    return key


def _resolve_target(
    call: ast.Call,
    caller_class: Optional[str],
    table: _FileTable,
    files: Dict[str, "_FileTable"],
    module_map: Dict[str, str],
    methods_by_class: Dict[str, Dict[str, str]],
    var_types: Optional[Dict[str, Tuple[str, int]]] = None,
) -> Tuple[Optional[str], str, str, str, str, bool]:
    """解析调用目标：返回 (callee_id, target_kind, confidence, raw, note, external)。

    external（V-1）：True 表示「已知外部特征」——外部模块导入，或对象来源未知
    但方法名命中常见标准库方法清单。confidence 仍为 unresolved，不冒充确定。
    """
    func = call.func
    var_types = var_types or {}

    if isinstance(func, ast.Name):
        name = func.id
        if name in table.top_funcs:
            return table.top_funcs[name], "function", RESOLVED, name, "", False
        if name in table.class_names:
            return f"{table.key}::{name}", "class", RESOLVED, name, "构造调用，指向类符号", False
        if name in table.from_imports:
            level, module_name, orig = table.from_imports[name]
            if level == 0:
                found = _lookup_other(module_name, orig, module_map, files)
                if found is not None:
                    callee_id, kind = found
                    return callee_id, kind, RESOLVED, name, "跨文件导入解析", False
                return None, "function", UNRESOLVED, name, f"导入自模块 {module_name}，不在本项目内或目标未知", True
            target_key, reason = _relative_target_key(table.key, level, module_name, files)
            if target_key is None:
                return (None, "function", UNRESOLVED, name,
                        f"相对导入 {_rel_text(level, module_name)} 无法定位（{reason}）", False)
            found = _lookup_in_key(target_key, orig, files)
            if found is not None:
                callee_id, kind = found
                return callee_id, kind, RESOLVED, name, "相对导入解析", False
            return (None, "function", UNRESOLVED, name,
                    f"相对导入 {_rel_text(level, module_name)} 中未见 {orig}", False)
        if name in table.rel_modules:
            level, sub = table.rel_modules[name]
            base_key, reason = _relative_target_key(table.key, level, "", files)
            if base_key is not None and (base_key == "__init__.py" or base_key.endswith("/__init__.py")):
                found = _lookup_in_key(base_key, sub, files)
                if found is not None:
                    callee_id, kind = found
                    return callee_id, kind, RESOLVED, name, "相对导入解析（包 __init__）", False
            if base_key is None:
                return (None, "function", UNRESOLVED, name,
                        f"相对导入 .{sub} 无法定位（{reason}）", False)
            sub_key, _ = _relative_target_key(table.key, level, sub, files)
            if sub_key is not None:
                return (None, "function", UNRESOLVED, name,
                        f"相对导入 .{sub} 是模块而非函数", False)
            return (None, "function", UNRESOLVED, name,
                    f"相对导入 .{sub} 既非包内定义也非已扫描子模块", False)
        if name in _BUILTINS:
            return None, "builtin", "", name, "", False
        note = "目标无法静态确定（未绑定名/参数函数）"
        if table.star_imports:
            note += "；文件存在星号导入，名字来源未展开"
        return None, "function", UNRESOLVED, name, note, False

    if isinstance(func, ast.Attribute):
        attr = func.attr
        if isinstance(func.value, ast.Name):
            base = func.value.id
            if base == "self" and caller_class is not None:
                method = table.methods.get(caller_class, {}).get(attr)
                if method is not None:
                    return method, "function", RESOLVED, f"self.{attr}", "类内方法调用", False
                return None, "function", UNRESOLVED, f"self.{attr}", f"{caller_class} 中未见方法 {attr}", False
            typed = typed_method_target(base, attr, var_types, methods_by_class)
            if typed is not None:
                method, note = typed
                return method, "function", POSSIBLE, f"{base}.{attr}", note, False
            if base in table.from_imports:
                # from .sub import deep 后的 deep.leaf()：名字本身是子模块
                level, module_name, orig = table.from_imports[base]
                parent_key = (_module_key(module_name, module_map, files) if level == 0 else
                              _relative_target_key(table.key, level, module_name, files)[0])
                if parent_key is not None and _has_imported_binding(parent_key, orig, files):
                    return (None, "function", UNRESOLVED, f"{base}.{attr}",
                            f"导入名 {orig} 已在目标文件绑定，其属性来源未分析", False)
                if level == 0:
                    sub_key = _module_key(module_name + "." + orig, module_map, files)
                else:
                    sub_key, _ = _relative_target_key(
                        table.key, level, module_name + "." + orig, files)
                if sub_key is not None:
                    found = _lookup_in_key(sub_key, attr, files)
                    if found is not None:
                        callee_id, kind = found
                        note = "跨文件模块属性解析" if level == 0 else "相对导入子模块属性解析"
                        return callee_id, kind, RESOLVED, f"{base}.{attr}", note, False
                    return (None, "function", UNRESOLVED, f"{base}.{attr}",
                            f"导入模块 {orig} 中未见 {attr}", False)
            if base in table.rel_modules:
                level, sub = table.rel_modules[base]
                parent_key, _ = _relative_target_key(table.key, level, "", files)
                if parent_key is not None and _has_imported_binding(parent_key, sub, files):
                    return (None, "function", UNRESOLVED, f"{base}.{attr}",
                            f"包内名字 {sub} 已绑定，其属性来源未分析", False)
                key, reason = _relative_target_key(table.key, level, sub, files)
                if key is None:
                    return (None, "function", UNRESOLVED, f"{base}.{attr}",
                            f"相对导入 .{sub} 无法定位（{reason}）", False)
                found = _lookup_in_key(key, attr, files)
                if found is not None:
                    callee_id, kind = found
                    return callee_id, kind, RESOLVED, f"{base}.{attr}", "相对导入模块属性解析", False
                return (None, "function", UNRESOLVED, f"{base}.{attr}",
                        f"相对导入模块 {sub} 中未见 {attr}", False)
            if base in table.module_imports:
                module_name = table.module_imports[base]
                found = _lookup_other(module_name, attr, module_map, files)
                if found is not None:
                    callee_id, kind = found
                    return callee_id, kind, RESOLVED, f"{base}.{attr}", "跨文件模块属性解析", False
                return None, "function", UNRESOLVED, f"{base}.{attr}", f"模块 {module_name} 不在本项目内或目标未知", True
        if attr in _STDLIB_METHOD_NAMES:
            return (None, "function", UNRESOLVED, _unparse(func),
                    f"对象来源未知，方法名命中常见标准库清单（{attr}），按外部处理", True)
        return None, "function", UNRESOLVED, _unparse(func), "对象来源未知", False

    return None, "other", UNRESOLVED, _unparse(func), "调用目标为复杂表达式", False


def _iter_calls(func_node: ast.AST) -> Iterator[Tuple[ast.Call, bool]]:
    """产出函数自身的调用点；不进入嵌套 def/class。

    嵌套函数的调用在处理该嵌套符号时归属它自己。lambda 没有独立符号，
    因而体内调用归属最近具名函数，并通过布尔值标出其延迟执行语义。
    """
    def walk(node: ast.AST, in_lambda: bool = False) -> Iterator[Tuple[ast.Call, bool]]:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _SKIP_DEF_TYPES):
                continue
            child_in_lambda = in_lambda or isinstance(child, ast.Lambda)
            if isinstance(child, ast.Call):
                yield child, child_in_lambda
            yield from walk(child, child_in_lambda)

    yield from walk(func_node)


def _build_param_map(
    call: ast.Call,
    callee_id: str,
    params_by_symbol: Dict[str, List[str]],
    is_method_by_symbol: Dict[str, bool],
) -> Optional[List[Dict[str, str]]]:
    """实参 → 形参映射：可解析的部分；解析不了的记占位说明。"""
    names = params_by_symbol.get(callee_id)
    if not names:
        return None
    pos = list(names)
    if is_method_by_symbol.get(callee_id) and pos and pos[0] == "self":
        pos = pos[1:]
    mapping: List[Dict[str, str]] = []
    for arg, param in zip(call.args, pos):
        mapping.append({"param": param, "arg": _unparse(arg)})
    if len(call.args) > len(pos):
        mapping.append({"param": "*", "arg": f"…{len(call.args) - len(pos)} 个未映射"})
    for kw in call.keywords:
        mapping.append({"param": kw.arg or "**", "arg": _unparse(kw.value)})
    return mapping or None


def build_call_graph(root: Path) -> CallGraphResult:
    """扫描目录/文件并构建调用图 + 基础数据流。

    Python 走本模块完整管线；.js/.vue/.html 走 tree-sitter 适配器（需可选依赖），
    两边映射到同一套模型后合并。
    """
    root = Path(root)
    files: Dict[str, _FileTable] = {}
    nodes: List[FunctionInfo] = []
    errors: List[str] = []
    js_entries: List[Tuple[Path, str, str]] = []
    files_scanned = 0

    for path in iter_source_files(root):
        key = file_key(root, path)
        files_scanned += 1
        lang = source_lang(path) or "python"
        if lang != "python":
            js_entries.append((path, key, lang))
            continue
        try:
            source = path.read_text(encoding="utf-8-sig")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError, ValueError) as exc:
            errors.append(f"{key}: {exc}")
            continue
        nodes.extend(extract_functions(tree, key))
        table = _build_file_table(tree, key)
        _collect_imports(tree, table)
        files[key] = table

    module_map = _build_module_map(files)

    # 跨文件统一的辅助索引：形参名 / 是否方法 / 类 → 方法表
    params_by_symbol: Dict[str, List[str]] = {}
    is_method_by_symbol: Dict[str, bool] = {}
    methods_by_class: Dict[str, Dict[str, str]] = {}
    for key, table in files.items():
        for qual, class_name, node in extract_function_nodes(table.tree):
            symbol_id = f"{key}::{qual}"
            params_by_symbol[symbol_id] = param_names(node)
            is_method_by_symbol[symbol_id] = class_name is not None
        for class_qual, methods in table.methods.items():
            methods_by_class.setdefault(f"{key}::{class_qual}", {}).update(methods)

    def make_resolver(table: _FileTable, caller_class: Optional[str],
                      var_types: Dict[str, Tuple[str, int]]) -> ResolveFn:
        return lambda call: _resolve_target(
            call, caller_class, table, files, module_map, methods_by_class, var_types)

    # Pass A：每个函数的数据流分析（赋值/读写/返回/接收），顺带建立数据节点
    data_nodes: Dict[str, object] = {}
    collectors: Dict[str, object] = {}
    func_ctx: Dict[str, Tuple[_FileTable, Optional[str], ast.AST, ResolveFn, Dict[str, Tuple[str, int]]]] = {}
    for key in sorted(files):
        table = files[key]
        for qual, class_name, node in extract_function_nodes(table.tree):
            symbol_id = f"{key}::{qual}"
            resolver0 = make_resolver(table, class_name, {})
            var_types = collect_var_types(node, class_name, resolver0)
            resolver = make_resolver(table, class_name, var_types)
            func_ctx[symbol_id] = (table, class_name, node, resolver, var_types)
            collector = analyze_function(symbol_id, class_name, key, node, resolver)
            collectors[symbol_id] = collector
            for dn in collector.nodes.values():
                data_nodes.setdefault(dn.id, dn)

    # Pass B：调用边（含实参→形参映射与 param 传参边）
    edges: List[CallEdge] = []
    data_edges: List[DataEdge] = []
    for symbol_id in sorted(func_ctx):
        table, class_name, node, resolver, var_types = func_ctx[symbol_id]
        collector = collectors[symbol_id]
        caller_params = [p for p in params_by_symbol.get(symbol_id, [])]
        if is_method_by_symbol.get(symbol_id) and caller_params and caller_params[0] == "self":
            caller_params = caller_params[1:]

        for call, in_lambda in _iter_calls(node):
            callee_id, kind, confidence, raw, note, external = resolver(call)
            if kind == "builtin":
                continue
            if in_lambda:
                deferred = "lambda 体内调用，归属最近具名函数；仅在 lambda 被执行时发生"
                note = f"{note}；{deferred}" if note else deferred
            args = [_unparse(a) for a in call.args]
            args += [
                "**" + _unparse(kw.value) if kw.arg is None else f"{kw.arg}={_unparse(kw.value)}"
                for kw in call.keywords
            ]
            param_map = None
            if kind == "function" and callee_id:
                param_map = _build_param_map(call, callee_id, params_by_symbol, is_method_by_symbol)
                # param 传参边：实参为简单变量名时
                pos_names = list(params_by_symbol.get(callee_id, []))
                if is_method_by_symbol.get(callee_id) and pos_names and pos_names[0] == "self":
                    pos_names = pos_names[1:]
                for arg, param in (() if in_lambda else zip(call.args, pos_names)):
                    if isinstance(arg, ast.Name):
                        if arg.id in caller_params:
                            src = collector.param_node(arg.id, call.lineno)
                        else:
                            src = collector.var_node(arg.id, call.lineno)
                        data_nodes.setdefault(src, collector.nodes[src])
                        data_edges.append(DataEdge(
                            kind="param", source=src, target=f"{callee_id}$param:{param}",
                            expr=f"{arg.id} → {param}", lineno=call.lineno,
                            confidence=confidence))
            edges.append(CallEdge(
                caller_id=symbol_id,
                callee_id=callee_id,
                target_raw=raw,
                confidence=confidence,
                target_kind=kind,
                args=args,
                lineno=call.lineno,
                note=note,
                param_map=param_map,
                external=external,
            ))

    # 汇总数据边（各 collector 的边 + 传参边）
    for symbol_id in sorted(collectors):
        data_edges.extend(collectors[symbol_id].edges)
    # 注意：JS 数据节点在下方合并点之后才能定稿，此处不再提前取快照/排序
    data_edges.sort(key=lambda e: (e.kind, e.source, e.lineno))

    # JS / Vue / HTML 适配器结果合并（同一套模型对象）
    if js_entries:
        js_data_nodes: List = []
        js_data_edges: List = []
        js_nodes, js_edges, js_errors = analyze_js_units(
            js_entries, data_nodes=js_data_nodes, data_edges=js_data_edges,
            config_root=root if root.is_dir() else None)
        nodes.extend(js_nodes)
        edges.extend(js_edges)
        errors.extend(js_errors)
        for dn in js_data_nodes:
            data_nodes.setdefault(dn.id, dn)
        data_edges.extend(js_data_edges)
    data_node_list = list(data_nodes.values())
    data_node_list.sort(key=lambda d: (d.file, d.id))

    nodes.sort(key=lambda f: (f.file, f.lineno, f.name))
    edges.sort(key=lambda e: (e.caller_id, e.lineno))
    return CallGraphResult(
        root=str(root),
        files_scanned=files_scanned,
        nodes=nodes,
        edges=edges,
        data_nodes=data_node_list,
        data_edges=data_edges,
        errors=errors,
    )
