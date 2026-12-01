"""基础数据流分析（Week 2 后半）。

对应 Notion Week 2 第 3、4 项：
- 简单变量赋值（x = expr）、显式对象属性读写（self.attr）
- 直接返回（return expr）与简单返回值接收（x = f(...)）
- 调用边携带实参 → 形参映射；实参为简单变量时补 param 传参边
- 变量类型追踪：x = ClassName(...) 后，x.m(...) 的调用目标可标为 possible

诚实边界（MVP）：
- 只追踪函数自身作用域的简单赋值；分支/循环中的重赋值不合并（记录为多条 write）
- 属性读写仅覆盖 self.*（其他对象来源在类型追踪命中时也只升级调用，不展开属性）
- read 边只记录赋值右值与 return 表达式中的引用，不扫全函数表达式
- 表达式以字符串形式记录，不做求值
"""

from __future__ import annotations

import ast
from typing import Callable, Dict, List, Optional, Tuple

from .model import POSSIBLE, RESOLVED, UNRESOLVED, DataEdge, DataNode

_SKIP_DEF_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return "<expr>"


def param_names(node: ast.AST) -> List[str]:
    """函数定义的形参名（含 *args/**kwargs；不含 self 剥离，由调用方决定）。"""
    args = node.args
    names = [a.arg for a in list(getattr(args, "posonlyargs", [])) + list(args.args)]
    if args.vararg is not None:
        names.append(args.vararg.arg)
    names += [a.arg for a in args.kwonlyargs]
    if args.kwarg is not None:
        names.append(args.kwarg.arg)
    return names


class _Collector:
    """单个函数的数据节点/边收集器。"""

    def __init__(self, func_id: str, class_name: Optional[str], file_key: str,
                 resolve: Callable[[ast.Call], Tuple[Optional[str], str, str, str, str]],
                 var_types: Dict[str, Tuple[str, int]],
                 param_names_set: Optional[set] = None):
        self.func_id = func_id
        self.class_name = class_name
        self.file_key = file_key
        self.resolve = resolve
        self.var_types = var_types
        self.param_names_set = param_names_set or set()
        self.nodes: Dict[str, DataNode] = {}
        self.edges: List[DataEdge] = []

    # ---- 节点 ----
    def _local(self, name: str, kind: str, lineno: int, note: str = "") -> str:
        node_id = f"{self.func_id}${kind}:{name}"
        if node_id not in self.nodes:
            self.nodes[node_id] = DataNode(
                id=node_id, owner=self.func_id, name=name, kind=kind,
                file=self.file_key, lineno=lineno, note=note)
        return node_id

    def param_node(self, name: str, lineno: int) -> str:
        return self._local(name, "param", lineno)

    def var_node(self, name: str, lineno: int) -> str:
        return self._local(name, "var", lineno)

    def ret_node(self, lineno: int) -> str:
        return self._local("return", "ret", lineno)

    def call_node(self, raw: str, lineno: int) -> str:
        """未解析调用结果的占位数据节点，保证 recv 边两端都有真实节点。"""
        node_id = f"{self.func_id}$call:{raw}"
        if node_id not in self.nodes:
            self.nodes[node_id] = DataNode(
                id=node_id, owner=self.func_id, name=raw, kind="var",
                file=self.file_key, lineno=lineno, note="未解析调用结果")
        return node_id

    def attr_node(self, attr: str, lineno: int) -> Optional[str]:
        if self.class_name is None:
            return None
        node_id = f"{self.file_key}::{self.class_name}$attr:{attr}"
        if node_id not in self.nodes:
            self.nodes[node_id] = DataNode(
                id=node_id, owner=f"{self.file_key}::{self.class_name}",
                name=attr, kind="attr", file=self.file_key, lineno=lineno,
                note=f"self.{attr}")
        return node_id

    # ---- 右值引用读取 ----
    def _read_refs(self, expr: ast.expr, lineno: int) -> None:
        for node in ast.walk(expr):
            if isinstance(node, ast.Name):
                if node.id in self.param_names_set:
                    src = self.param_node(node.id, lineno)
                else:
                    src = self.var_node(node.id, lineno)
                self.edges.append(DataEdge(
                    kind="read", source=src,
                    target=self.func_id, expr=node.id, lineno=lineno))
            elif (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                  and node.value.id == "self"):
                attr = self.attr_node(node.attr, lineno)
                if attr is not None:
                    self.edges.append(DataEdge(
                        kind="read", source=attr, target=self.func_id,
                        expr=f"self.{node.attr}", lineno=lineno))

    # ---- 语句 ----
    def visit(self, node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _SKIP_DEF_TYPES):
                continue
            if isinstance(child, ast.Assign):
                self._assign(child.targets, child.value, child.lineno)
            elif isinstance(child, ast.AnnAssign) and child.value is not None:
                self._assign([child.target], child.value, child.lineno)
            elif isinstance(child, ast.AugAssign):
                self._aug_assign(child)
            elif isinstance(child, ast.Return) and child.value is not None:
                self._return(child.value, child.lineno)
            self.visit(child)

    def _assign(self, targets: List[ast.expr], value: ast.expr, lineno: int) -> None:
        expr = _unparse(value)
        for target in targets:
            if isinstance(target, ast.Name):
                var = self.var_node(target.id, lineno)
                self.edges.append(DataEdge(
                    kind="write", source=self.func_id, target=var,
                    expr=f"{target.id} = {expr}", lineno=lineno))
                # 返回值接收：x = f(...)
                if isinstance(value, ast.Call):
                    self._recv(value, var, target.id, lineno)
                else:
                    self._read_refs(value, lineno)
            elif (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                  and target.value.id == "self"):
                attr = self.attr_node(target.attr, lineno)
                if attr is not None:
                    self.edges.append(DataEdge(
                        kind="write", source=self.func_id, target=attr,
                        expr=f"self.{target.attr} = {expr}", lineno=lineno))
                    if not isinstance(value, ast.Call):
                        self._read_refs(value, lineno)

    def _aug_assign(self, node: ast.AugAssign) -> None:
        if isinstance(node.target, ast.Name):
            var = self.var_node(node.target.id, node.lineno)
            op = type(node.op).__name__
            self.edges.append(DataEdge(
                kind="write", source=self.func_id, target=var,
                expr=f"{node.target.id} {op}= {_unparse(node.value)}",
                lineno=node.lineno))
            self._read_refs(node.value, node.lineno)

    def _return(self, value: ast.expr, lineno: int) -> None:
        ret = self.ret_node(lineno)
        self.edges.append(DataEdge(
            kind="return", source=self.func_id, target=ret,
            expr=f"return {_unparse(value)}", lineno=lineno))
        if not isinstance(value, ast.Call):
            self._read_refs(value, lineno)

    def _recv(self, call: ast.Call, var: str, var_name: str, lineno: int) -> None:
        callee_id, kind, confidence, raw, note, _external = self.resolve(call)
        source = callee_id if callee_id else self.call_node(raw, lineno)
        self.edges.append(DataEdge(
            kind="recv", source=source, target=var,
            expr=f"{raw}(...) → {var_name}", lineno=lineno,
            confidence=(confidence or UNRESOLVED),
            note=note))


