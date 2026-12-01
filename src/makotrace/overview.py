"""Offline, bounded natural-language views over the existing call graph."""
from __future__ import annotations

from collections import defaultdict, deque
import hashlib
from pathlib import PurePosixPath

from .overview_labels import describe
from .overview_conditions import python_guards


SCHEMA = "makotrace.overview.v1"


def _guard_text(guard):
    expr = str(guard.get("expr") or guard.get("text") or "")
    if guard.get("branch") in ("negative", "false", "falsy", "else"):
        return "not (" + expr + ")"
    return expr


def _components(ids, outgoing):
    """Iterative Kosaraju; large call chains do not consume Python recursion."""
    seen, order = set(), []
    reverse = defaultdict(set)
    for source, targets in outgoing.items():
        for target in targets:
            reverse[target].add(source)
    for start in sorted(ids):
        if start in seen:
            continue
        stack = [(start, False)]
        while stack:
            node, exiting = stack.pop()
            if exiting:
                order.append(node)
            elif node not in seen:
                seen.add(node)
                stack.append((node, True))
                stack.extend((child, False) for child in sorted(outgoing[node], reverse=True) if child not in seen)
    seen, components = set(), []
    for start in reversed(order):
        if start in seen:
            continue
        members, stack = [], [start]
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            members.append(node)
            stack.extend(sorted(reverse[node] - seen, reverse=True))
        components.append(sorted(members))
    return components


