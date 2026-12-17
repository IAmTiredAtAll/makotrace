"""Field write evidence shared by the offline inspector and bounded queries."""
from collections import Counter
from html import escape


def field_rows(payload, field, file="", version="new"):
    excluded = "added" if version == "old" else "removed"
    targets = {n["id"]: n for n in payload.get("data_nodes", [])
               if n.get("kind") == "attr" and n.get("label") == field
               and (not file or n.get("file") == file)}
    rows = []
    for edge in payload.get("data_edges", []):
        if edge.get("dkind") != "write" or edge.get("status") == excluded:
            continue
        target = targets.get(edge.get("target"))
        if not target:
            continue
        info = edge.get("inspection") or {}
        rows.append({**info, "symbol": edge["source"], "file": target["file"],
                     "lineno": edge["lineno"], "expr": edge["expr"], "status": edge.get("status")})
    return sorted(rows, key=lambda r: (r["file"], r["lineno"], r.get("column", 0)))


def _label(row):
    if row.get("delta") is not None:
        return f'{row["delta"]:+}'
    if row.get("operation") == "assign":
        if "result" in row:
            text = f'= {row["result"]}'
            if row.get("bounded") and "operand" in row and row["operand"] != row["result"]:
                text += f'（限幅前 {row["operand"]}）'
            return text
        if row.get("result_candidates"):
            return "候选赋值 " + " / ".join(str(v) for v in row["result_candidates"])
        if "operand" in row:
            if row.get("bounded"):
                return f'限幅前 {row["operand"]}（结果未知）'
            return f'= {row["operand"]}'
        if row.get("operands"):
            return "候选操作数 " + " / ".join(str(v) for v in row["operands"])
    deltas = row.get("delta_candidates")
    if deltas:
        text = "候选 " + " / ".join(f"{v:+}" for v in deltas)
        if row.get("candidates_complete") is False or row.get("candidate_budget_exceeded"):
            text += "（不完整）"
        return text
    return "动态 / 未推导"


def _has_known(row):
    if row.get("delta") is not None:
        return True
    if any(key in row for key in ("operand", "operands", "result", "result_candidates", "delta_candidates")):
        return True
    return any(any(key in item for key in ("operand", "delta", "result"))
               for item in row.get("candidates") or [] if isinstance(item, dict))


def _bounds_plain(row):
    bounds = row.get("bounds") or []
    if not bounds:
        return "限幅器（结果会受上下限影响）"
    return "限幅（由内向外）　" + " → ".join(
        f'Math.{b.get("kind", "?")}({b.get("bound")})' for b in bounds)


def _bounds_text(row):
    return escape(_bounds_plain(row))


def _converter_metas(row):
    metas = row.get("evidence_sources")
    if isinstance(metas, list) and metas:
        return metas
    if "callee" in row:
        return [row]
    return []


def _candidate_text(item):
    if not isinstance(item, dict):
        return str(item)
    if item.get("kind") == "delta":
        text = f'+{item["delta"]}' if item.get("delta", 0) >= 0 else str(item["delta"])
        if "operand" in item:
            text += f'（操作数 {item["operand"]}）'
        if item.get("subtract_negative"):
            text += " 减去负数"
        return text
    if item.get("kind") == "assign":
        text = f'= {item.get("result", "?")}'
        if "operand" in item and item.get("operand") != item.get("result"):
            text += f'（限幅前 {item["operand"]}）'
        return text
    if item.get("kind") == "null":
        return "空值"
    return "未知分支"


def _evidence_html(row, source, snippet):
    pieces = []
    if row.get("bounded"):
        pieces.append(f'<p>限幅器　{_bounds_text(row)}</p>')
    if "operand" in row:
        label = "限幅前操作数" if row.get("bounded") else "操作数"
        pieces.append(f'<p>{label}　{escape(str(row["operand"]))}</p>')
    if "operands" in row:
        pieces.append('<p>候选操作数　' + escape(" / ".join(str(v) for v in row["operands"])) + '</p>')
    if "result" in row:
        pieces.append(f'<p>可证明赋值结果　{escape(str(row["result"]))}</p>')
    if row.get("result_candidates"):
        pieces.append('<p>候选赋值结果　' + escape(" / ".join(str(v) for v in row["result_candidates"])) + '</p>')
    if row.get("candidates"):
        detail = "；".join(_candidate_text(item) for item in row["candidates"])
        completeness = "完整" if row.get("candidates_complete") is not False else "不完整"
        pieces.append(f'<p>候选（{completeness}）　{escape(detail)}</p>')
    if row.get("this_uncertain"):
        pieces.append('<p>边界　普通函数中的 this 运行时身份不确定；这里只按源码拼写归到当前函数。</p>')
    elif row.get("this_scope") == "class":
        pieces.append('<p>边界　this 只按当前类/组件方法归属，不追踪实例身份或别名。</p>')
    if "via" in row:
        pieces.append(f'<p>局部常量　{escape(row["via"])} · L{escape(str(row.get("via_line")))}</p>')
    metas = _converter_metas(row)
    for meta in metas:
        callee = meta.get("callee", "")
        module = callee.split("::", 1)[0]
        line = meta.get("callee_line", row.get("lineno", 0))
        result = ""
        if "returned" in meta:
            result = f'　推导返回 {escape(str(meta["returned"]))}'
        elif meta.get("value_unknown"):
            result = '　数值未知'
        pieces.append(
            f'<p>转换函数　{escape(callee)} · L{escape(str(line))}　'
            f'传入 <code>{escape(str(meta.get("argument", "")))}</code>{result}</p>')
        if meta.get("configured_present") is False:
            config = f'<p>档位来源　{escape(str(meta.get("config", "")))}　<code>{escape(str(meta.get("key", "")))}</code> 未在配置中</p>'
        elif "configured" in meta:
            config = (f'<p>档位来源　{escape(str(meta.get("config", "")))}　'
                      f'<code>{escape(str(meta.get("key", "")))}</code> = '
                      f'{escape(str(meta.get("configured")))}</p>')
        else:
            config = ""
        pieces.append(config + snippet(source(module), line, 0, 5))
    return "".join(pieces)


