"""impact（上游影响面）与 graph --impact 聚焦子图的回归测试。

纯标准库 unittest；与 test_query / test_query_usability 的用例不重复。
运行：PYTHONPATH=<repo>/src python -m unittest tests.test_impact
"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.cli import main
from makotrace.graph import build_payload, focus_payload
from makotrace.query import GraphQuery, QueryError

PROJECT = {
    "lib.py": (
        "def helper(x):\n"
        "    return x + 1\n"
    ),
    "app.py": (
        "from lib import helper\n\n\n"
        "def middle(v):\n"
        "    return helper(v)\n\n\n"
        "def top():\n"
        "    return middle(1)\n"
    ),
    "tests/test_app.py": (
        "from lib import helper\n\n\n"
        "def test_helper():\n"
        "    return helper(1, 2)\n"
    ),
}

DIRECT_CALLERS = {"app.py::middle", "tests/test_app.py::test_helper"}


def build(files):
    root = Path(tempfile.mkdtemp())
    for rel, src in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(src, encoding="utf-8")
    payload = build_payload(build_call_graph(root))
    return root, payload, GraphQuery(payload)


class TestImpactQuery(unittest.TestCase):
    def test_lists_upstream_call_sites_with_distance(self):
        _root, _payload, query = build(PROJECT)
        data = query.impact("lib.py::helper")
        by_caller = {site["caller"]: site for site in data["call_sites"]}
        self.assertIn("app.py::middle", by_caller)
        self.assertIn("tests/test_app.py::test_helper", by_caller)
        # 两跳：top -> middle -> helper
        self.assertIn("app.py::top", by_caller)
        self.assertEqual(by_caller["app.py::middle"]["distance"], 1)
        self.assertEqual(by_caller["app.py::top"]["distance"], 2)
        self.assertEqual(data["summary"]["call_sites"], 3)
        self.assertEqual(data["symbol"]["id"], "lib.py::helper")

    def test_hops_limit_excludes_far_callers(self):
        _root, _payload, query = build(PROJECT)
        data = query.impact("lib.py::helper", hops=1)
        self.assertEqual({site["caller"] for site in data["call_sites"]}, DIRECT_CALLERS)

    def test_argument_count_warning(self):
        _root, _payload, query = build(PROJECT)
        data = query.impact("lib.py::helper", confidence="all")
        by_caller = {site["caller"]: site for site in data["call_sites"]}
        # tests 里传 2 个实参，helper 只有 1 个形参 -> 数量硬性不匹配
        self.assertIn("too_many_arguments", by_caller["tests/test_app.py::test_helper"]["warnings"])
        self.assertIn("argument_mismatch", by_caller["tests/test_app.py::test_helper"]["warnings"])
        self.assertNotIn("too_many_arguments", by_caller["app.py::middle"]["warnings"])

    def test_python_signature_check_handles_defaults_varargs_keywords_and_methods(self):
        project = {
            "lib.py": (
                "def defaults(a, b=2):\n    return a + b\n"
                "def variadic(a, *args, **kwargs):\n    return a\n"
                "def keyword_only(a, *, required, optional=3):\n    return a\n"
                "class Box:\n    def put(self, value):\n        return value\n"
            ),
            "app.py": (
                "from lib import defaults, variadic, keyword_only, Box\n"
                "def run(items):\n"
                "    defaults(1)\n"
                "    variadic(1, 2, 3, extra=4)\n"
                "    keyword_only(1)\n"
                "    box = Box()\n"
                "    box.put(1)\n"
            ),
        }
        _root, _payload, query = build(project)
        defaults = query.impact("lib.py::defaults")["call_sites"][0]
        variadic = query.impact("lib.py::variadic")["call_sites"][0]
        keyword_only = query.impact("lib.py::keyword_only")["call_sites"][0]
        method = query.impact("lib.py::Box.put", confidence="all")["call_sites"][0]
        self.assertEqual(defaults["argument_check"]["status"], "compatible")
        self.assertEqual(variadic["argument_check"]["status"], "compatible")
        self.assertEqual(keyword_only["argument_check"]["status"], "incompatible")
        self.assertIn("missing_required_arguments", keyword_only["argument_check"]["reasons"])
        self.assertEqual(method["argument_check"]["status"], "compatible")

    def test_python_unpacking_is_indeterminate_and_js_extra_args_are_allowed(self):
        python_project = {
            "lib.py": "def fixed(a):\n    return a\n",
            "app.py": "from lib import fixed\ndef run(xs):\n    return fixed(*xs)\n",
        }
        _root, _payload, query = build(python_project)
        site = query.impact("lib.py::fixed")["call_sites"][0]
        self.assertEqual(site["argument_check"]["status"], "indeterminate")
        self.assertNotIn("argument_mismatch", site["warnings"])

        _root, _payload, query = build({
            "lib.py": "def fixed(a):\n    return a\n",
            "app.py": "from lib import fixed\ndef run(values):\n    return fixed(**values)\n",
        })
        site = query.impact("lib.py::fixed")["call_sites"][0]
        self.assertEqual(site["args"], ["**values"])
        self.assertEqual(site["argument_check"]["status"], "indeterminate")

        try:
            _root, _payload, query = build({
                "app.js": "function target(a) { return a }\nfunction run() { return target(1, 2) }\n",
            })
        except Exception as exc:
            self.skipTest("optional JavaScript parser unavailable: %s" % exc)
        site = query.impact("app.js::target")["call_sites"][0]
        self.assertEqual(site["argument_check"]["status"], "not_checked")
        self.assertNotIn("argument_mismatch", site["warnings"])

    def test_test_directory_flagged(self):
        _root, _payload, query = build(PROJECT)
        data = query.impact("lib.py::helper", confidence="all")
        by_caller = {site["caller"]: site for site in data["call_sites"]}
        self.assertTrue(by_caller["tests/test_app.py::test_helper"]["is_test"])
        self.assertFalse(by_caller["app.py::middle"]["is_test"])
        self.assertEqual(data["summary"]["testing_call_sites"], 1)

    def test_unknown_symbol_raises(self):
        _root, _payload, query = build(PROJECT)
        with self.assertRaises(QueryError):
            query.impact("lib.py::nope")

    def test_symbol_without_callers(self):
        _root, _payload, query = build(PROJECT)
        data = query.impact("app.py::top")
        self.assertEqual(data["call_sites"], [])
        self.assertEqual(data["summary"]["call_sites"], 0)

    def test_lambda_wrapped_call_is_visible_to_impact(self):
        _root, _payload, query = build({
            "app.py": (
                "def target(value):\n    return value\n"
                "def factory():\n    return lambda value: target(value)\n"
            ),
        })
        site = query.impact("app.py::target")["call_sites"][0]
        self.assertEqual(site["caller"], "app.py::factory")
        self.assertIn("lambda 体内", site["note"])

    def test_result_stays_within_schema_budget(self):
        _root, _payload, query = build(PROJECT)
        result = query.run("impact", {"symbol": "lib.py::helper"})
        self.assertEqual(result["schema_version"], "makotrace.query.v1")
        self.assertIn("boundary", result)
        self.assertIn("not a runtime stack", result["data"]["note"])


class TestImpactCliAndFocus(unittest.TestCase):
    def _snapshot(self, payload):
        path = Path(tempfile.mkdtemp()) / "snap.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_cli_no_json_prints_human_summary(self):
        _root, payload, _query = build(PROJECT)
        snap = self._snapshot(payload)
        buf, err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf), redirect_stderr(err):
            code = main(["query", str(snap), "--snapshot", "--action", "impact",
                         "--symbol", "lib.py::helper", "--no-json"])
        self.assertEqual(code, 0, err.getvalue())
        out = buf.getvalue()
        self.assertIn("影响面 lib.py::helper", out)
        self.assertIn("app.py:5", out)          # middle 的调用点
        self.assertIn("middle", out)

    def test_cli_json_still_default(self):
        _root, payload, _query = build(PROJECT)
        snap = self._snapshot(payload)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["query", str(snap), "--snapshot", "--action", "impact",
                         "--symbol", "lib.py::helper"])
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["data"]["summary"]["call_sites"], 3)

    def test_cli_only_json_suppresses_human_text(self):
        _root, payload, _query = build(PROJECT)
        snap = self._snapshot(payload)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["query", str(snap), "--snapshot", "--action", "impact",
                         "--symbol", "lib.py::helper", "--only-json"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertTrue(out.lstrip().startswith("{"))
        self.assertNotIn("影响面", out)
        self.assertEqual(json.loads(out)["data"]["summary"]["call_sites"], 3)

    def test_cli_only_json_wins_over_no_json(self):
        _root, payload, _query = build(PROJECT)
        snap = self._snapshot(payload)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["query", str(snap), "--snapshot", "--action", "impact",
                         "--symbol", "lib.py::helper", "--no-json", "--only-json"])
        self.assertEqual(code, 0)
        self.assertTrue(buf.getvalue().lstrip().startswith("{"))

    def test_graph_only_json_prints_payload_without_hint(self):
        root, _payload, _query = build(PROJECT)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["graph", str(root), "--impact", "lib.py::helper", "--only-json"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        data = json.loads(out)
        self.assertIn("nodes", data)
        self.assertNotIn("双击用浏览器打开", out)
        self.assertEqual(data["meta"]["focus"]["symbol"], "lib.py::helper")

    def test_focus_payload_prunes_to_upstream(self):
        _root, payload, _query = build(PROJECT)
        focused = focus_payload(payload, "lib.py::helper", hops=1)
        ids = {node["id"] for node in focused["nodes"]}
        self.assertEqual(ids, {"lib.py::helper"} | DIRECT_CALLERS)
        self.assertTrue(all(e["source"] in ids and e["target"] in ids for e in focused["edges"]))
        self.assertEqual(focused["meta"]["focus"]["hops"], 1)
        self.assertLess(len(focused["nodes"]), len(payload["nodes"]))

    def test_focus_payload_unknown_symbol(self):
        _root, payload, _query = build(PROJECT)
        with self.assertRaises(KeyError):
            focus_payload(payload, "lib.py::nope")

    def test_graph_cli_impact_writes_focused_html(self):
        root, _payload, _query = build(PROJECT)
        out = root / "impact.html"
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["graph", str(root), "--impact", "lib.py::helper", "--out", str(out)])
        self.assertEqual(code, 0)
        self.assertTrue(out.exists())
        text = out.read_text(encoding="utf-8")
        self.assertIn("lib.py::helper", text)
        self.assertIn("影响面聚焦", buf.getvalue())

    def test_graph_cli_impact_unknown_symbol_reports_error(self):
        root, _payload, _query = build(PROJECT)
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            code = main(["graph", str(root), "--impact", "lib.py::nope", "--out", str(root / "x.html")])
        self.assertEqual(code, 2)
        self.assertIn("没有符号", err.getvalue())


if __name__ == "__main__":
    unittest.main()