def build_overview(payload):
    """Condense cycles, then merge unconditional linear segments.

    Shared targets, conditional boundaries and uncertain calls prevent a merge.
    Every original symbol remains in exactly one group. No name-based deduping.
    """
    by_id = {n["id"]: n for n in payload.get("nodes", []) if n.get("status") != "removed"
             and n.get("kind") in ("function", "method", "async", "class")}
    outgoing = {key: set() for key in by_id}
    calls = [e for e in payload.get("edges", []) if e.get("status") != "removed" and e.get("source") in by_id and not e.get("dkind")]
    recovered = python_guards(payload)
    calls = [dict(e, conditional=True, guards=recovered[e["source"], e.get("lineno")])
             if not e.get("guards") and "lambda" not in str(e.get("note") or "").lower()
             and (e["source"], e.get("lineno")) in recovered else e for e in calls]
    certain, unknown = [], defaultdict(list)
    for edge in calls:
        if edge.get("confidence") == "resolved" and edge.get("target") in by_id:
            outgoing[edge["source"]].add(edge["target"])
            certain.append(edge)
        else:
            unknown[edge["source"]].append(edge)
    components = _components(by_id, outgoing)
    component_of = {member: i for i, members in enumerate(components) for member in members}
    cyclic = {i for i, members in enumerate(components) if len(members) > 1 or members[0] in outgoing[members[0]]}
    co, ci, boundary = defaultdict(set), defaultdict(set), defaultdict(list)
    for edge in certain:
        a, b = component_of[edge["source"]], component_of[edge["target"]]
        if a != b:
            co[a].add(b)
            ci[b].add(a)
            boundary[a, b].append(edge)
    consumed, blocks = set(), []

    def next_component(a):
        if a in cyclic or len(co[a]) != 1 or any(unknown[m] for m in components[a]):
            return None
        b = next(iter(co[a]))
        if b in cyclic or len(ci[b]) != 1:
            return None
        if any(e.get("conditional") or e.get("guards") for e in boundary[a, b]):
            return None
        return b

    predecessors = {next_component(a): a for a in range(len(components)) if next_component(a) is not None}
    starts = sorted(range(len(components)), key=lambda i: components[i][0])
    for start in starts:
        if start in consumed or start in predecessors:
            continue
        chain, current = [], start
        while current is not None and current not in consumed:
            consumed.add(current)
            chain.append(current)
            current = next_component(current)
        blocks.append(chain)
    for i in starts:
        if i not in consumed:
            blocks.append([i])
    groups, group_of = {}, {}
    for block in blocks:
        members = [member for i in block for member in components[i]]
        key = "g" + hashlib.sha256("\0".join(members).encode("utf-8")).hexdigest()[:16]
        for member in members:
            group_of[member] = key
        labels, origins = {}, {}
        for lang in ("zh", "en"):
            label, origin = describe(by_id[members[0]], lang)
            if any(i in cyclic for i in block):
                label = ("循环调用：" if lang == "zh" else "Cyclic calls: ") + label
            elif len(members) > 1:
                label += ("等 %d 项操作" % len(members) if lang == "zh" else " and %d related operations" % (len(members) - 1))
            labels[lang], origins[lang] = label, origin
        groups[key] = {"id": key, "labels": labels, "label_sources": origins, "members": members,
                       "kind": "cycle" if any(i in cyclic for i in block) else "chain" if len(members) > 1 else "operation",
                       "children": [], "uncertain": [], "internal_conditions": []}
    grouped_edges, incoming = defaultdict(list), defaultdict(set)
    for edge in certain:
        a, b = group_of[edge["source"]], group_of[edge["target"]]
        if a != b:
            grouped_edges[a, b].append(edge)
            incoming[b].add(a)
        elif edge.get("conditional") or edge.get("guards"):
            groups[a]["internal_conditions"].append({"source": edge["source"], "target": edge["target"],
                "guards": edge.get("guards") or [], "condition": edge.get("condition") or "", "lineno": edge.get("lineno")})
    for (a, b), edges in sorted(grouped_edges.items()):
        guards = list(dict.fromkeys(text for e in edges for text in
            ([_guard_text(g) for g in e.get("guards", []) if g.get("expr") or g.get("text")]
             or ([str(e["condition"])] if e.get("condition") else []))))
        conditional = sum(bool(e.get("conditional") or e.get("guards")) for e in edges)
        groups[a]["children"].append({"target": b, "relation": "calls", "conditional": conditional,
                                        "calls": len(edges), "guards": guards,
                                        "evidence": [e.get("id") for e in edges if e.get("id")]})
    for member, edges in unknown.items():
        groups[group_of[member]]["uncertain"].extend({"source": member, "target": e.get("target_raw") or e.get("target"),
            "confidence": e.get("confidence"), "external": bool(e.get("external")), "lineno": e.get("lineno"),
            "conditional": bool(e.get("conditional") or e.get("guards")), "guards": e.get("guards") or []} for e in edges)
    roots = [key for key in groups if not incoming[key]]
    # Rank roots by downstream depth; this score is used only for display order.
    degree = {key: len(incoming[key]) for key in groups}
    queue, topological = deque(sorted(roots)), []
    while queue:
        key = queue.popleft()
        topological.append(key)
        for link in groups[key]["children"]:
            degree[link["target"]] -= 1
            if degree[link["target"]] == 0:
                queue.append(link["target"])
    depth = {}
    for key in reversed(topological):
        depth[key] = 1 + max((depth[e["target"]] for e in groups[key]["children"]), default=0)
    roots.sort(key=lambda key: (-depth[key], -len(groups[key]["members"]), groups[key]["members"][0]))
    for group in groups.values():
        group["children"].sort(key=lambda e: (-depth[e["target"]], groups[e["target"]]["members"][0]))
    buckets, sections, entries = defaultdict(list), {}, []
    for key in roots:
        buckets[str(by_id[groups[key]["members"][0]].get("file") or "")].append(key)
    emitted = set()
    for key in roots:
        file = str(by_id[groups[key]["members"][0]].get("file") or "")
        if len(buckets[file]) == 1 or not file:
            entries.append({"target": key, "relation": "contains"})
        elif file not in emitted:
            emitted.add(file)
            section = "s" + hashlib.sha256(file.encode("utf-8")).hexdigest()[:16]
            label, _ = describe({"id": file, "label": PurePosixPath(file).stem}, "zh")
            label = label.removesuffix("相关内容")
            if label.startswith("处理"):
                label = label[2:]
            if label == "执行辅助处理":
                label = "辅助处理"
            sections[section] = {"labels": {"zh": label + "相关逻辑", "en": "Logic in " + PurePosixPath(file).stem.replace("_", " ")},
                                 "roots": buckets[file], "file": file}
            entries.append({"section": section, "relation": "contains"})
    members = {}
    for key, node in by_id.items():
        pairs = {lang: describe(node, lang) for lang in ("zh", "en")}
        members[key] = {"id": key, "file": node.get("file"), "lineno": node.get("lineno"), "end_lineno": node.get("end_lineno"),
                        "labels": {lang: value[0] for lang, value in pairs.items()},
                        "label_sources": {lang: value[1] for lang, value in pairs.items()}, "annotations": node.get("annotations") or []}
    return {"schema": SCHEMA, "groups": groups, "roots": roots, "sections": sections, "entries": entries, "members": members, "group_of": group_of,
            "summary": {"functions": len(by_id), "groups": len(groups), "calls": len(calls),
                        "uncertain_calls": sum(len(g["uncertain"]) for g in groups.values()), "errors": len(payload.get("errors") or [])},
            "sources": (payload.get("sources") or {}).get("new", {})}


