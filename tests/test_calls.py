"""调用图测试：目标解析、三档可信度、跨文件导入、诚实边界。

纯标准库 unittest（pytest 也可直接运行）。
运行：python -m unittest tests.test_calls
"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.cli import main

DEMO = Path(__file__).resolve().parents[1] / "examples" / "calls_demo"


def build(src_files):
    """在临时目录里写入 {相对路径: 源码} 并构建调用图。"""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, src in src_files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(src, encoding="utf-8")
        return build_call_graph(root)


def find_edge(result, caller_suffix, raw):
    matches = [e for e in result.edges
               if e.caller_id.endswith("::" + caller_suffix) and e.target_raw == raw]
    if not matches:
        raise AssertionError(
            f"未找到边 {caller_suffix} -> {raw}；现有: "
            f"{[(e.caller_id, e.target_raw) for e in result.edges]}")
    return matches[0]


class TestResolve(unittest.TestCase):
    def test_direct_call_resolved_with_args_and_lineno(self):
        r = build({"app.py": "def helper(x):\n    return x\n\n\ndef main():\n    return helper(1)\n"})
        e = find_edge(r, "main", "helper")
        self.assertEqual(e.callee_id, "app.py::helper")
        self.assertEqual(e.confidence, "resolved")
        self.assertEqual(e.args, ["1"])
        self.assertEqual(e.lineno, 6)

    def test_self_method_resolved_and_missing_unresolved(self):
        src = (
            "class C:\n"
            "    def act(self):\n"
            "        return 1\n"
            "\n"
            "    def run(self):\n"
            "        self.act()\n"
            "        self.missing()\n"
        )
        r = build({"app.py": src})
        ok = find_edge(r, "C.run", "self.act")
        self.assertEqual(ok.callee_id, "app.py::C.act")
        self.assertEqual(ok.confidence, "resolved")
        bad = find_edge(r, "C.run", "self.missing")
        self.assertIsNone(bad.callee_id)
        self.assertEqual(bad.confidence, "unresolved")

    def test_from_import_cross_file(self):
        r = build({
            "b.py": "def f(a):\n    return a\n",
            "a.py": "from b import f\n\n\ndef x():\n    return f(2)\n",
        })
        e = find_edge(r, "x", "f")
        self.assertEqual(e.callee_id, "b.py::f")
        self.assertEqual(e.confidence, "resolved")

    def test_import_module_attr_cross_file(self):
        r = build({
            "b.py": "def f():\n    return 1\n",
            "a.py": "import b\n\n\ndef x():\n    return b.f()\n",
        })
        e = find_edge(r, "x", "b.f")
        self.assertEqual(e.callee_id, "b.py::f")
        self.assertEqual(e.confidence, "resolved")

    def test_external_import_marked_unresolved_with_note(self):
        r = build({"a.py": "from os.path import join\n\n\ndef x(p):\n    return join(p, 'y')\n"})
        e = find_edge(r, "x", "join")
        self.assertEqual(e.confidence, "unresolved")
        self.assertIn("不在本项目内", e.note)

    def test_parameter_call_unresolved(self):
        r = build({"a.py": "def run(cb):\n    return cb(1)\n"})
        e = find_edge(r, "run", "cb")
        self.assertEqual(e.confidence, "unresolved")
        self.assertIsNone(e.callee_id)

    def test_builtins_skipped(self):
        r = build({"a.py": "def m(items):\n    print(len(items))\n    return m(items)\n"})
        raws = [e.target_raw for e in r.edges]
        self.assertNotIn("print", raws)
        self.assertNotIn("len", raws)
        self.assertIn("m", raws)   # 递归调用可解析为自身

    def test_class_constructor_edge(self):
        r = build({"a.py": "class Thing:\n    pass\n\n\ndef make():\n    return Thing()\n"})
        e = find_edge(r, "make", "Thing")
        self.assertEqual(e.target_kind, "class")
        self.assertEqual(e.callee_id, "a.py::Thing")
        self.assertEqual(e.confidence, "resolved")

    def test_lambda_body_call_belongs_to_nearest_named_function(self):
        r = build({"a.py": "def helper(v):\n    return v\n\n\ndef m(xs):\n    return list(map(lambda v: helper(v), xs))\n"})
        edge = find_edge(r, "m", "helper")
        self.assertEqual(edge.callee_id, "a.py::helper")
        self.assertEqual(edge.confidence, "resolved")
        self.assertIn("lambda 体内", edge.note)
        self.assertFalse(any(e.kind == "param" for e in r.data_edges))

    def test_nested_function_edges_belong_to_nested_symbol(self):
        src = (
            "def helper():\n"
            "    return 1\n"
            "\n"
            "def outer():\n"
            "    def inner():\n"
            "        return helper()\n"
            "    return inner\n"
        )
        r = build({"a.py": src})
        inner = find_edge(r, "outer.inner", "helper")
        self.assertEqual(inner.callee_id, "a.py::helper")
        outer_edges = [e for e in r.edges if e.caller_id == "a.py::outer"]
        self.assertEqual(outer_edges, [])

    def test_call_args_including_kwargs(self):
        r = build({"a.py": "def f(a, b=0):\n    return a + b\n\n\ndef x():\n    return f(1, b=2)\n"})
        e = find_edge(r, "x", "f")
        self.assertEqual(e.args, ["1", "b=2"])

    def test_call_args_preserve_keyword_unpacking(self):
        r = build({"a.py": "def f(**kwargs):\n    return kwargs\n\n\ndef x(values):\n    return f(**values)\n"})
        e = find_edge(r, "x", "f")
        self.assertEqual(e.args, ["**values"])


class TestCallsDemo(unittest.TestCase):
    def test_demo_graph_resolutions(self):
        r = build_call_graph(DEMO)
        self.assertEqual(r.errors, [])
        self.assertEqual(find_edge(r, "main", "parse_args").confidence, "resolved")
        self.assertEqual(
            find_edge(r, "main", "users.load_users").callee_id, "users.py::load_users")
        self.assertEqual(
            find_edge(r, "main", "make_adult_report").callee_id, "report.py::make_adult_report")
        self.assertEqual(
            find_edge(r, "make_adult_report", "find_adults").callee_id, "users.py::find_adults")
        self.assertEqual(find_edge(r, "filter_users", "predicate").confidence, "unresolved")
        ctor = find_edge(r, "make_adult_report", "Report")
        self.assertEqual(ctor.target_kind, "class")
        s = r.summary
        self.assertGreaterEqual(s["resolved"], 5)
        self.assertGreaterEqual(s["unresolved"], 5)

    def test_cli_calls_json(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["calls", str(DEMO), "--json"])
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertGreaterEqual(data["summary"]["resolved"], 5)
        self.assertGreaterEqual(data["edge_count"], 10)
        self.assertIn("edges", data)
        self.assertIn("nodes", data)

    def test_cli_calls_human_output(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["calls", str(DEMO)])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("app.py::main", out)
        self.assertIn("users.py::load_users", out)
        self.assertIn("[unresolved]", out)
        self.assertIn("[resolved]", out)


if __name__ == "__main__":
    unittest.main()
