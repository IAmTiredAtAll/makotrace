"""V-1 修复测试：external 标注区分「已知外部/标准库」与「真·未知目标」。"""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.cli import main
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


class TestPythonExternal(unittest.TestCase):
    def test_stdlib_method_name_on_unknown_object_is_external(self):
        r = build({"a.py": "def f(box):\n    return box.get('k')\n"})
        e = edge(r, "box.get")
        self.assertEqual(e.confidence, "unresolved")
        self.assertTrue(e.external)
        self.assertIn("标准库清单", e.note)

    def test_mystery_method_on_unknown_object_is_not_external(self):
        r = build({"a.py": "def f(box):\n    return box.mystery()\n"})
        e = edge(r, "box.mystery")
        self.assertEqual(e.confidence, "unresolved")
        self.assertFalse(e.external)

    def test_from_import_external_module_is_external(self):
        r = build({"a.py": "from hashlib import sha256\n\n\ndef f():\n    return sha256()\n"})
        e = edge(r, "sha256")
        self.assertTrue(e.external)
        self.assertFalse(e.callee_id is not None)

    def test_import_module_attr_external(self):
        r = build({"a.py": "import json\n\n\ndef f():\n    return json.dumps({})\n"})
        e = edge(r, "json.dumps")
        self.assertTrue(e.external)

    def test_local_module_stays_internal(self):
        r = build({
            "b.py": "def g():\n    return 1\n",
            "a.py": "from b import g\n\n\ndef f():\n    return g()\n",
        })
        e = edge(r, "g")
        self.assertEqual(e.confidence, "resolved")
        self.assertFalse(e.external)

    def test_typed_possible_not_external(self):
        src = (
            "class Thing:\n"
            "    def act(self):\n"
            "        return 1\n"
            "\n"
            "def make():\n"
            "    t = Thing()\n"
            "    return t.act()\n"
        )
        r = build({"a.py": src})
        e = edge(r, "t.act")
        self.assertEqual(e.confidence, "possible")
        self.assertFalse(e.external)

    def test_summary_counts_external(self):
        r = build({
            "a.py": (
                "import json\n"
                "\n"
                "def f(box):\n"
                "    x = box.get(1)\n"
                "    y = box.mystery()\n"
                "    return json.dumps(x) + y\n"
            )
        })
        s = r.summary
        self.assertEqual(s["external"], 2)
        self.assertEqual(s["unresolved"], 3)

    def test_cli_shows_external_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text(
                "def f(box):\n    return box.get(1)\n", encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["calls", str(root)])
            self.assertEqual(code, 0)
            self.assertIn("已知外部 1", buf.getvalue())

    def test_payload_carries_external_and_ghost_marked(self):
        r = build({"a.py": "def f(box):\n    box.get(1)\n    box.get(2)\n    box.weird()\n"})
        p = build_payload(r)
        ext = [e for e in p["edges"] if e["target_raw"] == "box.get"]
        self.assertTrue(all(e["external"] for e in ext))
        weird = [e for e in p["edges"] if e["target_raw"] == "box.weird"]
        self.assertFalse(weird[0]["external"])
        ghosts = {g["label"]: g for g in p["ghosts"]}
        self.assertTrue(ghosts["box.get"]["external"])       # 全部入边 external → ghost 外部
        self.assertFalse(ghosts["box.weird"]["external"])


@unittest.skipUnless(HAS_TS, "需要可选依赖 tree-sitter")
class TestJSExternal(unittest.TestCase):
    def test_vue_import_and_builtin_methods(self):
        src = (
            "<script>\n"
            "import { ref } from 'vue'\n"
            "export default {\n"
            "  setup() {\n"
            "    const a = ref(1)\n"
            "    const xs = []\n"
            "    xs.push(1)\n"
            "    xs.zork(2)\n"
            "    uni.request({})\n"
            "    return { a }\n"
            "  }\n"
            "}\n"
            "</script>\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "c.vue").write_text(src, encoding="utf-8")
            r = build_call_graph(root)
        e_ref = edge(r, "ref")
        self.assertTrue(e_ref.external)
        e_push = edge(r, "xs.push")
        self.assertTrue(e_push.external)
        e_zork = edge(r, "xs.zork")
        self.assertEqual(e_zork.confidence, "unresolved")
        self.assertFalse(e_zork.external)
        e_uni = edge(r, "uni.request")
        self.assertTrue(e_uni.external)
        self.assertGreaterEqual(r.summary["external"], 3)


if __name__ == "__main__":
    unittest.main()