def _candidate_details(row):
    details = []
    if row.get("bounded"):
        details.append(_bounds_plain(row))
    if "operand" in row:
        details.append(("限幅前操作数 " if row.get("bounded") else "操作数 ") + str(row["operand"]))
    if "operands" in row:
        details.append("候选操作数 " + " / ".join(str(v) for v in row["operands"]))
    if "result" in row:
        details.append("可证明赋值结果 " + str(row["result"]))
    if row.get("result_candidates"):
        details.append("候选赋值结果 " + " / ".join(str(v) for v in row["result_candidates"]))
    if row.get("candidates"):
        completeness = "完整" if row.get("candidates_complete") is not False else "不完整"
        details.append("候选（" + completeness + "） " +
                       "；".join(_candidate_text(item) for item in row["candidates"]))
    if row.get("this_uncertain"):
        details.append("普通函数 this 运行时身份不确定")
    elif row.get("this_scope") == "class":
        details.append("this 仅按当前类/组件方法归属")
    if "via" in row:
        details.append(f'局部常量 {row["via"]} · L{row.get("via_line")}')
    metas = _converter_metas(row)
    for meta in metas:
        text = (f'转换函数 {meta.get("callee", "")} · L{meta.get("callee_line", "")}'
                f' 传入 {meta.get("argument", "")}')
        if "returned" in meta:
            text += f' 推导返回 {meta["returned"]}'
        elif meta.get("value_unknown"):
            text += " 数值未知"
        if meta.get("configured_present") is False:
            text += f'；档位来源 {meta.get("config", "")} {meta.get("key", "")} 未在配置中'
        elif "configured" in meta:
            text += (f'；档位来源 {meta.get("config", "")} {meta.get("key", "")}'
                     f' = {meta.get("configured")}')
        details.append(text)
    return details


def format_field(data):
    lines = [f'{data["field"]} · {data["total"]} 处写入 · {data["warning_count"]} 处需核对 · 静态推导，限幅前']
    for row in data["writes"]:
        warning = "减去负数 " if row.get("warning") else ""
        lines.append(f'{row["symbol"]}:{row["lineno"]}  {warning}{_label(row)}  {row["expr"]}')
        details = _candidate_details(row)
        if details:
            lines.append("    " + "；".join(details))
    if data["next_offset"] is not None:
        lines.append(f'下一页 --offset {data["next_offset"]}')
    if data["scan_error_count"]:
        lines.append(f'有 {data["scan_error_count"]} 项扫描错误，结果可能不完整')
    return "\n".join(lines)


def _snippet(lines, line, before=3, after=4):
    if not lines or not line or not 1 <= line <= len(lines):
        return "<p>此快照没有可用源码。</p>"
    pieces = []
    for i in range(max(1, line - before), min(line + after, len(lines)) + 1):
        text = f"{i:>5}   {escape(lines[i - 1])}"
        pieces.append(f"<mark>{text}</mark>" if i == line else text)
    return "<pre>" + "\n".join(pieces) + "</pre>"


def render_field(payload, field, file="", version="new"):
    from pathlib import Path
    rows = field_rows(payload, field, file, version)
    sources = payload.get("sources", {}).get(version, {})
    cache = {}

    def source(name):
        if name not in cache:
            cache[name] = sources.get(name, "").splitlines()
        return cache[name]

    cards = []
    counts = Counter()
    for row in rows:
        group = "warn" if row.get("warning") else "known" if _has_known(row) else "unknown"
        counts[group] += 1
        name, line = row["file"], row["lineno"]
        title = row["symbol"].split("::", 1)[-1]
        evidence = _evidence_html(row, source, _snippet)
        tag = "减去负数" if group == "warn" else "写入"
        cards.append(f"""<details class="{group}"><summary>
<span><strong>{escape(title)}</strong><small>{escape(name)} · L{line}</small></span>
<code>{escape(row["expr"])}</code><b>{tag}　{escape(_label(row))}</b></summary>
<section>{_snippet(source(name), line)}{evidence}</section></details>""")
    errors = payload.get("errors", [])
    message = f"<p>有 {len(errors)} 项扫描错误，结果可能不完整。</p>" if errors else ""
    if not rows:
        message += "<p>未找到直接写入。请核对路径、解析依赖和快照版本。</p>"
    template = Path(__file__).with_name("assets").joinpath("field.html.tmpl").read_text(encoding="utf-8")
    from string import Template
    return Template(template).substitute(field=escape(field), total=len(rows), warning=counts["warn"],
                                         known=counts["known"], unknown=counts["unknown"],
                                         message=message, cards="".join(cards), version=version)
