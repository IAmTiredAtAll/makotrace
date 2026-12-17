"""0.4.1 field-tracking regressions: callback scope, this/module owners, numeric evidence."""
import copy
import io
import json
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.cli import main
from makotrace.field_report import field_rows, format_field, render_field
from makotrace.graph import build_payload
from makotrace.js_adapter import HAS_JS_PARSER, _children, extract_script_blocks
from makotrace.js_parser import parse_js
from makotrace.mcp_server import MCPServer
from makotrace.query import GraphQuery
from makotrace.values import CANDIDATE_BUDGET, member_path

RULE = """import scale from './steps.json'
export function convert(mark) {
  const negative = mark[0] === '-'
  const size = scale['+'.repeat(mark.length)]
  return negative ? -size : size
}
"""


def line_of(text, needle):
    return next(i for i, line in enumerate(text.splitlines(), 1) if needle in line)


def column_of(text, needle):
    line = next(line for line in text.splitlines() if needle in line)
    return line.index(needle)


@unittest.skipUnless(HAS_JS_PARSER, "requires JS parser")
class TestField041(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def query(self):
        graph = build_call_graph(self.root)
        self.assertFalse(graph.errors, graph.errors)
        return GraphQuery(build_payload(graph))

    def writes(self, q, field):
        return q.inspect_field(field)["writes"]

    def test_watch_event_and_array_callbacks_have_independent_owners(self):
        vue = """<template><div /></template>
<script setup>
import { ref, watch } from 'vue'
const open = ref(false)
const box = { w: 0, h: 0 }
const item = { hours: 0 }
const items = [item]
const button = { onClick: null }
watch(open, (value, previous) => {
  if (value) {
    box.w = 1
    const local = value
    return local
  }
  box.h = 2
})
button.onClick = (event) => {
  item.hours += 3
}
items.forEach((entry, index) => {
  entry.hours += 4
  function nested() { entry.hours += 5 }
})
new ResizeObserver(() => {
  box.w = 3
})
function outer(flag) {
  box.h = 4
  return flag
}
</script>"""
        self.put("component.vue", vue)
        q = self.query()

        watch_line = line_of(vue, "box.w = 1")
        resize_line = line_of(vue, "box.w = 3")
        box_w = self.writes(q, "box.w")
        self.assertEqual(len(box_w), 2)
        self.assertEqual({r["lineno"] for r in box_w}, {watch_line, resize_line})
        self.assertEqual(set(r["column"] for r in box_w),
                         {column_of(vue, "box.w = 1"), column_of(vue, "box.w = 3")})
        self.assertEqual(len({r["symbol"] for r in box_w}), 2)
        self.assertTrue(all(r["symbol"] != "component.vue::outer" for r in box_w))
        self.assertTrue(all("callback" in r["symbol"] for r in box_w))
        self.assertEqual({r["expr"] for r in box_w}, {"box.w = 1", "box.w = 3"})

        box_h = self.writes(q, "box.h")
        self.assertEqual(len(box_h), 2)
        self.assertEqual({r["symbol"] for r in box_h},
                         {"component.vue::outer",
                          next(r["symbol"] for r in box_w if r["expr"] == "box.w = 1")})
        self.assertIn(line_of(vue, "box.h = 2"), {r["lineno"] for r in box_h})
        self.assertIn(line_of(vue, "box.h = 4"), {r["lineno"] for r in box_h})

        hours = self.writes(q, "item.hours") + self.writes(q, "entry.hours")
        self.assertEqual(len(hours), 3)
        self.assertEqual(len({r["symbol"] for r in hours}), 3)
        self.assertTrue(any(r["symbol"].endswith(".nested") for r in hours))
        self.assertTrue(all(r["symbol"] != "component.vue::outer" for r in hours))

        # Callback parameters/locals/returns never leak into the outer symbol.
        self.assertFalse([e for e in q.payload["data_edges"]
                          if e["source"] == "component.vue::outer"
                          and ("local" in e["expr"] or "prev" in e["expr"])
                          and e["dkind"] in ("write", "return")])
        outer_returns = [e for e in q.payload["data_edges"]
                         if e["dkind"] == "return" and e["source"] == "component.vue::outer"]
        self.assertEqual([e["expr"] for e in outer_returns], ["return flag"])

        # Ownership and names are stable across a fresh scan.
        self.assertEqual({r["symbol"] for r in box_w},
                         {r["symbol"] for r in self.writes(self.query(), "box.w")})

    def test_class_this_owners_and_plain_function_boundary(self):
        source = """export class Ring {
  constructor(capacity) {
    this.capacity = capacity
    this.nested.size = 0
  }
  push() {
    this.size += 1
    this.nested.size = 2
  }
  static create() {
    this.size = 3
  }
}
export class Other {
  push() { this.size = 9 }
}
export function plain() { this.size = 4 }
"""
        self.put("a.js", source)
        q = self.query()
        size_rows = self.writes(q, "this.size")
        self.assertEqual({r["symbol"] for r in size_rows}, {
            "a.js::Ring.push", "a.js::Ring.create", "a.js::Other.push", "a.js::plain",
        })
        self.assertEqual(len(size_rows), 4)
        self.assertTrue(all(r["this_scope"] == "class" and not r["this_uncertain"]
                            for r in size_rows if r["symbol"] != "a.js::plain"))
        plain = next(r for r in size_rows if r["symbol"] == "a.js::plain")
        self.assertEqual((plain["this_scope"], plain["this_uncertain"]), ("function", True))
        target_ids = {n["id"] for n in q.payload["data_nodes"]
                      if n.get("kind") == "attr" and n.get("label") == "this.size"}
        self.assertEqual(target_ids, {
            "a.js::Ring.push$attr:this.size", "a.js::Ring.create$attr:this.size",
            "a.js::Other.push$attr:this.size", "a.js::plain$attr:this.size",
        })
        plain_node = next(n for n in q.payload["data_nodes"]
                          if n["id"] == "a.js::plain$attr:this.size")
        self.assertIn("身份不确定", plain_node["note"])

        nested = self.writes(q, "this.nested.size")
        self.assertEqual({r["symbol"] for r in nested},
                         {"a.js::Ring.constructor", "a.js::Ring.push"})
        self.assertEqual(len(nested), 2)

    def test_module_top_level_assignment_and_callback(self):
        source = """const app = { config: {} }
app.config.errorHandler = (error) => {
  document.title = 'x'
}
sample.handJar = { size: 1 }
"""
        self.put("a.js", source)
        q = self.query()
        handler = self.writes(q, "app.config.errorHandler")
        self.assertEqual(len(handler), 1)
        self.assertEqual(handler[0]["symbol"], "a.js::<module>")
        self.assertEqual(handler[0]["lineno"], line_of(source, "app.config.errorHandler"))
        self.assertEqual(handler[0]["column"], 0)
        self.assertEqual(handler[0]["expr"], "app.config.errorHandler = (error) => {\n"
                                              "  document.title = 'x'\n}")
        self.assertEqual(self.writes(q, "sample.handJar")[0]["symbol"], "a.js::<module>")
        doc = self.writes(q, "document.title")
        self.assertEqual(len(doc), 1)
        self.assertNotEqual(doc[0]["symbol"], "a.js::<module>")
        self.assertIn("<module>", doc[0]["symbol"])
        self.assertEqual(doc[0]["lineno"], line_of(source, "document.title"))

    def test_numeric_directions_candidates_and_bounds(self):
        source = """function f(flag, opt, a, b, unknown) {
  x.v -= flag ? -1 : -3
  x.v -= flag ? -1 : 3
  x.v -= flag ? -1 : unknown
  x.v -= a ? (b ? -1 : -2) : -3
  x.v -= opt ?? -1
  x.v -= null ?? -1
  x.v = x.v + (flag ? 1 : 2) + 3
  x.v -= 2
  x.v = Math.max(0, -4)
  x.v = Math.max(0, x.v - -1)
  x.v = 0
  x.v = null
}
"""
        self.put("a.js", source)
        rows = self.writes(self.query(), "x.v")
        self.assertEqual(len(rows), 12)
        by_line = {r["lineno"]: r for r in rows}
        both_negative = by_line[line_of(source, "flag ? -1 : -3")]
        self.assertEqual(both_negative["warning"], "subtract_negative")
        self.assertIsNone(both_negative["delta"])
        self.assertEqual(both_negative["delta_candidates"], [1, 3])
        self.assertTrue(both_negative["candidates_complete"])
        self.assertEqual([(c["operand"], c["delta"]) for c in both_negative["candidates"]],
                         [(-1, 1), (-3, 3)])

        mixed = by_line[line_of(source, "flag ? -1 : 3")]
        self.assertEqual(mixed["warning"], None)
        self.assertIsNone(mixed["delta"])
        self.assertTrue(mixed["candidates_complete"])
        self.assertEqual(mixed["delta_candidates"], [-3, 1])

        unknown = by_line[line_of(source, "flag ? -1 : unknown")]
        self.assertIsNone(unknown["delta"])
        self.assertFalse(unknown["candidates_complete"])
        self.assertTrue(any(c.get("kind") == "unknown" for c in unknown["candidates"]))
        self.assertEqual(unknown["warning"], None)

        nested = by_line[line_of(source, "a ? (b ? -1 : -2) : -3")]
        self.assertEqual(nested["warning"], "subtract_negative")
        self.assertEqual(nested["delta_candidates"], [1, 2, 3])

        nullish_unknown = by_line[line_of(source, "opt ?? -1")]
        self.assertIsNone(nullish_unknown["delta"])
        self.assertFalse(nullish_unknown["candidates_complete"])
        self.assertIsNone(nullish_unknown["warning"])
        nullish_known = by_line[line_of(source, "null ?? -1")]
        self.assertEqual(nullish_known["delta"], 1)
        self.assertEqual(nullish_known["warning"], "subtract_negative")

        chained = by_line[line_of(source, "x.v + (flag ? 1 : 2) + 3")]
        self.assertEqual(chained["delta_candidates"], [4, 5])
        self.assertIsNone(chained["warning"])

        positive = by_line[line_of(source, "x.v -= 2")]
        self.assertEqual((positive["delta"], positive["warning"]), (-2, None))

        clamped = by_line[line_of(source, "Math.max(0, -4)")]
        self.assertTrue(clamped["bounded"])
        self.assertEqual((clamped["operand"], clamped["result"]), (-4, 0))
        self.assertIsNone(clamped["warning"])
        self.assertIn("= 0", format_field({"field": "x.v", "total": 1, "warning_count": 0,
                                           "writes": [clamped], "next_offset": None,
                                           "scan_error_count": 0}))
        bounded_delta = by_line[line_of(source, "Math.max(0, x.v - -1)")]
        self.assertTrue(bounded_delta["bounded"])
        self.assertEqual(bounded_delta["delta"], 1)
        self.assertEqual(bounded_delta["warning"], "subtract_negative")
        self.assertNotIn("result", bounded_delta)

        zero = by_line[line_of(source, "x.v = 0")]
        self.assertEqual((zero["operand"], zero["result"]), (0, 0))
        null = by_line[line_of(source, "x.v = null")]
        self.assertNotIn("operand", null)
        self.assertNotIn("result", null)
        self.assertIsNone(null["delta"])

    def test_math_shadowing_disables_clamp_inference(self):
        source = """function shadowed(Math) {
  x.v = Math.max(0, x.v - -1)
  x.v = Math.max(0, -4)
}
function localShadow() {
  const Math = { max(a, b) { return a } }
  x.v = Math.max(0, -4)
}
function unshadowed() {
  x.v = Math.max(0, -4)
  x.v = Math.max(0, x.v - -1)
}
"""
        self.put("a.js", source)
        rows = self.writes(self.query(), "x.v")
        by_line = {r["lineno"]: r for r in rows}
        for needle in ("shadowed(Math)",):
            self.assertEqual(by_line[line_of(source, needle) + 1].get("bounded"), None)
        shadow1 = by_line[line_of(source, "x.v = Math.max(0, x.v - -1)")]
        shadow2 = by_line[line_of(source, "x.v = Math.max(0, -4)")]
        local = by_line[line_of(source, "const Math") + 1]
        for row in (shadow1, shadow2, local):
            self.assertNotIn("bounded", row)
            self.assertIsNone(row.get("delta"))
            self.assertNotIn("result", row)
            self.assertNotIn("operand", row)
        good_line = line_of(source, "function unshadowed") + 1
        good = by_line[good_line]
        self.assertTrue(good["bounded"])
        self.assertEqual((good["operand"], good["result"]), (-4, 0))
        good_delta = by_line[good_line + 1]
        self.assertEqual((good_delta["delta"], good_delta["warning"]), (1, "subtract_negative"))

    def test_math_member_mutation_disables_clamp_inference(self):
        source = """function mutate() {
  Math.max = (a, b) => a
}
function f() {
  x.v = Math.max(0, -4)
}
"""
        self.put("a.js", source)
        row = self.writes(self.query(), "x.v")[0]
        self.assertNotIn("bounded", row)
        self.assertIsNone(row["delta"])
        self.assertNotIn("result", row)
        self.assertNotIn("operand", row)

    def test_nonliteral_json_keeps_unknown_and_source(self):
        self.put("steps.json", json.dumps({"++": True, "+++": "<img onerror=x>", "++++": [1, 2]}))
        self.put("rules.js", RULE)
        body = """import {convert as step} from './rules.js'
function f() {
  x.v -= step('--')
  x.v -= step('---')
  x.v -= step('----')
}
"""
        self.put("a.js", body)
        q = self.query()
        rows = self.writes(q, "x.v")
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertIsNone(row.get("delta"))
            self.assertIsNone(row.get("warning"))
            self.assertEqual(row.get("callee"), "rules.js::convert")
            self.assertEqual(row.get("config"), "steps.json")
            self.assertTrue(row.get("configured_present"))
            self.assertTrue(row.get("value_unknown"))
            self.assertNotIn("result", row)
        self.assertEqual([(r["key"], r["configured"]) for r in rows],
                         [("++", True), ("+++", "<img onerror=x>"), ("++++", "<array:2>")])
        html = render_field(q.payload, "x.v")
        self.assertNotIn("<img onerror", html)
        self.assertIn("&lt;img", html)
        cli = format_field(q.inspect_field("x.v"))
        self.assertIn("转换函数 rules.js::convert", cli)
        self.assertIn("数值未知", cli)
        self.assertIn("档位来源 steps.json", cli)

    def test_candidate_budget_stops_before_asserting(self):
        body = """function f(a, b, c, d) {
  x.v -= (a ? -1 : -2) * (b ? 1 : 3) * (c ? 1 : 5) * (d ? 1 : 7)
}
"""
        self.put("a.js", body)
        row = self.writes(self.query(), "x.v")[0]
        self.assertTrue(row["candidate_budget_exceeded"])
        self.assertFalse(row["candidates_complete"])
        self.assertIsNone(row["delta"])
        self.assertIsNone(row["warning"])
        self.assertLessEqual(len(row["candidates"]), CANDIDATE_BUDGET)
        self.assertTrue(any(c.get("kind") == "unknown" for c in row["candidates"]))

    def test_historical_const_is_not_current_target_value(self):
        body = "function f(x) { const old = x.v; x.v += 7; x.v = old }\n"
        self.put("a.js", body)
        rows = self.writes(self.query(), "x.v")
        self.assertEqual(rows[0]["delta"], 7)
        last = rows[-1]
        self.assertIn(last.get("delta"), (-7, None))
        self.assertNotIn(0, last.get("delta_candidates", []))
        self.assertNotIn("result", last)

    def test_same_const_keeps_one_branch_choice(self):
        body = """function cancel(x, a) { const k = a ? 1 : 3; x.v += k - k }
function double(x, a) { const k = a ? 1 : 3; x.v += k + k }
"""
        self.put("a.js", body)
        rows = self.writes(self.query(), "x.v")
        cancel, doubled = rows
        self.assertEqual(cancel["delta"], 0)
        self.assertEqual(cancel["delta_candidates"], [0])
        self.assertTrue(cancel.get("candidates_complete", True))
        self.assertEqual(doubled["delta_candidates"], [2, 6])
        self.assertIsNone(doubled["delta"])

    def test_converter_return_is_not_whole_expression_operand(self):
        self.put("cfg.json", '{"gain": 3}')
        self.put("a.js", """import cfg from './cfg.json'
function lookup(k) { return cfg[k] }
function f(x) { x.v += lookup('gain') * 2 }
""")
        q = self.query()
        row = self.writes(q, "x.v")[0]
        self.assertEqual((row["delta"], row["operand"], row["configured"], row["returned"]),
                         (6, 6, 3, 3))
        cli = format_field(q.inspect_field("x.v"))
        html = render_field(q.payload, "x.v")
        self.assertIn("推导返回 3", cli)
        self.assertNotIn("推导返回 6", cli)
        self.assertIn("推导返回 3", html)
        self.assertNotIn("推导返回 6", html)

    def test_inline_script_first_line_column_and_following_lines(self):
        source = ("<script setup>watch(a, () => { x.v = 7 })\n"
                  "function f() { x.v = 8 }</script>")
        self.put("case.vue", source)
        rows = self.writes(self.query(), "x.v")
        self.assertEqual([r["lineno"] for r in rows], [1, 2])
        first, second = rows
        self.assertIn("callback", first["symbol"])
        self.assertEqual(first["column"], source.splitlines()[0].index("x.v"))
        self.assertEqual(second["column"], source.splitlines()[1].index("x.v"))

    def test_inline_script_utf8_prefix_column(self):
        source = "<template>中文</template><script setup>/*注*/x.v=2;\n" \
                 "/*注*/x.v=3</script>"
        self.put("case.vue", source)
        rows = self.writes(self.query(), "x.v")
        expected = [len(line.split("x.v")[0].encode("utf-8"))
                    for line in source.splitlines()]
        self.assertEqual([r["column"] for r in rows], expected)

    def test_write_inside_computed_index_is_collected_once(self):
        self.put("a.js", "function f(x, y) { y[x.v++] = 2 }\n")
        rows = self.writes(self.query(), "x.v")
        self.assertEqual([r["expr"] for r in rows], ["x.v++"])
        self.assertEqual(len(rows), 1)

    def test_power_precheck_and_expression_step_limit(self):
        body = """function f(x) {
  x.v += 2 ** 3
  x.v += 2 ** 1000
}
"""
        self.put("a.js", body)
        rows = self.writes(self.query(), "x.v")
        self.assertEqual(rows[0]["delta"], 8)
        self.assertIsNone(rows[1]["delta"])
        self.assertFalse(rows[1].get("candidates_complete", True))
        # A deliberately deep repeated const expression must stay bounded.
        deep = "function g(x, a) { const k = a ? 1 : 3; x.v += " + " + ".join(["k"] * 400) + " }\n"
        self.put("deep.js", deep)
        q = self.query()
        row = next(r for r in self.writes(q, "x.v") if r["file"] == "deep.js")
        self.assertTrue(row.get("evaluation_limit_exceeded"))
        self.assertIsNone(row.get("delta"))

    def test_same_line_duplicates_and_nested_writes(self):
        body = """function f() {
  x.v = 1; x.v = 1
  x.v = x.a = 2
}
"""
        self.put("a.js", body)
        q = self.query()
        rows = self.writes(q, "x.v")
        self.assertEqual(len(rows), 3)
        same = [r for r in rows if r["lineno"] == 2]
        self.assertEqual([r["expr"] for r in same], ["x.v = 1", "x.v = 1"])
        self.assertEqual(len({r["column"] for r in same}), 2)
        self.assertEqual(len({(r["lineno"], r["column"]) for r in rows}), 3)
        self.assertEqual(len(self.writes(q, "x.a")), 1)
        keys = [(r["symbol"], r["lineno"], r["column"], r["expr"])
                for r in q.inspect_field("x.v")["writes"]]
        self.assertEqual(len(keys), len(set(keys)))

    def test_cli_mcp_html_and_old_snapshot_share_evidence(self):
        body = """function f(flag) {
  x.v -= flag ? -1 : -3
  x.v -= 2
}
"""
        self.put("a.js", body)
        q = self.query()
        data = q.inspect_field("x.v")
        self.assertEqual((data["total"], data["warning_count"]), (2, 1))
        self.assertEqual(data["writes"][0]["delta_candidates"], [1, 3])

        server = MCPServer(q)
        server.ready, server.version = True, "2025-06-18"
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "inspect_field",
                              "arguments": {"field": "x.v", "limit": 1, "offset": 0}}}
        page = server.handle(request)["result"]["structuredContent"]["data"]
        self.assertEqual((page["total"], page["next_offset"]), (2, 1))
        self.assertEqual(page["writes"][0], data["writes"][0])
        request["id"] = 2
        request["params"]["arguments"]["offset"] = 1
        page2 = server.handle(request)["result"]["structuredContent"]["data"]
        self.assertEqual((page2["total"], page2["warning_count"], page2["next_offset"]),
                         (2, 1, None))
        self.assertEqual(page2["writes"][0]["delta"], -2)

        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["query", str(self.root), "--action", "field",
                                   "--field", "x.v", "--no-json"]), 0)
        cli = stream.getvalue()
        self.assertIn("减去负数", cli)
        self.assertIn("候选 +1 / +3", cli)
        self.assertIn("x.v -= flag ? -1 : -3", cli)

        html = render_field(q.payload, "x.v")
        self.assertIn("候选 +1 / +3", html)
        self.assertIn("减去负数", html)

        # Legacy snapshot: rows from an older analyzer lack new keys and must
        # still render safely without inventing a final clamped value.
        old = copy.deepcopy(q.payload)
        for edge in old["data_edges"]:
            if edge.get("dkind") == "write" and edge.get("expr", "").startswith("x.v"):
                edge["inspection"] = {
                    "operator": "=", "column": 2, "operation": "assign",
                    "delta": None, "warning": None,
                }
        old_rows = field_rows(old, "x.v")
        self.assertEqual(len(old_rows), 2)
        old_html = render_field(old, "x.v")
        self.assertIn("动态 / 未推导", old_html)

        # Old bounded evidence keeps the operand separate from an unproven result.
        old_bounded = copy.deepcopy(q.payload)
        for edge in old_bounded["data_edges"]:
            if edge.get("dkind") == "write" and edge.get("expr", "").startswith("x.v"):
                edge["inspection"] = {
                    "operator": "=", "column": 2, "operation": "assign",
                    "delta": None, "warning": None, "bounded": True, "operand": -4,
                }
        bounded_html = render_field(old_bounded, "x.v")
        self.assertIn("限幅前 -4（结果未知）", bounded_html)
        self.assertNotIn("写入　= -4", bounded_html)
        snap = self.root / "old.json"
        snap.write_text(json.dumps(old_bounded), encoding="utf-8")
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["query", str(snap), "--snapshot",
                                   "--action", "field", "--field", "x.v", "--no-json"]), 0)
        self.assertIn("限幅前 -4（结果未知）", stream.getvalue())

    def test_independent_ast_audit_has_no_miss_or_duplicate(self):
        files = {
            "a.js": """const top = { value: 0 }
top.value = 1
export class C {
  constructor() {
    this.size = 0
    this.nested.value = 2
  }
  run(list) {
    list.forEach((item) => { item.count += 3 })
    this.size = this.size + 4
  }
}
export function plain(items) {
  items.map((item) => item.count = 5)
  function inner() { items.ready = true }
  inner()
}
""",
            "b.vue": """<script setup>
import { ref, watch } from 'vue'
const box = { w: 0, h: 0 }
const state = ref(0)
watch(state, (value) => {
  box.w = value
  box.h = box.h + 1
})
const resize = (event) => { box.w = 6 }
window.addEventListener('resize', resize)
</script>""",
        }
        for name, text in files.items():
            self.put(name, text)
        payload = self.query().payload
        collected = []
        attrs = {n["id"]: n for n in payload["data_nodes"] if n.get("kind") == "attr"}
        for edge in payload["data_edges"]:
            if edge.get("dkind") != "write":
                continue
            target = attrs.get(edge["target"])
            if not target:
                continue
            info = edge.get("inspection") or {}
            collected.append((target["file"], edge["lineno"], edge["expr"],
                              target["label"], info.get("column")))

        raw = []
        for name, text in files.items():
            lang = name.rsplit(".", 1)[-1]
            blocks = extract_script_blocks(text, lang, [])
            for source, base, block_lang in blocks:
                tree = parse_js(source, block_lang)
                stack = [tree]
                while stack:
                    node = stack.pop()
                    if getattr(node, "type", "") in ("AssignmentExpression", "UpdateExpression"):
                        target = node.left if node.type == "AssignmentExpression" else node.argument
                        if getattr(target, "type", "") == "MemberExpression":
                            path = member_path(target)
                            if path:
                                raw.append((name, node.loc.start.line + base - 1,
                                            node._write_text, path, node.loc.start.column))
                    stack.extend(_children(node))

        self.assertEqual(Counter(raw), Counter(collected))
        self.assertEqual(Counter(raw), Counter(set(raw)))
        self.assertEqual(len(collected), len(set(
            (f, l, e, p, c) for f, l, e, p, c in collected)))


if __name__ == "__main__":
    unittest.main()
