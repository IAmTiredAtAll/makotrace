"""makoTrace 命令行入口。

用法：
    makotrace scan <路径> [--json]                     # 列出扫描到的函数符号
    makotrace diff <旧版本> <新版本> [--json]           # 输出函数级变化列表
    makotrace calls <路径> [--json]                    # 输出函数调用图（含可信度）
    makotrace graph <路径> [--diff 旧版本] [--out F]    # 生成交互式 HTML 逻辑图
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .calls import build_call_graph
from .fdiff import diff_functions
from .graph import build_payload
from .model import CallGraphResult, DiffResult, ScanResult
from .render import write_html
from .scanner import scan_path

_STATUS_MARK = {
    "added": "[+] 新增",
    "modified": "[~] 修改",
    "removed": "[-] 删除",
}


def _control_text(func) -> str:
    if not func.control:
        return "-"
    return " ".join(f"{k}={v}" for k, v in sorted(func.control.items()))


def print_scan(result: ScanResult) -> None:
    print(f"扫描 {result.root}：{result.files_scanned} 个文件，"
          f"{len(result.functions)} 个函数，{len(result.errors)} 个错误")
    current_file = None
    for f in result.functions:
        if f.file != current_file:
            current_file = f.file
            print(f"\n{f.file}")
        params = ", ".join(f.params) if f.params else ""
        print(f"  L{f.lineno:<4} {f.symbol_id.split('::', 1)[1]}({params})   {_control_text(f)}")
    for err in result.errors:
        print(f"  [错误] {err}", file=sys.stderr)


def print_diff(result: DiffResult) -> None:
    print(f"对比 {result.old_root} -> {result.new_root}\n")
    if not result.all_changes:
        print("（无函数级变化）")
    for change in result.all_changes:
        mark = _STATUS_MARK[change.status]
        detail = f"   {change.detail}" if change.detail else ""
        print(f"{mark}  {change.symbol_id}{detail}")
    print(f"\n汇总：新增 {len(result.added)} · 修改 {len(result.modified)} · "
          f"删除 {len(result.removed)} · 未变化 {result.unchanged_count}")


def _safe(text) -> str:
    """Windows 控制台无法打印某些控制字符（minified 源码里常见），替换为 '?'。"""
    return "".join(ch if (ch.isprintable() or ch == "	") else "?" for ch in str(text))


def print_calls(result: CallGraphResult) -> None:
    s = result.summary
    ds = result.data_summary
    conditional = sum(1 for e in result.edges if e.conditional)
    external = s.get("external", 0)
    print(f"调用图 {result.root}：{result.files_scanned} 个文件 · "
          f"{len(result.nodes)} 个函数 · {len(result.edges)} 条调用边"
          f"（确定 {s['resolved']} · 可能 {s.get('possible', 0)} · 未定 {s['unresolved']}"
          f"{f'（其中已知外部 {external}）' if external else ''}"
          f" · 已识别条件 {conditional}）")
    print(f"数据流：{ds['data_nodes']} 个数据节点 · {len(result.data_edges)} 条数据边"
          f"（赋值 {ds['write']} · 读取 {ds['read']} · 返回 {ds['return']} · "
          f"接收 {ds['recv']} · 传参 {ds['param']}）")
    current_caller = None
    for edge in result.edges:
        if edge.caller_id != current_caller:
            current_caller = edge.caller_id
            print(f"\n{current_caller}")
        target = edge.callee_id or edge.target_raw
        args = ", ".join(edge.args)
        if len(args) > 32:
            args = args[:29] + "..."
        kind = "（构造）" if edge.target_kind == "class" else ""
        note = f"  ← {edge.note}" if edge.note else ""
        condition = f"  [条件: {edge.condition}]" if edge.conditional else ""
        line = f"  L{edge.lineno:<4} {target}({args}){kind}  [{edge.confidence}]{condition}{note}"
        print(_safe(line))
    for err in result.errors:
        print(f"  [错误] {err}", file=sys.stderr)


def _force_utf8(*streams) -> None:
    """把机器可读输出与错误流统一成 UTF-8。

    Windows 默认 cp936 下，带中文符号/路径的 JSON 会让客户端按 UTF-8 解码失败，
    所以 scan/diff/calls/graph --json 与 query/mcp 都强制 UTF-8。
    StringIO 等测试替身没有 reconfigure：静默跳过，不影响重定向测试。
    MCP 的 stdin/stdout 本来就是 UTF-8 行分隔 JSON，这里只改编码，不写任何额外内容。
    """
    for stream in streams:
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass


def print_impact(data) -> None:
    """impact 的人类可读版：终端里直接看“谁会疼”，不用盯 JSON。"""
    summary = data.get("summary") or {}
    head = (f"影响面 {data.get('root')}（{data.get('hops')} 跳内："
            f"{summary.get('call_sites', 0)} 个调用点 · {summary.get('files', 0)} 个文件 · "
            f"其中测试里 {summary.get('testing_call_sites', 0)} 个")
    if summary.get("argument_warnings"):
        head += f" · ⚠ 参数不兼容 {summary['argument_warnings']} 处"
    print(head + "）")
    sites = data.get("call_sites") or []
    if not sites:
        print("  （没有上游调用点：可能是入口函数、死代码，或调用都落在 unresolved 里）")
    for site in sites:
        args = ", ".join(site.get("args") or [])
        params = ", ".join(site.get("params") or [])
        warn = "⚠" if "argument_mismatch" in (site.get("warnings") or []) else " "
        tag = " [测试]" if site.get("is_test") else ""
        print(f"  {warn} d{site.get('distance')}  {site.get('caller_file')}:{site.get('lineno')}"
              f"  {site.get('caller_label')}({args}){tag}")
        if "argument_mismatch" in (site.get("warnings") or []):
            reasons = ", ".join((site.get("argument_check") or {}).get("reasons") or [])
            print(f"        ↑ 形参（{params}）：已证明调用不兼容（{reasons}）")
    if data.get("truncated"):
        print("  …结果已截断：用 --limit 放宽条数，或调小 --hops")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="makotrace",
        description="makoTrace — Python 程序逻辑与基础数据流静态追踪工具（4 周 MVP）",
    )
    parser.add_argument("--version", action="version", version=f"makotrace {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="扫描目录/文件，列出函数符号")
    p_scan.add_argument("path", type=Path)
    p_scan.add_argument("--json", action="store_true", help="输出 JSON")

    p_diff = sub.add_parser("diff", help="对比两个版本的函数变化")
    p_diff.add_argument("old", type=Path, help="旧版本目录/文件")
    p_diff.add_argument("new", type=Path, help="新版本目录/文件")
    p_diff.add_argument("--json", action="store_true", help="输出 JSON")

    p_calls = sub.add_parser("calls", help="构建函数调用图（含可信度标记）")
    p_calls.add_argument("path", type=Path)
    p_calls.add_argument("--json", action="store_true", help="输出 JSON")

    p_graph = sub.add_parser("graph", help="生成交互式 HTML 逻辑图（双击可开）")
    p_graph.add_argument("path", type=Path, help="要可视化的目录/文件")
    p_graph.add_argument("--diff", type=Path, metavar="OLD",
                         help="旧版本目录/文件：生成绿/黄/红对比图")
    p_graph.add_argument("--diff-git", type=str, metavar="REV", dest="diff_git",
                         help="旧版本 git 修订号（如 HEAD~1）：对比「REV → 当前工作区」")
    p_graph.add_argument("--out", type=Path, help="输出 HTML 路径（默认 makotrace-graph.html / makotrace-diff.html）")
    p_graph.add_argument("--json", action="store_true", help="只输出统一 JSON payload，不生成 HTML")
    p_graph.add_argument("--impact", type=str, metavar="SYMBOL",
                         help="只渲染该符号的上游影响子图（配合 --hops，默认 3 跳，与 query impact 一致）")
    p_graph.add_argument("--hops", type=int, default=3, metavar="N",
                         help="--impact 的向上追溯跳数（默认 3，最大 5）")
    p_graph.add_argument("--only-json", action="store_true", dest="only_json",
                         help="只输出统一 JSON payload（等价 --json，且不打印任何提示文字）")
    p_graph.add_argument("--only-logic", action="store_true",
                         help="精简调用与传递证据（需 --json/--only-json；格式器由 logic 模块提供）")
    p_graph.add_argument("--overview", nargs="?", const=10, type=int, metavar="N",
                         help="自然语言概览树，默认最多 10 个节点，可设 1–100")
    p_graph.add_argument("--ai", action="store_true", help="配合 --overview，输出供 AI 阅读的简短文本；--only-json 可输出精简 JSON")
    p_graph.add_argument("--language", choices=("zh", "en"), default="zh", help="概览描述语言，默认中文")
    p_graph.add_argument("--snapshot", action="store_true", help="--overview 读取已有 JSON/HTML 快照")
    p_graph.add_argument("--symbol", help="--overview 聚焦一个原始符号 ID")
    p_graph.add_argument("--expand", help="--overview 展开 AI 概览返回的分组标识")
    p_query = sub.add_parser("query", help="面向 Agent 的有限范围 JSON 查询")
    p_query.add_argument("path", type=Path, help="项目目录/文件，或 --snapshot 指定的 JSON/离线 HTML")
    p_query.add_argument("--snapshot", action="store_true", help="读取已有统一 payload 快照，不重新扫描")
    p_query.add_argument("--action", choices=["summary", "search", "symbol", "neighbors", "path", "source", "impact", "field"], default="summary")
    p_query.add_argument("--field", help="field 的精确属性路径，例如 state.stats.energy")
    p_query.add_argument("--fuzzy", action="store_true", default=None,
                         help="search 追加子序列模糊命中（精确命中排前，逐项标注 match 字段）")
    for flag in ("text", "file", "kind", "symbol", "source", "target"):
        p_query.add_argument("--" + flag)
    p_query.add_argument("--version", choices=["new", "old"], default="new")
    p_query.add_argument("--confidence", choices=["resolved", "possible", "unresolved", "all"])
    p_query.add_argument("--direction", choices=["incoming", "outgoing", "both"])
    p_query.add_argument("--limit", type=int, help="search/symbol 条数；neighbors 节点和边上限；path 搜索访问节点上限（非路径长度）")
    p_query.add_argument("--scope", choices=["definition", "file"], help="source 默认只读当前定义；file 可读相邻上下文")
    p_query.add_argument("--no-json", action="store_true", dest="no_json",
                         help="输出人类可读摘要而不是 JSON（当前用于 impact / field；终端里直接看影响面）")
    p_query.add_argument("--only-json", action="store_true", dest="only_json",
                         help="只输出 JSON：不打印额外人类可读文字（机器管道用）")
    p_query.add_argument("--only-logic", action="store_true",
                         help="精简调用与传递证据（v1 仅支持 impact；不能与 --no-json 混用）")
    for flag in ("offset", "hops", "max-nodes", "max-edges", "max-visited", "start-line", "start-column", "max-lines", "max-chars"):
        p_query.add_argument("--" + flag, type=int)
    p_inspect = sub.add_parser("inspect", help="生成字段写入的离线 HTML 报告")
    p_inspect.add_argument("path", type=Path)
    p_inspect.add_argument("--field", required=True)
    p_inspect.add_argument("--file", default="", help="精确限定项目内文件名")
    p_inspect.add_argument("--snapshot", action="store_true")
    p_inspect.add_argument("--version", choices=("new", "old"), default="new")
    p_inspect.add_argument("--out", type=Path, required=True)
    p_mcp = sub.add_parser("mcp", help="启动只读 MCP stdio 查询接入口（无需额外依赖）")
    p_mcp.add_argument("path", type=Path, help="固定允许查询的项目或快照")
    p_mcp.add_argument("--snapshot", action="store_true", help="读取 JSON / 本工具离线 HTML 快照")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    # argparse can report errors before a command has been parsed.
    _force_utf8(sys.stderr)
    args = build_parser().parse_args(argv)

    # 机器可读输出（JSON / MCP 协议）与错误流统一 UTF-8；人类可读文本保留控制台编码。
    if args.command in ("query", "mcp"):
        _force_utf8(sys.stdin, sys.stdout, sys.stderr)
    elif getattr(args, "json", False) or getattr(args, "only_json", False) or getattr(args, "ai", False):
        _force_utf8(sys.stdout, sys.stderr)
    else:
        _force_utf8(sys.stderr)

    if args.command == "inspect":
        from .query import GraphQuery, QueryError
        from .field_report import render_field
        try:
            if args.out.suffix.lower() != ".html" or args.out.resolve() == args.path.resolve():
                raise ValueError("Choose a separate .html output file")
            query = GraphQuery.open(args.path, args.snapshot)
            if not args.field.strip():
                raise ValueError("Field path must not be blank")
            report = render_field(query.payload, args.field, args.file, args.version)
            with args.out.open("x", encoding="utf-8") as handle:
                handle.write(report)
            print(_safe(str(args.out)))
            return 0
        except (OSError, ValueError, QueryError) as exc:
            print(str(exc), file=sys.stderr)
            return 1

    if args.command in ("query", "mcp"):
        from .query import GraphQuery, QueryError, TOOL_MAP
        try:
            if args.command == "query" and args.only_logic:
                if args.no_json:
                    raise QueryError("--only-logic cannot be combined with --no-json")
                if args.action != "impact":
                    raise QueryError("--only-logic supports query --action impact only in v1")
            query = GraphQuery.open(args.path, args.snapshot)
            if args.command == "mcp":
                from .mcp_server import serve
                serve(query)
                return 0
            names = {"summary": "project_summary", "search": "find_symbols", "symbol": "get_symbol",
                     "neighbors": "trace_neighbors", "path": "find_call_path", "source": "read_source",
                     "impact": "impact", "field": "inspect_field"}
            name = names[args.action]
            allowed = TOOL_MAP[name]["inputSchema"]["properties"]
            supplied = {key: value for key, value in vars(args).items()
                        if key not in ("command", "path", "snapshot", "action", "no_json", "only_json", "only_logic")
                        and value is not None}
            if "limit" in supplied and args.action in ("neighbors", "path", "impact"):
                limit = supplied.pop("limit")
                mapped = {"neighbors": ("max_nodes", "max_edges"),
                          "impact": ("max_nodes", "max_edges")}.get(args.action, ("max_visited",))
                conflicts = set(mapped) & set(supplied)
                if conflicts:
                    raise QueryError("Use --limit or %s, not both" % ", ".join("--" + key.replace("_", "-") for key in sorted(conflicts)))
                supplied.update({key: limit for key in mapped})
            extra = set(supplied) - set(allowed)
            if extra:
                raise QueryError("Arguments not supported for %s: %s" % (args.action, ", ".join(sorted(extra))))
            result = query.run_logic_impact(supplied) if args.only_logic else query.run(name, supplied)
            if args.no_json and not args.only_json:
                if args.action == "field":
                    from .field_report import format_field
                    print(format_field(result["data"]))
                else:
                    print_impact(result["data"])
            else:
                print(json.dumps(result, ensure_ascii=False, separators=(",", ":")) if args.only_logic
                      else json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        except (QueryError, OSError, ValueError) as exc:
            if args.command == "query":
                print(json.dumps({"schema_version": "makotrace.query.v1", "error": {"type": type(exc).__name__, "message": str(exc)}}, ensure_ascii=False))
            else:
                print("makoTrace MCP startup error: " + str(exc), file=sys.stderr)
            return 2

    if args.command == "scan":
        result = scan_path(args.path)
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        else:
            print_scan(result)
        # 解析失败（如路径不存在 / Python 语法错误）是真实错误，退出码 1 便于脚本判断；
        # 「跳过 JS/Vue/TS 文件」的 [提示] 行不视为失败。
        if any(not err.startswith("[提示]") for err in result.errors):
            return 1
        return 0

    if args.command == "diff":
        old_scan = scan_path(args.old)
        new_scan = scan_path(args.new)
        result = diff_functions(
            old_scan.functions, new_scan.functions,
            old_root=str(args.old), new_root=str(args.new),
        )
        for err in old_scan.errors + new_scan.errors:
            print(f"[扫描错误] {err}", file=sys.stderr)
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        else:
            print_diff(result)
        return 0

    if args.command == "calls":
        result = build_call_graph(args.path)
        for err in result.errors:
            print(f"[扫描错误] {err}", file=sys.stderr)
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        else:
            print_calls(result)
        return 0

    if args.command == "graph":
        if args.overview is not None:
            try:
                if args.only_logic or args.diff or args.diff_git or args.impact:
                    raise ValueError("--overview cannot be combined with --only-logic, --diff, --diff-git or --impact")
                if args.symbol and args.expand:
                    raise ValueError("Use --symbol or --expand, not both")
                from .overview import build_overview, project_overview, format_overview
                from .query import load_payload
                from .annotations import attach_annotations
                payload = load_payload(args.path, snapshot=args.snapshot)
                attach_annotations(payload)
                model = build_overview(payload)
                view = project_overview(model, args.overview, args.language, args.symbol or args.expand or "project")
                if args.json or args.only_json:
                    print(json.dumps(view, ensure_ascii=False, separators=(",", ":")))
                elif args.ai:
                    print(format_overview(view))
                else:
                    from .render import write_overview_html
                    out = args.out or Path("makotrace-overview.html")
                    write_overview_html(model, out, limit=args.overview, language=args.language, focus=view["focus"], title=args.path.name)
                    print("已生成自然语言概览：" + str(out.resolve()))
                return 0
            except (ValueError, OSError) as exc:
                if args.json or args.only_json:
                    print(json.dumps({"schema": "makotrace.overview.v1", "error": {"type": type(exc).__name__, "message": str(exc)}}, ensure_ascii=False))
                else:
                    print("概览错误：" + str(exc), file=sys.stderr)
                return 2
        if args.ai or args.snapshot or args.symbol or args.expand or args.language != "zh":
            print("错误：--ai、--snapshot、--symbol、--expand、--language 需要 --overview。", file=sys.stderr)
            return 2
        if args.only_logic:
            message = None
            if not (args.json or args.only_json):
                message = "--only-logic requires --json or --only-json for graph"
            elif args.diff or args.diff_git:
                message = "--only-logic does not support --diff/--diff-git for graph in v1"
            if message:
                if args.json or args.only_json:
                    print(json.dumps({"schema_version": "makotrace.query.v1", "error": {
                        "type": "QueryError", "message": message}}, ensure_ascii=False))
                else:
                    print("错误：" + message, file=sys.stderr)
                return 2
        if args.diff and args.diff_git:
            print("错误：--diff 与 --diff-git 不能同时使用。", file=sys.stderr)
            return 2
        result = build_call_graph(args.path)
        old_result = None
        payload = None
        rev_label = ""
        if args.diff:
            old_result = build_call_graph(args.diff)
        elif args.diff_git:
            from .gitdiff import GitDiffError, materialize_revision
            try:
                with materialize_revision(args.path, args.diff_git) as old_dir:
                    old_result = build_call_graph(old_dir)
                    # Capture old source while the temporary revision still exists.
                    payload = build_payload(result, old_result)
                    payload["meta"]["old_root"] = str(args.path) + " @ " + args.diff_git
            except GitDiffError as exc:
                print(f"错误：{exc}", file=sys.stderr)
                return 2
            rev_label = f"（git {args.diff_git} → 当前工作区，含未提交改动）"
        for err in result.errors + (old_result.errors if old_result else []):
            print(f"[扫描错误] {err}", file=sys.stderr)
        if payload is None:
            payload = build_payload(result, old_result)
        logic_query = None
        if args.only_logic:
            from .query import GraphQuery
            # Hash the full original snapshot before focus prunes its contents.
            logic_query = GraphQuery(payload)
        focus_label = ""
        if args.impact:
            from .graph import focus_payload
            try:
                payload = focus_payload(payload, args.impact, max(1, min(args.hops or 3, 5)))
            except KeyError:
                message = f"快照里没有符号 {args.impact}。先用 query --action search 查准确 ID。"
                if args.only_logic:
                    print(json.dumps({"schema_version": "makotrace.query.v1", "error": {
                        "type": "QueryError", "message": message}}, ensure_ascii=False))
                else:
                    print("错误：" + message, file=sys.stderr)
                return 2
            focus_label = f"（影响面聚焦：{args.impact} · 上游 {args.hops or 3} 跳）"
        if args.json or args.only_json:
            if args.only_logic:
                from .query import QueryError
                try:
                    compact = logic_query.run_logic_graph(payload)
                except (QueryError, OSError, ValueError) as exc:
                    print(json.dumps({"schema_version": "makotrace.query.v1", "error": {
                        "type": type(exc).__name__, "message": str(exc)}}, ensure_ascii=False))
                    return 2
                print(json.dumps(compact, ensure_ascii=False, separators=(",", ":")))
            else:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        out = args.out or Path("makotrace-diff.html" if old_result else "makotrace-graph.html")
        write_html(payload, out)
        mode = ("（对比模式：绿=新增 黄=修改 红=删除）" if old_result else "") + rev_label
        print(f"已生成 {out.resolve()} {mode}{focus_label}")
        print(f"双击用浏览器打开即可；悬停节点/连线看详情，点击节点高亮上下游。")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