def collect_var_types(
    func_node: ast.AST,
    class_name: Optional[str],
    resolve: Callable[[ast.Call], Tuple[Optional[str], str, str, str, str]],
) -> Dict[str, Tuple[str, int]]:
    """简单类型追踪：x = ClassName(...) → {x: (类 symbol_id, 行号)}。"""
    types: Dict[str, Tuple[str, int]] = {}

    def walk(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _SKIP_DEF_TYPES):
                continue
            if (isinstance(child, ast.Assign) and len(child.targets) == 1
                    and isinstance(child.targets[0], ast.Name)
                    and isinstance(child.value, ast.Call)):
                callee_id, kind, _conf, _raw, _note, _ext = resolve(child.value)
                if kind == "class" and callee_id:
                    types[child.targets[0].id] = (callee_id, child.lineno)
            walk(child)

    walk(func_node)
    return types


def typed_method_target(
    base_name: str, attr: str, var_types: Dict[str, Tuple[str, int]],
    methods_by_class: Dict[str, Dict[str, str]],
) -> Optional[Tuple[str, str]]:
    """x = ClassName(...) 后的 x.m(...)：返回 (方法 symbol_id, 说明) 或 None。

    methods_by_class 以类 symbol_id（file::Class）为键，跨文件统一。
    """
    hit = var_types.get(base_name)
    if hit is None:
        return None
    class_id, lineno = hit
    method = methods_by_class.get(class_id, {}).get(attr)
    if method is None:
        return None
    note = f"{base_name} 由 {class_id.split('::', 1)[1]} 构造（L{lineno}），指向其方法（未运行验证）"
    return method, note


def analyze_function(
    func_id: str,
    class_name: Optional[str],
    file_key: str,
    func_node: ast.AST,
    resolve: Callable[[ast.Call], Tuple[Optional[str], str, str, str, str]],
) -> _Collector:
    names = param_names(func_node)
    if class_name is not None and names and names[0] == "self":
        names = names[1:]
    collector = _Collector(func_id, class_name, file_key, resolve, {}, set(names))
    for name in names:
        collector.param_node(name, func_node.lineno)
    collector.visit(func_node)
    return collector


POSSIBLE_NOTE = POSSIBLE  # 供调用方复用语义
