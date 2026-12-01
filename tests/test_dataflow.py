"""数据流测试（Week 2 后半）：赋值/读写/返回/接收/传参/类型追踪。

纯标准库 unittest（pytest 也可直接运行）。
运行：python -m unittest tests.test_dataflow
"""

import tempfile
import unittest
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.cli import main
from makotrace.graph import build_payload

DEMO = Path(__file__).resolve().parents[1] / "examples" / "calls_demo"


def build(src_files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, src in src_files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(src, encoding="utf-8")
        return build_call_graph(root)


def dnodes(result, suffix):
    return [n for n in result.data_nodes if n.id.endswith(suffix)]


def dedges(result, kind, source_suffix=None, target_suffix=None):
    return [e for e in result.data_edges
            if e.kind == kind
            and (source_suffix is None or e.source.endswith(source_suffix))
            and (target_suffix is None or e.target.endswith(target_suffix))]


class TestDataflow(unittest.TestCase):
    def test_write_and_read_edges(self):
        r = build({"a.py": "def f(x):\n    y = x + 1\n    return y\n"})
        writes = dedges(r, "write", "a.py::f", "$var:y")
        self.assertTrue(writes and "y = x + 1" in writes[0].expr)
        reads = dedges(r, "read", "$param:x")
        self.assertEqual(len(reads), 1)          # x 在右值被读一次
        rets = dedges(r, "return")
        self.assertTrue(rets and rets[0].target.endswith("$ret:return"))

    def test_augassign(self):
        r = build({"a.py": "def f(total, n):\n    total += n\n    return total\n"})
        writes = dedges(r, "write", "a.py::f", "$var:total")
        self.assertTrue(writes)                   # 增强赋值也记为 write

    def test_recv_from_resolved_call(self):
        r = build({
            "a.py": (
                "def load():\n"
                "    return 1\n"
                "\n"
                "def main():\n"
                "    data = load()\n"
                "    return data\n"
            )
        })
        recvs = dedges(r, "recv", "a.py::load", "$var:data")
        self.assertTrue(recvs and recvs[0].confidence == "resolved")

    def test_recv_from_unresolved_call_has_a_real_source_node(self):
        r = build({"a.py": "def main():\n    data = dict()\n    return data\n"})
        recv = next(e for e in r.data_edges if e.kind == "recv")
        self.assertEqual(recv.confidence, "unresolved")
        self.assertIn(recv.source, {n.id for n in r.data_nodes})
        self.assertTrue(recv.source.endswith("$call:dict"))

    def test_attr_write_and_read(self):
        src = (
            "class Box:\n"
            "    def __init__(self):\n"
            "        self.items = []\n"
            "\n"
            "    def count(self):\n"
            "        snapshot = self.items\n"
            "        return snapshot\n"
        )
        r = build({"a.py": src})
        attr_id_suffix = "a.py::Box$attr:items"
        writes = [e for e in r.data_edges
                  if e.kind == "write" and e.target.endswith(attr_id_suffix)]
        self.assertTrue(writes and "self.items = []" in writes[0].expr)
        reads = [e for e in r.data_edges
                 if e.kind == "read" and e.source.endswith(attr_id_suffix)]
        self.assertTrue(reads)
        attr_nodes = dnodes(r, attr_id_suffix)
        self.assertEqual(len(attr_nodes), 1)      # 同类属性跨方法共享一个节点

    def test_param_nodes_created(self):
        r = build({"a.py": "class C:\n    def m(self, a, b=1):\n        return a\n"})
        ids = {n.id for n in r.data_nodes}
        self.assertIn("a.py::C.m$param:a", ids)
        self.assertIn("a.py::C.m$param:b", ids)
        self.assertNotIn("a.py::C.m$param:self", ids)   # 方法跳过 self

    def test_param_map_positional_and_keyword(self):
        r = build({
            "a.py": (
                "def g(a, b=0, *, c=0):\n"
                "    return a + b + c\n"
                "\n"
                "def f():\n"
                "    return g(1, b=2)\n"
            )
        })
        edge = [e for e in r.edges if e.target_raw == "g"][0]
        self.assertEqual(edge.param_map, [
            {"param": "a", "arg": "1"},
            {"param": "b", "arg": "2"},
        ])

    def test_param_map_skips_self_for_methods(self):
        src = (
            "class C:\n"
            "    def m(self, x):\n"
            "        return x\n"
            "\n"
            "def use(c):\n"
            "    return c.m(5)\n"
        )
        r = build({"a.py": src})
        # c.m 无法解析（c 来源未知），self 场景改用类内调用验证
        src2 = (
            "class C:\n"
            "    def m(self, x):\n"
            "        return x\n"
            "\n"
            "    def run(self):\n"
            "        return self.m(5)\n"
        )
        r2 = build({"a.py": src2})
        edge = [e for e in r2.edges if e.target_raw == "self.m"][0]
        self.assertEqual(edge.param_map, [{"param": "x", "arg": "5"}])

    def test_param_data_edge(self):
        r = build({
            "a.py": (
                "def g(n):\n"
                "    return n\n"
                "\n"
                "def f(v):\n"
                "    return g(v)\n"
            )
        })
        params = [e for e in r.data_edges
                  if e.kind == "param" and e.target == "a.py::g$param:n"]
        self.assertTrue(params)
        self.assertEqual(params[0].source, "a.py::f$param:v")
        self.assertEqual(params[0].expr, "v → n")

    def test_typed_method_call_is_possible(self):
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
        edge = [e for e in r.edges if e.target_raw == "t.act"][0]
        self.assertEqual(edge.confidence, "possible")
        self.assertEqual(edge.callee_id, "a.py::Thing.act")
        self.assertIn("构造", edge.note)

    def test_untracked_var_method_stays_unresolved(self):
        r = build({"a.py": "def f(cb):\n    x = cb()\n    return x.go()\n"})
        edge = [e for e in r.edges if e.target_raw == "x.go"][0]
        self.assertEqual(edge.confidence, "unresolved")


class TestDataflowDemo(unittest.TestCase):
    def test_calls_demo_dataflow(self):
        r = build_call_graph(DEMO)
        # report = Report(...) → report.add_row / report.render 升级为 possible
        add_row = [e for e in r.edges
                   if e.caller_id == "report.py::make_adult_report"
                   and e.target_raw == "report.add_row"][0]
        self.assertEqual(add_row.confidence, "possible")
        self.assertEqual(add_row.callee_id, "report.py::Report.add_row")
        # main 里 all_users = users.load_users(path) → 跨文件接收返回值
        recv = [e for e in r.data_edges
                if e.kind == "recv" and e.target == "app.py::main$var:all_users"]
        self.assertTrue(recv and recv[0].source == "users.py::load_users")
        # Report.__init__ 写类属性
        attr_writes = [e for e in r.data_edges
                       if e.kind == "write" and "$attr:rows" in e.target]
        self.assertTrue(attr_writes)
        ds = r.data_summary
        self.assertGreater(ds["data_nodes"], 8)
        self.assertGreater(ds["write"] + ds["read"] + ds["return"] + ds["recv"] + ds["param"], 10)

    def test_payload_contains_data_flow(self):
        r = build_call_graph(DEMO)
        p = build_payload(r)
        self.assertTrue(p["data_nodes"])
        self.assertTrue(p["data_edges"])
        kinds = {e["dkind"] for e in p["data_edges"]}
        self.assertIn("write", kinds)
        self.assertIn("param", kinds)

    def test_cli_calls_mentions_dataflow(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["calls", str(DEMO)])
        self.assertEqual(code, 0)
        self.assertIn("数据流", buf.getvalue())
        self.assertIn("数据节点", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
