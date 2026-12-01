"""可视化 payload 与 HTML 渲染测试（Week 3）。

纯标准库 unittest（pytest 也可直接运行）。
运行：python -m unittest tests.test_render
"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.cli import main
from makotrace.graph import build_payload
from makotrace.render import render_html, write_html


def build_graph(src_files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, src in src_files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(src, encoding="utf-8")
        return build_call_graph(root)


V1 = {
    "app.py": (
        "def g(n):\n"
        "    return n + 1\n"
        "\n"
        "def f(x):\n"
        "    return g(x)\n"
        "\n"
        "def gone():\n"
        "    return f(1)\n"
    )
}
V2 = {
    "app.py": (
        "def g(n):\n"
        "    return n + 2\n"          # g：修改
        "\n"
        "def f(x):\n"
        "    return g(x) + h(x)\n"    # f：修改，并新增对 h 的调用边
        "\n"
        "def h(x):\n"                 # h：新增
        "    return x * 2\n"
    )
}


class TestPayload(unittest.TestCase):
    def test_single_payload_shape(self):
        r = build_graph({
            "a.py": "def f(xs):\n    xs.append(1)\n    xs.append(2)\n    return helper(9)\n"
        })
        p = build_payload(r)
        self.assertEqual(p["meta"]["mode"], "single")
        ids = [n["id"] for n in p["nodes"]]
        self.assertEqual(ids, ["a.py::f"])
        ghosts = {g["label"]: g for g in p["ghosts"]}
        self.assertIn("xs.append", ghosts)
        self.assertEqual(ghosts["xs.append"]["count"], 2)   # 同名未定目标聚合
        self.assertIn("helper", ghosts)
        edge_targets = {e["target"] for e in p["edges"]}
        self.assertIn("ghost:xs.append", edge_targets)      # unresolved 边指向 ghost
        self.assertIn("ghost:helper", edge_targets)
        self.assertNotIn("a.py::f", edge_targets)           # f 自身不是任何边的目标（无 resolved 边）

    def test_single_payload_no_status_fields(self):
        r = build_graph(V1)
        p = build_payload(r)
        self.assertTrue(all(n["status"] is None for n in p["nodes"]))
        self.assertTrue(all(e["status"] is None for e in p["edges"]))

    def test_diff_statuses(self):
        old, new = build_graph(V1), build_graph(V2)
        p = build_payload(new, old)
        status = {n["id"]: n["status"] for n in p["nodes"]}
        self.assertEqual(status["app.py::g"], "modified")
        self.assertEqual(status["app.py::f"], "modified")
        self.assertEqual(status["app.py::h"], "added")
        self.assertEqual(status["app.py::gone"], "removed")   # 删除节点保留
        # 边：f→g 在两版都在（行号一致）→ unchanged；f→h 新增；gone→f 删除
        f_g = [e for e in p["edges"]
               if e["source"] == "app.py::f" and e["target"] == "app.py::g"]
        self.assertTrue(f_g and f_g[0]["status"] == "unchanged")
        f_h = [e for e in p["edges"]
               if e["source"] == "app.py::f" and e["target"] == "app.py::h"]
        self.assertTrue(f_h and f_h[0]["status"] == "added")
        gone = [e for e in p["edges"] if e["source"] == "app.py::gone"]
        self.assertTrue(gone and gone[0]["status"] == "removed")

    def test_class_ctor_gets_class_node(self):
        # 构造调用的边目标必须是已存在的节点（类补建为 class 节点）
        r = build_graph({
            "a.py": "class Thing:\n    pass\n\n\ndef make():\n    return Thing()\n"
        })
        p = build_payload(r)
        nodes = {n["id"]: n for n in p["nodes"]}
        self.assertIn("a.py::Thing", nodes)
        self.assertEqual(nodes["a.py::Thing"]["kind"], "class")
        node_ids = set(nodes)
        for e in p["edges"]:
            self.assertIn(e["target"], node_ids | {g["id"] for g in p["ghosts"]})

    def test_calls_demo_all_edge_targets_exist(self):
        r = build_call_graph(Path(__file__).resolve().parents[1] / "examples" / "calls_demo")
        p = build_payload(r)
        ids = {n["id"] for n in p["nodes"]} | {g["id"] for g in p["ghosts"]}
        for e in p["edges"]:
            self.assertIn(e["target"], ids, f"边目标缺失: {e}")

    def test_all_data_edge_endpoints_exist_for_unresolved_recv(self):
        r = build_graph({
            "a.py": "def main():\n    data = dict()\n    return data\n"
        })
        p = build_payload(r)
        ids = ({n["id"] for n in p["nodes"]} | {g["id"] for g in p["ghosts"]}
               | {d["id"] for d in p["data_nodes"]})
        self.assertTrue(p["data_edges"])
        for e in p["data_edges"]:
            self.assertIn(e["source"], ids, f"数据边 source 缺失: {e}")
            self.assertIn(e["target"], ids, f"数据边 target 缺失: {e}")

    def test_all_data_edge_endpoints_exist_in_diff_mode(self):
        old, new = build_graph(V1), build_graph(V2)
        p = build_payload(new, old)
        ids = ({n["id"] for n in p["nodes"]} | {g["id"] for g in p["ghosts"]}
               | {d["id"] for d in p["data_nodes"]})
        for e in p["data_edges"]:
            self.assertIn(e["source"], ids, f"数据边 source 缺失: {e}")
            self.assertIn(e["target"], ids, f"数据边 target 缺失: {e}")

    def test_diff_meta(self):
        old, new = build_graph(V1), build_graph(V2)
        p = build_payload(new, old)
        self.assertEqual(p["meta"]["mode"], "diff")
        self.assertEqual(p["meta"]["old_root"], old.root)


class TestRender(unittest.TestCase):
    def test_render_html_standalone(self):
        r = build_graph(V1)
        html = render_html(build_payload(r), title="测试<t>")
        self.assertIn("测试&lt;t&gt;", html)             # 标题中的特殊字符已转义
        self.assertIn("cytoscape", html.lower())          # Cytoscape 内嵌
        self.assertIn('const DATA = {"meta"', html)       # payload 内嵌
        self.assertNotIn("</script>\n</script>\n</script>", html)  # 占位符无残留破坏
        self.assertGreater(len(html), 300000)             # 单文件含内嵌库

    def test_write_html_creates_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = build_graph(V1)
            out = write_html(build_payload(r), Path(tmp) / "sub" / "g.html")
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 300000)

    def test_cli_graph_writes_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text(V1["app.py"], encoding="utf-8")
            out = root / "graph.html"
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["graph", str(root), "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertTrue(out.exists())
            self.assertIn("app.py::f", out.read_text(encoding="utf-8"))

    def test_cli_graph_diff_writes_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "v1").mkdir()
            (root / "v2").mkdir()
            (root / "v1" / "app.py").write_text(V1["app.py"], encoding="utf-8")
            (root / "v2" / "app.py").write_text(V2["app.py"], encoding="utf-8")
            out = root / "diff.html"
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["graph", str(root / "v2"), "--diff", str(root / "v1"),
                             "--out", str(out)])
            self.assertEqual(code, 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn('"status":"added"', text.replace(" ", ""))
            self.assertIn("app.py::gone", text)           # 删除项保留

    def test_cli_graph_json_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text(V1["app.py"], encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["graph", str(root), "--json"])
            self.assertEqual(code, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["meta"]["mode"], "single")
            self.assertIn("nodes", data)
            self.assertIn("edges", data)


if __name__ == "__main__":
    unittest.main()
