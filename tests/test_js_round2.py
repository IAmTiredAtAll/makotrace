"""JS Round 2 测试：结构化 guards（if / else / else-if / 三元 / 循环体 + 表达式级合并）。"""

import tempfile
import unittest
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.graph import build_payload

try:
    import tree_sitter  # noqa: F401
    import tree_sitter_javascript  # noqa: F401
    HAS_TS = True
except ImportError:
    HAS_TS = False


def build(src_files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, src in src_files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(src, encoding="utf-8")
        return build_call_graph(root)


def edge(result, raw):
    matches = [e for e in result.edges if e.target_raw == raw]
    assert matches, f"未找到目标为 {raw} 的边"
    return matches[0]


SRC = (
    "function target() { return 1 }\n"
    "\n"
    "function flow(flag, items) {\n"
    "  if (flag) {\n"               # L4
    "    target()\n"                # if positive
    "  } else {\n"
    "    target()\n"                # if negative
    "  }\n"
    "  if (flag) {\n"
    "    target()\n"                # if positive（第二组）
    "  } else if (!flag) {\n"
    "    target()\n"                # 外层 negative + 内层 positive
    "  }\n"
    "  const v = flag ? target() : target()\n"   # 三元 正/负
    "  for (let i = 0; i < 3; i++) {\n"
    "    target()\n"                # loop
    "  }\n"
    "  for (const x of items) {\n"
    "    target()\n"                # loop for-of
    "  }\n"
    "  while (flag) {\n"
    "    target()\n"                # loop while
    "  }\n"
    "  items?.push(target())\n"     # optional_chain + 参数在守卫内
    "  flag && target()\n"          # logical
    "  return v\n"
    "}\n"
)


@unittest.skipUnless(HAS_TS, "需要可选依赖 tree-sitter")
class TestStructuredGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = build({"app.js": SRC})

    def _target_edges(self):
        return [e for e in self.result.edges if e.callee_id == "app.js::target"]

    def test_if_positive_and_negative(self):
        pos = [e for e in self._target_edges()
               if e.guards and e.guards[-1]["kind"] == "if"
               and e.guards[-1]["branch"] == "positive"]
        neg = [e for e in self._target_edges()
               if e.guards and e.guards[-1]["kind"] == "if"
               and e.guards[-1]["branch"] == "negative"]
        self.assertGreaterEqual(len(pos), 2)
        self.assertGreaterEqual(len(neg), 1)
        g = pos[0].guards[-1]
        self.assertEqual(g["expr"], "flag")
        self.assertEqual(g["lineno"], 4)
        self.assertIn("为真时执行", g["text"])

    def test_else_if_produces_two_guards(self):
        chained = [e for e in self._target_edges()
                   if e.guards and len([g for g in e.guards if g["kind"] == "if"]) == 2]
        self.assertTrue(chained)
        kinds_branches = [(g["kind"], g["branch"]) for g in chained[0].guards]
        self.assertEqual(kinds_branches, [("if", "negative"), ("if", "positive")])

    def test_ternary_both_branches(self):
        tri = [e for e in self._target_edges() if e.guards and e.guards[-1]["kind"] == "ternary"]
        self.assertEqual(len(tri), 2)
        branches = sorted(g["branch"] for g in
                          (e.guards[-1] for e in tri))
        self.assertEqual(branches, ["negative", "positive"])

    def test_loop_kinds(self):
        loops = [e for e in self._target_edges() if e.guards and e.guards[-1]["kind"] == "loop"]
        self.assertGreaterEqual(len(loops), 3)
        exprs = [g["expr"] for e in loops for g in e.guards if g["kind"] == "loop"]
        self.assertTrue(any("i < 3" in x for x in exprs))
        self.assertTrue(any(x.startswith("遍历") for x in exprs))

    def test_optional_chain_inside_args_merges(self):
        merged = [e for e in self._target_edges()
                  if e.guards and any(g["kind"] == "optional_chain" for g in e.guards)]
        self.assertTrue(merged)

    def test_logical_short_circuit(self):
        logic = [e for e in self._target_edges()
                 if e.guards and e.guards[-1]["kind"] == "logical"]
        self.assertTrue(logic)
        self.assertIn("flag", logic[0].guards[-1]["expr"])

    def test_compat_conditional_and_condition(self):
        guarded = [e for e in self._target_edges() if e.guards]
        for e in guarded:
            self.assertTrue(e.conditional)
            self.assertTrue(e.condition)
            self.assertEqual(e.condition, "；".join(g["text"] for g in e.guards))

    def test_unconditional_call_has_no_guards(self):
        plain = build({"a.js": "function t() {}\nfunction f() {\n  t()\n  return 1\n}\n"})
        e = edge(plain, "t")
        self.assertFalse(e.conditional)
        self.assertIsNone(e.guards)

    def test_payload_carries_structured_guards(self):
        p = build_payload(self.result)
        guarded = [e for e in p["edges"] if e["guards"]]
        self.assertTrue(guarded)
        sample = guarded[0]["guards"][0]
        for key in ("kind", "expr", "branch", "lineno", "text"):
            self.assertIn(key, sample)
        # Python 侧边 guards 为空列表（JSON 形状一致）
        py = build_payload(build({"p.py": "def t():\n    return 1\n\n\ndef f():\n    return t()\n"}))
        py_edge = [e for e in py["edges"] if e["target_raw"] == "t"][0]
        self.assertEqual(py_edge["guards"], [])
        self.assertFalse(py_edge["conditional"])

    def test_callback_keeps_its_own_guards(self):
        r = build({"items.js": """
            function save(item) {}
            function sync(items) {
                items.forEach(item => {
                    if (item.ready) save(item)
                })
            }
        """})
        self.assertFalse(r.errors)
        calls = [e for e in r.edges if e.target_raw == "save"]
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].conditional)
        self.assertTrue(any(g["kind"] == "if" and "item.ready" in g["expr"]
                            for g in calls[0].guards))


if __name__ == "__main__":
    unittest.main()
