"""JS / Vue / TS 基础数据流（对应 docs/GLM_VUE_DATAFLOW_TASK.md，2026-11-21）。

设计要点：
- 模型与 ID 约定完全沿用 Python 侧（dataflow.py）：param / var / attr / ret 节点、
  write / read / return / recv / param 边、`$call:<raw>` 占位节点——前端与 payload 零适配
- 以 js_adapter 已登记符号为单位逐函数分析；遍历「自有函数体」时跳过独立符号
  （unit.function_nodes）与类体，与调用归属（_iter_calls_with_conditions）同一边界
- 依赖注入：resolve_call / iter_calls / 全局名集合由 js_adapter 传入，避免循环导入

首版诚实边界（不做、不猜）：
- 闭包跨函数写、computed/watch 响应依赖、props/emits/v-model、模板事件、`this.*`
- 记录静态点路径，不做对象别名或响应式语义推断
- read 只覆盖赋值右值与 return 表达式；表达式不是运行时数值
- 同一行多个调用的 recv 只处理「右值为单一调用」的可确认情形
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .values import inspect_write, lookup_rules, member_path
from .model import RESOLVED, UNRESOLVED, DataEdge, DataNode

_CallIter = Callable[[Any, Set[int]], Any]          # _iter_calls_with_conditions
_Resolve = Callable[[Any, Any, Dict[str, Any], Set[str]], tuple]


def _type(node: Any) -> str:
    return getattr(node, "type", "")


def _line(node: Any, base_line: int) -> int:
    start = getattr(getattr(node, "loc", None), "start", None)
    return (start.line if start else 1) + base_line - 1


def _expr_repr(node: Any, prec: int = 0) -> str:
    # 延迟绑定 js_adapter 的 _expr_repr（该函数纯函数，直接导入会循环）。
    # 优先级/括号逻辑全部走原件，避免影子实现语义分叉（实测：影子拼接曾把
    # (a ?? 0) + 1 折叠成 a ?? 0 + 1，改变运算符优先级语义）。
    from .js_adapter import _expr_repr as repr_fn
    return repr_fn(node, prec)


def _param_names(func_node: Any) -> Tuple[List[Optional[str]], Optional[int]]:
    """提取形参简单名。返回 (逐位置名字，rest 位置)；解构形参该位置为 None。"""
    names: List[Optional[str]] = []
    rest: Optional[int] = None
    for p in getattr(func_node, "params", []) or []:
        t = _type(p)
        if t == "Identifier":
            names.append(p.name)
        elif t == "AssignmentPattern" and _type(p.left) == "Identifier":
            names.append(p.left.name)
        elif t == "RestElement":
            rest = len(names)
            arg = p.argument
            names.append(arg.name if _type(arg) == "Identifier" else None)
        else:                                  # 解构 / 复杂模式
            names.append(None)
    return names, rest


class _Collector:
    """单个 JS 符号的数据流收集器（ID 与 Python 侧同构）。"""

    def __init__(self, fid: str, file_key: str, func_node: Any, base_line: int,
                 unit: Any, resolve_call: _Resolve, units: Dict[str, Any],
                 keys: Set[str], js_globals: Set[str]):
        self.fid = fid
        self.file_key = file_key
        self.func_node = func_node
        self.base_line = base_line
        self.unit = unit
        self.resolve_call = resolve_call
        self.units = units
        self.keys = keys
        self.js_globals = js_globals
        self.nodes: Dict[str, DataNode] = {}
        self.edges: List[DataEdge] = []
        self.param_names: Set[str] = set()
        self.constants = {}
        self.this_known = False

    # ---- 节点 ----
    def _node(self, node_id: str, name: str, kind: str, lineno: int,
              note: str = "") -> str:
        if node_id not in self.nodes:
            self.nodes[node_id] = DataNode(
                id=node_id, owner=self.fid, name=name, kind=kind,
                file=self.file_key, lineno=lineno, note=note)
        return node_id

    def param_node(self, name: str, lineno: int) -> str:
        return self._node(f"{self.fid}$param:{name}", name, "param", lineno)

    def var_node(self, name: str, lineno: int) -> str:
        return self._node(f"{self.fid}$var:{name}", name, "var", lineno)

    def attr_value_node(self, base: str, lineno: int) -> str:
        return self._node(f"{self.fid}$attr:{base}.value", f"{base}.value",
                          "attr", lineno, "显式 .value（ref 语义未追踪）")

    def attr_node(self, path, line):
        if path.count(".") == 1 and path.endswith(".value"):
            return self.attr_value_node(path[:-6], line)
        note = "静态属性路径，未判断别名或运行时对象身份"
        if path == "this" or path.startswith("this."):
            if self.this_known:
                note = ("this 属性：仅按当前类/组件方法归属，未追踪实例身份、别名或动态字段")
            else:
                note = ("this 属性：普通函数中的 this 运行时身份不确定；"
                        "仅按源码拼写归到当前函数，不能确认对象")
        return self._node(f"{self.fid}$attr:{path}", path, "attr", line, note)

    def ret_node(self, lineno: int) -> str:
        return self._node(f"{self.fid}$ret:return", "return", "ret", lineno)

    def call_placeholder(self, raw: str, lineno: int) -> str:
        return self._node(f"{self.fid}$call:{raw}", raw, "var", lineno,
                          "未解析调用结果")

    def ref_source(self, name: str, lineno: int) -> str:
        """读取源的节点：形参用 param 节点，否则 var 节点（与 Python 侧一致）。"""
        if name in self.param_names:
            return self.param_node(name, lineno)
        return self.var_node(name, lineno)

    # ---- 右值引用读取 ----
    def read_refs(self, expr: Any, lineno: int) -> None:
        for kind, payload, line in self._iter_refs(expr):
            if kind == "id":
                name = payload
                if name in self.js_globals or name in self.unit.imports:
                    continue
                self.edges.append(DataEdge(
                    kind="read", source=self.ref_source(name, line),
                    target=self.fid, expr=name, lineno=line))
            elif kind == "attr":
                self.edges.append(DataEdge(kind="read", source=self.attr_node(payload, line),
                                           target=self.fid, expr=payload, lineno=line))
            else:                                  # value_attr
                base = payload
                if base in self.js_globals or base in self.unit.imports:
                    continue
                self.edges.append(DataEdge(
                    kind="read",
                    source=self.attr_value_node(base, line),
                    target=self.fid, expr=f"{base}.value", lineno=line))

    def _iter_refs(self, node: Any):
        """带上下文的引用遍历：跳过成员属性名与被调表达式，只取数据引用。"""
        t = _type(node)
        line = _line(node, self.base_line)
        if t == "Identifier":
            yield "id", node.name, line
            return
        if t == "MemberExpression" and not getattr(node, "computed", False):
            if _type(node.property) == "Identifier" and node.property.name == "value" \
                    and _type(node.object) == "Identifier":
                yield "value_attr", node.object.name, line
                return
            path = member_path(node)
            if path and path.split(".")[0] not in self.js_globals:
                yield "attr", path, line
            # Keep the existing base reference as well as the full field.
            yield from self._iter_refs(node.object)
            return
        if t in ("CallExpression", "NewExpression"):
            for arg in node.arguments:             # 实参是数据；被调表达式不是
                yield from self._iter_refs(arg)
            return
        if t == "ObjectExpression":
            for prop in node.properties:
                if _type(prop) != "Property":
                    continue
                if getattr(prop, "computed", False):
                    yield from self._iter_refs(prop.key)
                yield from self._iter_refs(prop.value)   # 简写属性 value 即引用
            return
        if t in ("FunctionExpression", "ArrowFunctionExpression", "FunctionDeclaration"):
            # A callback is another scope. Closure provenance is not inferred.
            return
        for child in _children(node):
            yield from self._iter_refs(child)

    # ---- 语句证据 ----
    def _recv(self, call: Any, target_node: str, target_name: str, lineno: int) -> None:
        callee_id, kind, _conf, raw, _note, _ext = self.resolve_call(
            call, self.unit, self.units, self.keys)
        source = callee_id if callee_id else self.call_placeholder(raw, lineno)
        self.edges.append(DataEdge(
            kind="recv", source=source, target=target_node,
            expr=f"{raw}(...) → {target_name}", lineno=lineno,
            confidence=_conf or UNRESOLVED,
            note="" if callee_id else "调用目标未知"))

    def _assign_like(self, target_desc: Optional[str], target_node: Optional[str],
                     right: Any, node_line: int, expr_text: str,
                     also_read_target: bool = False, inspection=None) -> None:
        """统一处理赋值：write 边 +（右值为调用时）recv 边 /（否则）read 边。"""
        if target_node is not None:
            self.edges.append(DataEdge(
                kind="write", source=self.fid, target=target_node,
                expr=expr_text, lineno=node_line, inspection=inspection))
        if _type(right) in ("CallExpression", "NewExpression"):
            if target_node is not None:
                self._recv(right, target_node, target_desc or "目标", node_line)
            # Read arguments, excluding callback bodies and callee expressions.
            self.read_refs(right, node_line)
        else:
            self.read_refs(right, node_line)
        if also_read_target and target_desc and target_node:
            self.edges.append(DataEdge(
                kind="read", source=target_node, target=self.fid,
                expr=target_desc, lineno=node_line))

    def _own_children(self, node: Any, function_nodes: Set[int]) -> List[Any]:
        out = []
        for child in _children(node):
            if id(child) in function_nodes or _type(child) in ("FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"):
                continue
            if _type(child) in ("ClassDeclaration", "ClassExpression"):
                continue
            out.append(child)
        return out

    def nested_writes(self, node, function_nodes):
        if id(node) in function_nodes or _type(node) in (
                "FunctionDeclaration", "ArrowFunctionExpression", "FunctionExpression", "ClassExpression"):
            return
        if _type(node) in ("AssignmentExpression", "UpdateExpression"):
            self.visit(node, function_nodes)
        else:
            for child in self._own_children(node, function_nodes):
                self.nested_writes(child, function_nodes)

    def visit(self, node: Any, function_nodes: Set[int]) -> None:
        t = _type(node)
        node_line = _line(node, self.base_line)
        if t == "BlockStatement":
            # Only propagate constants to direct expression statements in this
            # exact block. A nested block/loop can introduce shadow bindings.
            local = {}
            for statement in self._own_children(node, function_nodes):
                self.constants = local if _type(statement) == "ExpressionStatement" else {}
                self.visit(statement, function_nodes)
                if _type(statement) == "VariableDeclaration" and statement.kind == "const":
                    for decl in statement.declarations:
                        if _type(decl.id) == "Identifier" and getattr(decl, "init", None) is not None:
                            local[decl.id.name] = decl.init
            self.constants = {}
            return
        if t == "VariableDeclaration":
            for decl in node.declarations:
                name = getattr(decl.id, "name", None)
                init = getattr(decl, "init", None)
                if name and init is not None:
                    var = self.var_node(name, node_line)
                    self._assign_like(
                        name, var, init, node_line,
                        f"{name} = {_expr_repr(init)}")
                elif init is not None:               # 解构声明：不乱配，只记右值读取
                    self.read_refs(init, node_line)
                if init is not None:
                    self.nested_writes(init, function_nodes)
            return
        if t == "AssignmentExpression":
            left, right = node.left, node.right
            op = getattr(node, "operator", "=")
            lt = _type(left)
            if lt == "Identifier":
                var = self.ref_source(left.name, node_line)
                self._assign_like(
                    left.name, var, right, node_line,
                    f"{left.name} {op} {_expr_repr(right)}",
                    also_read_target=(op != "="))
            elif lt == "MemberExpression" and (path := member_path(left)):
                attr = self.attr_node(path, node_line)
                self._assign_like(path, attr, right, node_line, node._write_text,
                                  also_read_target=(op != "="),
                                  inspection=inspect_write(node, path, self))
            else:                                     # 其他左值：只记右值读取
                self.read_refs(right, node_line)
            # 计算下标/被调对象里的独立写入也要收录；不把动态键推断成字段。
            self.nested_writes(left, function_nodes)
            self.nested_writes(right, function_nodes)
            return
        if t == "UpdateExpression":
            arg = node.argument
            if _type(arg) == "Identifier":
                var = self.ref_source(arg.name, node_line)
                self.edges.append(DataEdge(
                    kind="write", source=self.fid, target=var,
                    expr=f"{arg.name}{getattr(node, 'operator', '++')}", lineno=node_line))
                self.edges.append(DataEdge(
                    kind="read", source=var, target=self.fid,
                    expr=arg.name, lineno=node_line))
            elif _type(arg) == "MemberExpression" and (path := member_path(arg)):
                attr = self.attr_node(path, node_line)
                self.edges.append(DataEdge(
                    kind="write", source=self.fid, target=attr,
                    expr=node._write_text, lineno=node_line, inspection=inspect_write(node, path, self)))
                self.edges.append(DataEdge(
                    kind="read", source=attr, target=self.fid,
                    expr=path, lineno=node_line))
            self.nested_writes(arg, function_nodes)
            return
        if t == "ReturnStatement" and node.argument is not None:
            self.return_expr(node.argument, node_line)
            self.nested_writes(node.argument, function_nodes)
            return
        for child in self._own_children(node, function_nodes):
            self.visit(child, function_nodes)

    def return_expr(self, arg: Any, lineno: int) -> None:
        self.edges.append(DataEdge(
            kind="return", source=self.fid, target=self.ret_node(lineno),
            expr=f"return {_expr_repr(arg)}", lineno=lineno,
            note="静态简化表达式，非运行时数值"))
        self.read_refs(arg, lineno)


def _children(node: Any) -> List[Any]:
    """与 js_adapter._children 相同的通用子节点枚举（独立实现避免循环导入）。"""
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


def analyze_js_dataflow(units: Dict[str, Any], keys: Set[str],
                        resolve_call: _Resolve, iter_calls: _CallIter,
                        js_globals: Set[str],
                        data_nodes: Dict[str, DataNode],
                        data_edges: List[DataEdge],
                        param_maps: Dict[int, List[Dict[str, str]]], config_root=None) -> None:
    """对全部 JS 单元做基础数据流，结果写入共享收集器（就地合并）。

    依赖由 js_adapter 注入：resolve_call / iter_calls / js_globals。
    """
    # 预建全部符号的形参节点与形参信息（跨文件 param 边端点先行存在）
    param_infos: Dict[str, Tuple[List[Optional[str]], Optional[int]]] = {}
    param_name_sets: Dict[str, Set[str]] = {}
    for key in sorted(units):
        unit = units[key]
        for sym in unit.symbols:
            fid = f"{key}::{sym.qual}"
            names, rest = _param_names(sym.node)
            param_infos[fid] = (names, rest)
            simple = {n for n in names if n}
            param_name_sets[fid] = simple
            for n in names:
                if n:
                    pn = DataNode(
                        id=f"{fid}$param:{n}", owner=fid, name=n, kind="param",
                        file=key, lineno=_line(sym.node, sym.base_line))
                    data_nodes.setdefault(pn.id, pn)

    rules = lookup_rules(units, config_root)
    # 逐符号收集 write / read / return / recv
    for key in sorted(units):
        unit = units[key]
        for sym in unit.symbols:
            fid = f"{key}::{sym.qual}"
            collector = _Collector(
                fid, key, sym.node, sym.base_line, unit,
                resolve_call, units, keys, js_globals)
            collector.rules = rules
            collector.param_names = param_name_sets.get(fid, set())
            collector.this_known = getattr(sym, "this_context", None) is not None
            body = getattr(sym.node, "body", None)
            if _type(sym.node) == "ArrowFunctionExpression" and body is not None and _type(body) != "BlockStatement":
                collector.return_expr(body, _line(body, sym.base_line))
                collector.nested_writes(body, unit.function_nodes)
            else:
                collector.visit(sym.node, unit.function_nodes)
            for node in collector.nodes.values():
                data_nodes.setdefault(node.id, node)
            data_edges.extend(collector.edges)

    # param 边 + CallEdge.param_map 回填（与调用边循环同一遍历器，保证对齐）
    for key in sorted(units):
        unit = units[key]
        for sym in unit.symbols:
            fid = f"{key}::{sym.qual}"
            caller = _Collector.__new__(_Collector)   # 轻量复用节点构造
            caller.fid = fid
            caller.file_key = key
            caller.base_line = sym.base_line
            caller.unit = unit
            caller.resolve_call = resolve_call
            caller.units = units
            caller.keys = keys
            caller.js_globals = js_globals
            caller.nodes = {}
            caller.edges = []
            caller.param_names = param_name_sets.get(fid, set())
            caller.this_known = getattr(sym, "this_context", None) is not None
            for call, _guards in iter_calls(sym.node, unit.function_nodes):
                callee_id, kind, _conf, raw, _note, _ext = resolve_call(
                    call, unit, units, keys)
                if kind != "function" or not callee_id:
                    continue
                names, rest = param_infos.get(callee_id, ([], None))
                if not names:
                    continue
                mapping: List[Dict[str, str]] = []
                extra = 0
                for i, arg in enumerate(call.arguments):
                    arg_t = _type(arg)
                    if arg_t == "SpreadElement":
                        mapping.append({"param": "*", "arg": "..." + _expr_repr(arg.argument)})
                        break  # Subsequent positions depend on an unknown length.
                    if i >= len(names) or (rest is not None and i > rest):
                        extra += 1
                        continue
                    pname = names[i]
                    if pname is None or (rest is not None and i == rest):
                        continue                      # 解构/rest 位置：保留未知
                    mapping.append({"param": pname, "arg": _expr_repr(arg)})
                    if arg_t in ("Identifier", "MemberExpression") and (path := member_path(arg)):
                        line = _line(call, sym.base_line)
                        src = caller.ref_source(path, line) if arg_t == "Identifier" else caller.attr_node(path, line)
                        node = caller.nodes[src]        # ref_source 已确保节点存在
                        data_nodes.setdefault(node.id, node)
                        target_id = f"{callee_id}$param:{pname}"
                        if target_id in data_nodes:
                            data_edges.append(DataEdge(
                                kind="param", source=src, target=target_id,
                                expr=f"{path} → {pname}",
                                lineno=_line(call, sym.base_line),
                                confidence=_conf or UNRESOLVED))
                if extra:
                    mapping.append({"param": "*", "arg": f"…{extra} 个未映射"})
                if mapping:
                    param_maps[id(call)] = mapping
