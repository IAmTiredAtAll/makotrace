"""函数级版本对比（Week 1）。

规则（对应 Notion 计划）：
- 按 symbol_id（文件相对路径 :: 限定名）匹配新旧两侧
- 只在新版本 → added；只在旧版本 → removed；指纹不同 → modified
- 重命名不做事后推断，按「删旧增新」处理（计划中已明确）
- 注释/空白/docstring 变化不影响指纹，因此不会误报为修改
"""

from __future__ import annotations

from typing import Dict, List

from .model import ChangeRecord, DiffResult, FunctionInfo


def diff_functions(
    old: List[FunctionInfo],
    new: List[FunctionInfo],
    old_root: str = "",
    new_root: str = "",
) -> DiffResult:
    old_map: Dict[str, FunctionInfo] = {f.symbol_id: f for f in old}
    new_map: Dict[str, FunctionInfo] = {f.symbol_id: f for f in new}

    added: List[ChangeRecord] = []
    removed: List[ChangeRecord] = []
    modified: List[ChangeRecord] = []
    unchanged = 0

    for sid, f in new_map.items():
        g = old_map.get(sid)
        if g is None:
            added.append(ChangeRecord(sid, "added", f.file, f.name, "仅存在于新版本"))
        elif g.fingerprint == f.fingerprint:
            unchanged += 1
        else:
            reasons = ["结构指纹变化"]
            if g.params != f.params:
                old_p = ", ".join(g.params) or "无"
                new_p = ", ".join(f.params) or "无"
                reasons.append(f"参数变化: ({old_p}) -> ({new_p})")
            modified.append(ChangeRecord(sid, "modified", f.file, f.name, "；".join(reasons)))

    for sid, f in old_map.items():
        if sid not in new_map:
            removed.append(ChangeRecord(sid, "removed", f.file, f.name, "仅存在于旧版本"))

    sort_key = lambda r: (r.file, r.name)
    added.sort(key=sort_key)
    removed.sort(key=sort_key)
    modified.sort(key=sort_key)

    return DiffResult(
        old_root=old_root,
        new_root=new_root,
        added=added,
        removed=removed,
        modified=modified,
        unchanged_count=unchanged,
    )
