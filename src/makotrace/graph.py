"""展示层 payload 组装：把调用图结果变成「人类 HTML 图」与「Agent JSON」共用的同一份数据。

对应 Notion「Python 内部节点/边模型 → JSON；同源输出人类图和 Agent 数据」，
以及 Week 3 的变更编码：新增绿 / 修改黄 / 删除红，删除节点与删除边保留对照。

Diff 模式说明：
- 节点状态复用 Week 1 的函数级 Diff（指纹比对），unchanged / added / modified / removed
- 边按 (caller, target_raw, lineno) 匹配：added / removed / unchanged
- unresolved 边的目标聚合为 ghost 节点（按 target_raw），Diff 模式下 ghost 状态取其边的最重状态
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .fdiff import diff_functions
from .edge_io import attach_edge_io
from .annotations import attach_annotations
from .model import CallGraphResult, FunctionInfo


def _node_status_map(old_nodes: List[FunctionInfo], new_nodes: List[FunctionInfo]) -> Dict[str, str]:
    status: Dict[str, str] = {}
    d = diff_functions(old_nodes, new_nodes)
    for c in d.added:
        status[c.symbol_id] = "added"
    for c in d.modified:
        status[c.symbol_id] = "modified"
    for c in d.removed:
        status[c.symbol_id] = "removed"
    for f in new_nodes:
        status.setdefault(f.symbol_id, "unchanged")
    return status


def _edge_key(caller_id: str, target_raw: str, lineno: int) -> Tuple[str, str, int]:
    return (caller_id, target_raw, lineno)


def _node_dict(f: FunctionInfo, status: Optional[str]) -> Dict[str, Any]:
    if f.class_name:
        kind = "method"
    elif f.is_async:
        kind = "async"
    else:
        kind = "function"
    return {
        "id": f.symbol_id,
        "label": f.symbol_id.split("::", 1)[1],
        "kind": kind,
        "params": list(f.params),
        "control": dict(f.control),
        "doc": f.doc_summary,
        "file": f.file,
        "lineno": f.lineno,
        "end_lineno": f.end_lineno,
        "status": status,
    }


def _source_files(result: CallGraphResult) -> Dict[str, str]:
    """Embed each referenced source once; missing snapshots stay explicitly unavailable.

    Only read files within the analysis root (including symlink resolution). This
    is shared by HTML and graph --json rather than a renderer-side file lookup.
    """
    sources: Dict[str, str] = {}
    try:
        root = Path(result.root).resolve()
        base = root.parent if root.is_file() else root
        for name in sorted({f.file for f in result.nodes}):
            candidate = (base / name).resolve()
            try:
                candidate.relative_to(base)
            except ValueError:
                continue
            try:
                sources[name] = candidate.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                pass
    except OSError:
        pass
    return sources


def build_payload(result: CallGraphResult, old_result: Optional[CallGraphResult] = None) -> Dict[str, Any]:
    """组装可视化 / JSON 共用的 payload。传入 old_result 即进入 Diff 模式。"""
    diff_mode = old_result is not None
    node_status = _node_status_map(old_result.nodes, result.nodes) if diff_mode else {}

    def status_for(symbol_id: str) -> Optional[str]:
        if not diff_mode:
            return None
        return node_status.get(symbol_id, "unchanged")

    nodes = [_node_dict(f, status_for(f.symbol_id)) for f in result.nodes]

    # 旧版本中已被删除的节点保留（红色），与新增/修改统一参与展示
    if diff_mode:
        new_ids = {f.symbol_id for f in result.nodes}
        for f in old_result.nodes:
            if f.symbol_id not in new_ids:
                nodes.append(_node_dict(f, "removed"))

    old_edges: Dict[Tuple[str, str, int], Any] = {}
    if diff_mode:
        for e in old_result.edges:
            old_edges[_edge_key(e.caller_id, e.target_raw, e.lineno)] = e

    edges: List[Dict[str, Any]] = []
    seen_new = set()
    for e in result.edges:
        key = _edge_key(e.caller_id, e.target_raw, e.lineno)
        seen_new.add(key)
        status = ("unchanged" if key in old_edges else "added") if diff_mode else None
        edges.append({
            "source": e.caller_id,
            "target": e.callee_id,
            "target_raw": e.target_raw,
            "confidence": e.confidence,
            "target_kind": e.target_kind,
            "args": list(e.args),
            "param_map": getattr(e, "param_map", None),
            "lineno": e.lineno,
            "note": e.note,
            "conditional": bool(getattr(e, "conditional", False)),
            "condition": getattr(e, "condition", ""),
            "guards": list(getattr(e, "guards", []) or []),
            "external": bool(getattr(e, "external", False)),
            "status": status,
        })
    if diff_mode:
        for key, e in old_edges.items():
            if key not in seen_new:
                edges.append({
                    "source": e.caller_id,
                    "target": e.callee_id,
                    "target_raw": e.target_raw,
                    "confidence": e.confidence,
                    "target_kind": e.target_kind,
                    "args": list(e.args),
                    "param_map": getattr(e, "param_map", None),
                    "lineno": e.lineno,
                    "note": e.note,
                    "conditional": bool(getattr(e, "conditional", False)),
                    "condition": getattr(e, "condition", ""),
                    "guards": list(getattr(e, "guards", []) or []),
                    "external": bool(getattr(e, "external", False)),
                    "status": "removed",
                })

    # unresolved 边聚合出 ghost 节点（虚线灰、默认隐藏，可开关）
    ghosts: Dict[str, Dict[str, Any]] = {}
    ghost_external: Dict[str, List[bool]] = {}
    for e in edges:
        if e["target"] is None:
            gid = "ghost:" + e["target_raw"]
            if gid not in ghosts:
                ghosts[gid] = {"id": gid, "label": e["target_raw"], "kind": "ghost",
                               "count": 0, "status": None}
                ghost_external[gid] = []
            ghosts[gid]["count"] += 1
            ghost_external[gid].append(bool(e.get("external")))
            if diff_mode and e["status"] in ("added", "removed"):
                ghosts[gid]["status"] = e["status"]
            e["target"] = gid
    for gid, flags in ghost_external.items():
        ghosts[gid]["external"] = all(flags)

    # 构造调用的目标是类符号，不在函数节点表里：为被引用的类补建 class 节点，
    # 否则边会指向不存在的节点（Cytoscape 会丢弃该边）
    node_ids = {n["id"] for n in nodes}
    for e in edges:
        if e["target_kind"] == "class" and e["target"] and e["target"] not in node_ids:
            cid = e["target"]
            file_key = cid.split("::", 1)[0]
            nodes.append({
                "id": cid,
                "label": cid.split("::", 1)[1].rsplit(".", 1)[-1],
                "kind": "class",
                "params": [],
                "control": {},
                "doc": None,
                "file": file_key,
                "lineno": 0,
                "status": status_for(cid),
            })
            node_ids.add(cid)

    # 数据流：数据节点 + 数据边（Week 2 后半）
    def owner_status(owner: str) -> Optional[str]:
        if not diff_mode:
            return None
        return node_status.get(owner, "unchanged")

    def data_node_dict(d, status: Optional[str]) -> Dict[str, Any]:
        return {
            "id": d.id,
            "label": "return" if d.kind == "ret" else d.name,
            "kind": d.kind,                     # param / var / attr / ret
            "owner": d.owner,
            "note": d.note,
            "file": d.file,
            "lineno": d.lineno,
            "status": status,
        }

    data_nodes = [data_node_dict(d, owner_status(d.owner)) for d in result.data_nodes]
    if diff_mode:
        # 与删除的函数节点一致：旧版本的数据节点也保留，供 removed 数据边引用
        new_data_ids = {d["id"] for d in data_nodes}
        for d in old_result.data_nodes:
            if d.id not in new_data_ids:
                data_nodes.append(data_node_dict(d, "removed"))

    def dedge_key(e) -> tuple:
        return (e.kind, e.source, e.target, e.expr, e.lineno, repr(e.inspection))

    old_dedges = {}
    if diff_mode:
        for e in old_result.data_edges:
            old_dedges[dedge_key(e)] = e

    data_edges = []
    seen_d = set()
    for e in result.data_edges:
        key = dedge_key(e)
        seen_d.add(key)
        data_edges.append({
            "dkind": e.kind,                # write / read / return / recv / param
            **({"inspection": e.inspection} if e.inspection else {}),
            "source": e.source,
            "target": e.target,
            "expr": e.expr,
            "lineno": e.lineno,
            "confidence": e.confidence,
            "note": e.note,
            "status": ("unchanged" if key in old_dedges else "added") if diff_mode else None,
        })
    if diff_mode:
        for key, e in old_dedges.items():
            if key not in seen_d:
                data_edges.append({
                    "dkind": e.kind, "source": e.source, "target": e.target,
                    **({"inspection": e.inspection} if e.inspection else {}),
                    "expr": e.expr, "lineno": e.lineno,
                    "confidence": e.confidence, "note": e.note, "status": "removed",
                })

    # 数据边端点兜底：旧结果/未解析调用可能留下没有 DataNode 的端点。
    # Cytoscape 遇到不存在的 source/target 会抛错并中断整页初始化，必须补齐。
    known_ids = set(node_ids) | {node["id"] for node in data_nodes}
    stubs: Dict[str, Dict[str, Any]] = {}
    for de in data_edges:
        for endpoint in (de["source"], de["target"]):
            if endpoint in known_ids or endpoint in stubs:
                continue
            other = de["target"] if endpoint == de["source"] else de["source"]
            file_key = endpoint.split("::", 1)[0] if "::" in endpoint else (
                other.split("::", 1)[0] if "::" in other else "")
            label = endpoint[5:] if endpoint.startswith("call:") else endpoint.rsplit("$", 1)[-1]
            stub = {
                "id": endpoint,
                "label": label or endpoint,
                "kind": "var",
                "owner": "",
                "note": "数据端点占位（数据流分析未生成该节点）",
                "file": file_key,
                "lineno": de["lineno"],
                "status": (de.get("status") if diff_mode else None),
            }
            stubs[endpoint] = stub
            data_nodes.append(stub)
            known_ids.add(endpoint)

    for i, e in enumerate(edges):
        e["id"] = f"e{i}"
    for i, de in enumerate(data_edges):
        de["id"] = f"d{i}"

    meta: Dict[str, Any] = {
        "root": result.root,
        "mode": "diff" if diff_mode else "single",
        "old_root": old_result.root if diff_mode else None,
        "files": result.files_scanned,
        "summary": {
            "nodes": len(result.nodes),
            "edges": len(result.edges),
            "confidence": result.summary,
            "conditional": sum(1 for e in result.edges if getattr(e, "conditional", False)),
            "data": result.data_summary,
        },
    }
    return attach_annotations(attach_edge_io({
        "meta": meta,
        "nodes": nodes,
        "ghosts": list(ghosts.values()),
        "edges": edges,
        "data_nodes": data_nodes,
        "data_edges": data_edges,
        "errors": list(result.errors),
        "sources": {"new": _source_files(result),
                    "old": _source_files(old_result) if old_result else {}},
    }))


def focus_payload(payload: Dict[str, Any], symbol: str, hops: int = 2) -> Dict[str, Any]:
    """只保留 symbol 及其上游调用者的子图，供 `graph --impact` 渲染。

    不做新的分析，只裁剪已有 payload（节点/ghost/边/数据节点/源码），
    这样大仓库也能得到一张“只画受影响部分”的小图。找不到符号抛 KeyError。
    """
    from collections import deque

    nodes = payload.get("nodes", [])
    by_id = {n["id"]: n for n in nodes}
    if symbol not in by_id:
        raise KeyError(symbol)
    edges = payload.get("edges", [])
    incoming: Dict[str, List[Dict[str, Any]]] = {}
    for edge in edges:
        if edge.get("target") and edge.get("source"):
            incoming.setdefault(edge["target"], []).append(edge)

    distance = {symbol: 0}
    queue = deque([symbol])
    while queue:
        current = queue.popleft()
        if distance[current] >= hops:
            continue
        for edge in incoming.get(current, []):
            caller = edge["source"]
            if caller in by_id and caller not in distance:
                distance[caller] = distance[current] + 1
                queue.append(caller)

    keep = set(distance)
    kept_nodes = [dict(n, distance=distance[n["id"]]) for n in nodes if n["id"] in keep]
    kept_edges = [e for e in edges if e.get("source") in keep and e.get("target") in keep]
    ghost_ids = {e["target"] for e in kept_edges if str(e.get("target", "")).startswith("ghost:")}
    kept_ghosts = [g for g in payload.get("ghosts", []) if g.get("id") in ghost_ids]
    kept_data_nodes = [d for d in payload.get("data_nodes", []) if d.get("owner") in keep]
    data_ids = {d["id"] for d in kept_data_nodes}
    kept_data_edges = [d for d in payload.get("data_edges", [])
                       if d.get("source") in keep or d.get("target") in keep
                       or d.get("source") in data_ids or d.get("target") in data_ids]
    used_files = {n.get("file") for n in kept_nodes if n.get("file")}
    sources = {version: {name: text for name, text in files.items() if name in used_files}
               for version, files in (payload.get("sources") or {}).items()}

    focused = dict(payload)
    focused.update({
        "nodes": kept_nodes,
        "ghosts": kept_ghosts,
        "edges": kept_edges,
        "data_nodes": kept_data_nodes,
        "data_edges": kept_data_edges,
        "sources": sources,
        "meta": dict(payload.get("meta", {}), focus={
            "symbol": symbol, "hops": hops,
            "nodes": len(kept_nodes), "edges": len(kept_edges),
        }),
    })
    return focused
