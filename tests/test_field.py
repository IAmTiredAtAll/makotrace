import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.cli import main
from makotrace.field_report import render_field
from makotrace.graph import build_payload
from makotrace.js_adapter import HAS_JS_PARSER
from makotrace.mcp_server import MCPServer
from makotrace.query import GraphQuery, QueryError


RULE = """import scale from './steps.json'
export function convert(mark) {
  const negative = mark[0] === '-'
  const size = scale['+'.repeat(mark.length)]
  return negative ? -size : size
}
"""
FIELD = "actor.needs.stress"


@unittest.skipUnless(HAS_JS_PARSER, "requires JS parser")
class TestField(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.put("steps.json", '{"++":3, "+":1}')
        self.put("rules.js", RULE)

    def put(self, path, text):
        (self.root / path).write_text(text, encoding="utf-8")

    def scan(self, body):
        self.put("game.vue", "<script setup>\nimport {convert as step} from './rules.js'\n" + body + "\n</script>")
        graph = build_call_graph(self.root)
        self.assertFalse(graph.errors, graph.errors)
        return GraphQuery(build_payload(graph))

    def test_direction_and_provenance(self):
        q = self.scan("""function shower() {
  actor.needs.stress = Math.max(0, actor.needs.stress - step('--'))
  actor.needs.stress -= step('++')
  const change = step('-')
  actor.needs.stress = Math.max(0, Math.min(100, actor.needs.stress + change))
}""")
        data = q.inspect_field(FIELD)
        a, b, c = data["writes"]
        self.assertEqual(data["warning_count"], 1)
        self.assertEqual([r["delta"] for r in (a, b, c)], [3, -3, -1])
        self.assertEqual((a["lineno"], a["config"], a["callee"]), (4, "steps.json", "rules.js::convert"))
        self.assertTrue(a["bounded"])
        self.assertEqual(c["via_line"], 6)
        self.assertEqual(a["warning"], "subtract_negative")

    def test_same_line_and_dynamic(self):
        q = self.scan("""function f(x) {
 actor.needs.stress = 2; actor.needs.stress += 2; --actor.needs.stress; actor.needs.stress++
 actor.needs[x] = 10; actor.needs.stress = x; actor.needs.stress *= 3
}""")
        rows = q.inspect_field(FIELD)["writes"]
        self.assertEqual([r["delta"] for r in rows], [None, 2, -1, 1, None, None])
        self.assertEqual(rows[0]["operand"], 2)
        self.assertEqual(rows[2]["expr"], "--actor.needs.stress")
        self.assertEqual(len({r["column"] for r in rows[:4]}), 4)
        self.assertEqual(q.inspect_field("needs.stress")["total"], 0)
        self.assertEqual(q.inspect_field(FIELD, file="other.vue")["total"], 0)

    def test_unknown_and_shadowed(self):
        q = self.scan("""function f(step) { actor.needs.stress -= step('--') }
function g(x) {
 const k = -2
 { const k = x; actor.needs.stress -= k }
 actor.needs.stress -= step(x)
 actor.needs.stress -= step('---')
 actor.needs.stress -= step('mixed')
}""")
        rows = q.inspect_field(FIELD)["writes"]
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(r["delta"] is None for r in rows))

    def test_scope_and_nested_writes(self):
        q = self.scan("""function f() {
 const v = actor.needs.stress++
 function other() { actor.needs.stress = 10 }
 return actor.needs.stress = 0
}
const bump = () => actor.needs.stress++""")
        self.assertEqual([r["symbol"].split("::")[-1] for r in q.inspect_field(FIELD)["writes"]],
                         ["f", "f.other", "f", "bump"])

    def test_config_fence_and_changed_converter(self):
        self.put("rules.js", RULE.replace("return negative", "log(); return negative"))
        body = "function f() { actor.needs.stress -= step('--') }"
        self.assertIsNone(self.scan(body).inspect_field(FIELD)["writes"][0]["delta"])
        self.put("rules.js", RULE)
        self.put("steps.json", '{"++":true}')
        self.assertIsNone(self.scan(body).inspect_field(FIELD)["writes"][0]["delta"])
        self.put("steps.json", '{"++":3}')
        self.put("rules.js", RULE.replace("./steps.json", "../steps.json"))
        sub = self.root / "src"
        sub.mkdir()
        self.root = sub
        self.put("rules.js", RULE.replace("./steps.json", "../steps.json"))
        self.assertIsNone(self.scan(body).inspect_field(FIELD)["writes"][0]["delta"])

    def test_diff_snapshot_numeric_change(self):
        self.scan("function f() { actor.needs.stress -= step('--') }")
        old = build_call_graph(self.root)
        self.put("steps.json", '{"++":5}')
        q = GraphQuery(build_payload(build_call_graph(self.root), old))
        self.assertEqual(q.inspect_field(FIELD, version="old")["writes"][0]["delta"], 3)
        self.assertEqual(q.inspect_field(FIELD)["writes"][0]["delta"], 5)

    def test_direct_lookup_and_parameter(self):
        self.put("rules.js", "import cfg from './steps.json'; export function convert(key){return cfg[key]}")
        q = self.scan("function pass(x){} function f() { actor.needs.stress += step('++'); pass(actor.needs.stress) }")
        self.assertEqual(q.inspect_field(FIELD)["writes"][0]["delta"], 3)
        self.assertTrue(any(e["dkind"] == "param" and e["source"].endswith("$attr:" + FIELD)
                            for e in q.payload["data_edges"]))

    def test_bounded_mcp_and_html(self):
        q = self.scan("function f(){ actor.needs.stress = '<img onerror=bad>'; actor.needs.stress -= -1 }")
        server = MCPServer(q)
        server.ready, server.version = True, "2025-06-18"
        result = server.handle({"jsonrpc":"2.0", "id":1, "method":"tools/call",
                                "params":{"name":"inspect_field", "arguments":{"field":FIELD, "limit":1}}})
        page = result["result"]["structuredContent"]["data"]
        self.assertEqual((page["total"], page["next_offset"]), (2, 1))
        with self.assertRaises(QueryError):
            q.run("inspect_field", {"field":FIELD, "limit":101})
        html = render_field(q.payload, FIELD)
        self.assertNotIn("<img onerror", html)
        self.assertIn("&lt;img", html)
        self.assertEqual(html.count("<details "), 2)
        self.assertIn("减去负数 1", html)

    def test_cli_snapshot(self):
        q = self.scan("function f() { actor.needs.stress -= step('--') }")
        snap, out = self.root / "snap.json", self.root / "report.html"
        self.put("snap.json", json.dumps(q.payload))
        self.put("steps.json", '{"++":9}')
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["query", str(snap), "--snapshot", "--action", "field", "--field", FIELD]), 0)
        self.assertEqual(json.loads(stream.getvalue())["data"]["writes"][0]["delta"], 3)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["inspect", str(snap), "--snapshot", "--field", FIELD, "--out", str(out)]), 0)
        self.assertIn("推导返回 -3", out.read_text(encoding="utf-8"))