def _children(model, focus):
    groups = model["groups"]
    if focus.startswith("more:"):
        parent, offset = focus[5:].rsplit(":", 1)
        return _children(model, parent)[int(offset):]
    if focus == "project":
        return model["entries"]
    if focus in model["sections"]:
        return [{"target": key, "relation": "contains"} for key in model["sections"][focus]["roots"]]
    if focus.startswith("members:"):
        key = focus.split(":", 1)[1]
        return [{"operation": member, "relation": "contains"} for member in groups[key]["members"]]
    group = groups[focus]
    result = list(group["children"])
    if len(group["members"]) > 1:
        result.append({"members": focus, "relation": "contains"})
    if group["uncertain"]:
        result.append({"uncertain": focus, "relation": "uncertain"})
    return result


def project_overview(model, limit=10, language="zh", focus="project"):
    """Return at most `limit` visible nodes, including roots and fold markers."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("overview limit must be an integer from 1 to 100")
    if language not in ("zh", "en"):
        raise ValueError("overview language must be zh or en")
    groups, members = model["groups"], model["members"]
    if focus in model["group_of"]:
        focus = model["group_of"][focus]
    if focus != "project" and focus not in groups and focus not in model["sections"]:
        if focus.startswith("members:") and focus[8:] in groups:
            pass
        elif focus.startswith("more:"):
            parts = focus[5:].rsplit(":", 1)
            if len(parts) != 2 or not parts[1].isdigit() or int(parts[1]) > 10000000 or (parts[0] != "project" and parts[0] not in groups and parts[0] not in model["sections"] and not (parts[0].startswith("members:") and parts[0][8:] in groups)):
                raise ValueError("unknown overview expansion")
        else:
            raise ValueError("unknown overview symbol or group: " + focus)
    zh = language == "zh"
    title = "项目逻辑概览" if zh else "Project logic overview"
    if focus in groups:
        title = groups[focus]["labels"][language]
    elif focus in model["sections"]:
        title = model["sections"][focus]["labels"][language]
    elif focus.startswith("members:"):
        title = "组内操作" if zh else "Operations in this group"
    elif focus.startswith("more:"):
        title = "其余逻辑分支" if zh else "More logic branches"
    root = {"id": "n0", "parent": None, "text": title, "kind": "root", "expand": focus}
    if focus in groups:
        root.update(group=focus, symbol=groups[focus]["members"][0], count=len(groups[focus]["members"]))
        if groups[focus]["internal_conditions"]:
            root["internal_conditions"] = len(groups[focus]["internal_conditions"])
    items, seen, queue = [root], {focus} if focus in groups else set(), deque([(root, focus)])

    def append(parent, candidate):
        item = {"id": "n" + str(len(items)), "parent": parent["id"], "relation": candidate.get("relation", "calls")}
        if "section" in candidate:
            key = candidate["section"]
            item.update(text=model["sections"][key]["labels"][language], kind="section", section=key,
                        count=len(model["sections"][key]["roots"]), expand=key)
            queue.append((item, key))
        elif "target" in candidate:
            key = candidate["target"]
            group = groups[key]
            repeated = key in seen
            item.update(text=("参见：" if zh else "See: ") + group["labels"][language] if repeated else group["labels"][language],
                        kind="reference" if repeated else group["kind"], group=key, symbol=group["members"][0],
                        count=len(group["members"]), expand=key, label_source=group["label_sources"][language])
            if group["internal_conditions"]:
                item["internal_conditions"] = len(group["internal_conditions"])
            if candidate.get("conditional"):
                partial = candidate["conditional"] < candidate.get("calls", candidate["conditional"])
                item["condition"] = ("部分调用有条件" if zh else "Some calls are conditional") if partial else ("满足条件时调用" if zh else "Called under a condition")
                item["guards"] = [text[:120] for text in candidate.get("guards", [])[:2]]
                if len(candidate.get("guards", [])) > 2 or any(len(text) > 120 for text in candidate.get("guards", [])):
                    item["guards_truncated"] = True
            if not repeated:
                seen.add(key)
                queue.append((item, key))
        elif "operation" in candidate:
            member = members[candidate["operation"]]
            item.update(text=member["labels"][language], kind="operation", symbol=member["id"], label_source=member["label_sources"][language])
        elif "members" in candidate:
            key = candidate["members"]
            item.update(text=("展开 %d 项内部操作" if zh else "Explore %d internal operations") % len(groups[key]["members"]),
                        kind="members", count=len(groups[key]["members"]), expand="members:" + key, group=key)
        elif "uncertain" in candidate:
            key = candidate["uncertain"]
            count = len(groups[key]["uncertain"])
            item.update(text=("另有 %d 处外部或未定调用" if zh else "%d external or uncertain call sites") % count,
                        kind="uncertain", count=count, group=key)
        items.append(item)

    while queue:
        parent, key = queue.popleft()
        children = _children(model, key)
        available = limit - len(items)
        if not children:
            parent.pop("expand", None)
        elif available == 0:
            parent["hidden"] = len(children)
        else:
            if available == 1 and len(children) > 1:
                append(parent, children[0])
                origin, offset = key, 1
                if key.startswith("more:"):
                    origin, prior = key[5:].rsplit(":", 1)
                    offset += int(prior)
                parent["more"] = "more:" + origin + ":" + str(offset)
                parent["remaining"] = len(children) - 1
                continue
            capacity = min(available, 3) if key == "project" and limit >= 6 and len(children) > 3 else available
            shown = len(children) if len(children) <= capacity else capacity - 1
            for child in children[:shown]:
                append(parent, child)
            if shown < len(children):
                offset = shown
                origin = key
                if key.startswith("more:"):
                    origin, prior = key[5:].rsplit(":", 1)
                    offset += int(prior)
                items.append({"id": "n" + str(len(items)), "parent": parent["id"], "kind": "fold",
                    "text": ("其余 %d 条逻辑分支" if zh else "%d more logic branches") % (len(children) - shown),
                    "count": len(children) - shown, "expand": "more:" + origin + ":" + str(offset), "relation": "contains"})
    return {"schema": SCHEMA, "language": language, "limit": limit, "focus": focus, "nodes": items, "summary": dict(model["summary"])}


def format_overview(view):
    children, lines = defaultdict(list), []
    for node in view["nodes"]:
        children[node["parent"]].append(node)
    stack = [(node, 0) for node in reversed(children[None])]
    while stack:
        node, depth = stack.pop()
        detail = []
        if node.get("condition"):
            detail.append(node["condition"])
        if node.get("expand"):
            detail.append("expand=" + node["expand"])
        if node.get("more"):
            detail.append("more=" + node["more"])
        lines.append("  " * depth + "- " + node["text"] + (" [" + "; ".join(detail) + "]" if detail else ""))
        stack.extend((child, depth + 1) for child in reversed(children[node["id"]]))
    return "\n".join(lines)
