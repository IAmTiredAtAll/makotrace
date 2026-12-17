"""核心数据模型：符号、扫描结果、变更记录、调用图。

与 Notion 计划的对应：
- FunctionInfo        Week 1「提取函数、类、方法、参数及主要控制结构」
- fingerprint 字段    Week 1「符号 ID 与结构指纹」（注释/空白/docstring 不影响指纹）
- ChangeRecord        Week 1「识别函数新增、修改、删除」（重命名按删旧增新处理）
- CallEdge            Week 2「识别直接函数调用，标记无法确认的目标」
- CallGraphResult     Week 2「统一输出函数节点与调用边的 JSON」
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

# Week 2 起使用的关系可信度；Week 1 的函数 diff 全部为 resolved（同一 symbol_id 直接比对）
RESOLVED = "resolved"
POSSIBLE = "possible"
UNRESOLVED = "unresolved"


@dataclass
class FunctionInfo:
    """一个函数/方法符号的静态信息。"""

    symbol_id: str                 # 例："app.py::UserService.add_user"
    name: str                      # 例："add_user"
    file: str                      # 相对根目录的文件路径（posix 风格）
    class_name: Optional[str]      # 方法所属类限定名；顶层函数为 None
    params: List[str]              # 参数的简化表示，含 "*" / "**" / "=默认值"
    lineno: int
    end_lineno: int
    control: Dict[str, int]        # 主要控制结构计数，例：{"if": 2, "return": 1}
    fingerprint: str               # AST 结构指纹（sha256）；注释/空白/docstring 变化不改变
    doc_summary: Optional[str] = None   # docstring 首行（仅展示用，不参与指纹）
    is_async: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ScanResult:
    """对某个根目录/文件的一次完整扫描。"""

    root: str
    files_scanned: int
    functions: List[FunctionInfo]
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "root": self.root,
            "files_scanned": self.files_scanned,
            "function_count": len(self.functions),
            "errors": list(self.errors),
            "functions": [f.to_dict() for f in self.functions],
        }


@dataclass
class ChangeRecord:
    """一条函数级变更。status ∈ {"added", "removed", "modified"}。"""

    symbol_id: str
    status: str
    file: str
    name: str
    detail: str = ""               # 人类可读的原因说明

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DiffResult:
    """两个版本扫描结果的函数级对比。"""

    old_root: str = ""
    new_root: str = ""
    added: List[ChangeRecord] = field(default_factory=list)
    removed: List[ChangeRecord] = field(default_factory=list)
    modified: List[ChangeRecord] = field(default_factory=list)
    unchanged_count: int = 0

    @property
    def all_changes(self) -> List[ChangeRecord]:
        return self.added + self.removed + self.modified

    def to_dict(self) -> Dict[str, Any]:
        return {
            "old_root": self.old_root,
            "new_root": self.new_root,
            "summary": {
                "added": len(self.added),
                "modified": len(self.modified),
                "removed": len(self.removed),
                "unchanged": self.unchanged_count,
            },
            "changes": [c.to_dict() for c in self.all_changes],
        }


@dataclass
class CallEdge:
    """一条函数调用边（Week 2）。confidence ∈ {resolved, possible, unresolved}。"""

    caller_id: str
    callee_id: Optional[str]        # 无法解析到具体符号时为 None
    target_raw: str                 # 源码中写下的调用目标原文，如 "users.load_users"
    confidence: str
    target_kind: str = "function"   # function / class（构造调用）/ other
    args: List[str] = field(default_factory=list)   # 实参表达式
    lineno: int = 0                 # 调用发生的行号
    note: str = ""                  # 解析/可信度说明
    # 实参 → 形参映射（可解析部分）：[{"param": 形参名, "arg": 实参表达式}]
    param_map: Optional[List[Dict[str, str]]] = None
    # 「有条件执行」与「目标可信度」分开表达；True 表示识别到受支持的短路守卫。
    # 注意：False 只表示“未识别到已支持的条件”，不代表该调用必定执行
    # （if 提前 return、异常路径等控制流尚未建模，见 docs/MODERN_JS.md）。
    conditional: bool = False
    condition: str = ""             # 已识别守卫的可读说明；conditional 为 False 时为空
    # Round 2：结构化守卫列表，每项 {kind, expr, branch, lineno, text}。
    # kind ∈ {if, ternary, loop, optional_chain, logical}；branch 为 positive/negative。
    # conditional / condition 由本列表派生（兼容旧字段）。Python 侧暂不产出。
    guards: Optional[List[Dict[str, Any]]] = None
    # V-1 修复：区分「已知外部特征」与「真·未知目标」。external=True 不改变
    # confidence（仍为 unresolved），只显式声明该调用落在项目之外
    # （外部模块导入 / 平台 API / 对象来源未知但方法名命中常见标准库清单）。
    external: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DataNode:
    """数据节点（Week 2 数据流）：参数 / 局部变量 / 对象属性 / 返回值。"""

    id: str                 # 例："app.py::main$var:x"、"report.py::Report$attr:rows"
    owner: str              # 所属函数 symbol_id；对象属性为类限定名
    name: str               # "x" / "rows" / "return"
    kind: str               # param / var / attr / ret
    file: str
    lineno: int = 0
    note: str = ""          # 如 "self.rows" 的来源说明

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DataEdge:
    """数据边（Week 2 数据流）。

    kind ∈ {write(赋值), read(读取), return(返回), recv(接收返回值), param(传参)}。
    source/target 为函数节点或数据节点的 id；表达式记在 expr。
    """

    kind: str
    source: str
    target: str
    expr: str
    lineno: int = 0
    confidence: str = RESOLVED
    note: str = ""
    inspection: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        row = asdict(self)
        if self.inspection is None:
            del row["inspection"]
        return row


@dataclass
class CallGraphResult:
    """一次调用图分析：函数节点 + 调用边 + 数据节点/边（含可信度）。"""

    root: str = ""
    files_scanned: int = 0
    nodes: List[FunctionInfo] = field(default_factory=list)
    edges: List[CallEdge] = field(default_factory=list)
    data_nodes: List[DataNode] = field(default_factory=list)
    data_edges: List[DataEdge] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def summary(self) -> Dict[str, int]:
        counts: Dict[str, int] = {"resolved": 0, "possible": 0, "unresolved": 0}
        for e in self.edges:
            counts[e.confidence] = counts.get(e.confidence, 0) + 1
        counts["external"] = sum(1 for e in self.edges if e.external)
        return counts

    @property
    def data_summary(self) -> Dict[str, int]:
        counts: Dict[str, int] = {"data_nodes": len(self.data_nodes),
                                  "write": 0, "read": 0, "return": 0, "recv": 0, "param": 0}
        for e in self.data_edges:
            counts[e.kind] = counts.get(e.kind, 0) + 1
        return counts

    def to_dict(self) -> Dict[str, Any]:
        return {
            "root": self.root,
            "files_scanned": self.files_scanned,
            "node_count": len(self.nodes),
            "edge_count": len(self.edges),
            "summary": self.summary,
            "data_summary": self.data_summary,
            "errors": list(self.errors),
            "nodes": [f.to_dict() for f in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "data_nodes": [n.to_dict() for n in self.data_nodes],
            "data_edges": [e.to_dict() for e in self.data_edges],
        }
