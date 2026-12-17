"""JS / Vue / TS 基础数据流测试（对应 docs/GLM_VUE_DATAFLOW_TASK.md）。

覆盖：同/跨文件传参、return/recv、作用域隔离、默认/rest/展开/解构边界、
`.value` 读写、Vue/HTML 原行号、TS 类型不当值、未知目标可信度、端点存在性、
收集参数缺省时的旧行为兼容。
"""

import tempfile
import unittest
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.js_adapter import HAS_JS_PARSER, analyze_js_units
from makotrace.model import CallGraphResult

try:
    import tree_sitter  # noqa: F401
    import tree_sitter_javascript  # noqa: F401
    HAS_TS = True
except ImportError:
    HAS_TS = False

requires_js = unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")


def build(src_files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, src in src_files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(src, encoding="utf-8")
        return build_call_graph(root)


def dnodes(r, suffix):
    return [n for n in r.data_nodes if n.id.endswith(suffix)]


def dedges(r, kind, source_suffix=None, target_suffix=None):
    return [e for e in r.data_edges
            if e.kind == kind
            and (source_suffix is None or e.source.endswith(source_suffix))
            and (target_suffix is None or e.target.endswith(target_suffix))]


@requires_js
class TestWriteReadReturnRecv(unittest.TestCase):
    def test_var_write_and_read(self):
        r = build({"a.js": "function f(n) {\n  const x = n + 1\n  return x\n}\n"})
        w = dedges(r, "write", "a.js::f", "$var:x")
        self.assertTrue(w and "x = n + 1" in w[0].expr)
        reads = dedges(r, "read", "$param:n")
        self.assertEqual(len(reads), 1)
        ret = dedges(r, "return", "a.js::f", "$ret:return")
        self.assertTrue(ret and ret[0].expr == "return x")

    def test_recv_resolved_and_unresolved(self):
        r = build({"a.js": (
            "function load() { return 1 }\n"
            "function main(cb) {\n"
            "  const a = load()\n"
            "  const b = cb()\n"
            "  return a + b\n"
            "}\n"
        )})
        ok = dedges(r, "recv", "a.js::load", "$var:a")
        self.assertTrue(ok and ok[0].confidence == "resolved")
        unk = [e for e in r.data_edges
               if e.kind == "recv" and e.target.endswith("$var:b")]
        self.assertTrue(unk and unk[0].confidence == "unresolved")
        self.assertIn("$call:cb", unk[0].source)          # 真实占位节点，不是悬空 id
        self.assertIn(dnodes(r, "$call:cb")[0].id, {n.id for n in r.data_nodes})

    def test_return_of_call_no_read_edges(self):
        r = build({"a.js": "function g() { return 1 }\nfunction f() { return g() }\n"})
        # return 表达式是调用：只有 return 边，不重复记读取
        self.assertEqual(dedges(r, "read", "$param"), [])

    def test_update_expression_write_and_read(self):
        r = build({"a.js": "function f(count) {\n  count++\n  return count\n}\n"})
        self.assertTrue(dedges(r, "write", "a.js::f", "$param:count") or
                        dedges(r, "write", "a.js::f", "$var:count"))


@requires_js
class TestValueAttr(unittest.TestCase):
    def test_value_write_read_update(self):
        r = build({"a.js": (
            "function f(total) {\n"
            "  total.value = 1\n"
            "  const v = total.value\n"
            "  total.value++\n"
            "  return v\n"
            "}\n"
        )})
        attr_id = [n.id for n in r.data_nodes if n.id.endswith("$attr:total.value")]
        self.assertEqual(len(attr_id), 1)
        self.assertTrue(dedges(r, "write", "a.js::f", "$attr:total.value"))
        self.assertTrue(dedges(r, "read", "$attr:total.value"))
        node = dnodes(r, "$attr:total.value")[0]
        self.assertIn(".value", node.note)

    def test_recv_into_value_attr(self):
        r = build({"a.js": (
            "function load() { return 1 }\n"
            "function f(total) {\n  total.value = load()\n }\n"
        )})
        recv = dedges(r, "recv", "a.js::load", "$attr:total.value")
        self.assertTrue(recv and "total.value" in recv[0].expr)


@requires_js
class TestParamEdges(unittest.TestCase):
    def test_same_file_param_edge_and_param_map(self):
        r = build({"a.js": (
            "function g(n, m) { return n + m }\n"
            "function f(x) { return g(x, 2)\n }\n"
        )})
        edges = [e for e in r.data_edges
                 if e.kind == "param" and e.target == "a.js::g$param:n"]
        self.assertTrue(edges)
        self.assertEqual(edges[0].source, "a.js::f$param:x")
        self.assertEqual(edges[0].expr, "x → n")
        call_edge = [e for e in r.edges if e.target_raw == "g"][0]
        self.assertEqual(call_edge.param_map,
                         [{"param": "n", "arg": "x"}, {"param": "m", "arg": "2"}])

    def test_cross_file_param_edge(self):
        r = build({
            "util.js": "export function pad(n) { return n }\n",
            "app.js": "import { pad } from './util'\nexport function show(v) { return pad(v) }\n",
        })
        edges = [e for e in r.data_edges
                 if e.kind == "param" and e.target == "util.js::pad$param:n"]
        self.assertTrue(edges and edges[0].source == "app.js::show$param:v")

    def test_default_param_positional_ok(self):
        r = build({"a.js": "function g(a, b = 1) { return a }\nfunction f() { return g(5)\n}\n"})
        call_edge = [e for e in r.edges if e.target_raw == "g"][0]
        self.assertEqual(call_edge.param_map, [{"param": "a", "arg": "5"}])

    def test_rest_and_spread_kept_unknown(self):
        r = build({"a.js": (
            "function g(first, ...rest) { return first }\n"
            "function f(a, b, c) { return g(a, ...[b, c])\n }\n"
        )})
        call_edge = [e for e in r.edges if e.target_raw == "g"][0]
        self.assertEqual(call_edge.param_map[0], {"param": "first", "arg": "a"})
        # arg 缩写沿用全管线 _expr_repr 约定（与 CallEdge.args 一致）
        self.assertEqual(call_edge.param_map[1], {"param": "*", "arg": "...[...]"})
        # 展开后的实参不产生假 param 边
        fake = [e for e in r.data_edges
                if e.kind == "param" and e.target.endswith("$param:rest")]
        self.assertEqual(fake, [])

    def test_destructuring_param_position_skipped(self):
        r = build({"a.js": (
            "function g({ x }, y) { return y }\n"
            "function f() { return g({ x: 1 }, 2)\n }\n"
        )})
        call_edge = [e for e in r.edges if e.target_raw == "g"][0]
        self.assertEqual(call_edge.param_map, [{"param": "y", "arg": "2"}])

    def test_this_method_call_param_edge(self):
        r = build({"a.js": (
            "class Box {\n"
            "  add(item) { return item }\n"
            "  run(v) { return this.add(v) }\n"
            "}\n"
        )})
        edges = [e for e in r.data_edges
                 if e.kind == "param" and e.target == "a.js::Box.add$param:item"]
        self.assertTrue(edges and edges[0].source == "a.js::Box.run$param:v")


@requires_js
class TestScopeIsolation(unittest.TestCase):
    def test_same_name_locals_isolated(self):
        r = build({"a.js": (
            "function f() {\n  const x = 1\n  return x\n}\n"
            "function g() {\n  const x = 2\n  return x\n}\n"
        )})
        ids = {n.id for n in r.data_nodes if n.id.endswith("$var:x")}
        self.assertEqual(len(ids), 2)

    def test_nested_function_scope_not_merged(self):
        r = build({"a.js": (
            "function outer() {\n"
            "  function inner() {\n    const secret = 1\n    return secret\n  }\n"
            "  return inner()\n"
            "}\n"
        )})
        self.assertTrue(dnodes(r, "a.js::outer.inner$var:secret"))
        self.assertFalse(dnodes(r, "a.js::outer$var:secret"))
        # inner 的 return 归 inner
        self.assertTrue(dedges(r, "return", "a.js::outer.inner", "$ret:return"))

    def test_anonymous_callback_does_not_claim_parent_reads(self):
        r = build({"a.js": (
            "function f(base) {\n"
            "  return [1].map(function (it) { return base + it })\n"
            "}\n"
        )})
        reads = dedges(r, "read", "$param:base")
        # First version does not infer closure provenance or merge a callback
        # body's reads into the enclosing function.
        self.assertFalse([e for e in reads if e.target == "a.js::f"])
        self.assertFalse(dnodes(r, "a.js::f$var:it"))


@requires_js
class TestVueAndLines(unittest.TestCase):
    def test_vue_script_setup_flow_with_original_lines(self):
        r = build({"c.vue": (
            '<template><div/></template>\n'
            '<script setup>\n'
            'import { ref } from \'vue\'\n'
            'function calc(v) {\n'
            '  const doubled = v * 2\n'
            '  return doubled\n'
            '}\n'
            'const total = ref(0)\n'
            'total.value = calc(3)\n'
            '</script>\n'
        )})
        self.assertEqual(r.errors, [])
        w = dedges(r, "write", "c.vue::calc", "$var:doubled")
        self.assertTrue(w)
        self.assertEqual(w[0].lineno, 5)                    # 原文件行号（含模板偏移）
        # script setup 顶层散语句不属于任何函数符号，明确归到 `<module>`，
        # 不再混进 calc 或其他函数。
        top_writes = [e for e in r.data_edges
                      if e.kind == "write" and e.source == "c.vue::<module>"]
        self.assertTrue(top_writes)
        self.assertTrue(any(e.target == "c.vue::<module>$attr:total.value" and
                            e.lineno == 9 for e in top_writes))
        self.assertTrue(any(e.target == "c.vue::<module>$var:total" and
                            e.lineno == 8 for e in top_writes))
        # ref 是外部导入的边界说明见 RESULT 文档；calc 函数内的流程已完整

    def test_html_inline_script_lines(self):
        r = build({"p.html": (
            "<body>\n"
            '<script>\n'
            'function f(n) {\n'
            '  const y = n\n'
            '  return y\n'
            '}\n'
            '</script>\n'
            "</body>\n"
        )})
        w = dedges(r, "write", "p.html::f", "$var:y")
        self.assertTrue(w and w[0].lineno == 4)


@requires_js
class TestTSAndCompat(unittest.TestCase):
    def test_ts_typed_declaration_flow(self):
        r = build({"a.ts": (
            "function load(): number { return 1 }\n"
            "function f(): number {\n"
            "  const n: number = load()\n"
            "  return n\n"
            "}\n"
        )})
        self.assertEqual(r.errors, [])
        recv = dedges(r, "recv", "a.ts::load", "$var:n")
        self.assertTrue(recv and recv[0].confidence == "resolved")

    def test_collectors_omitted_keeps_old_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.js").write_text(
                "function g(n) { return n }\nfunction f() { return g(1)\n}\n",
                encoding="utf-8")
            entries = [(root / "a.js", "a.js", "js")]
            nodes, edges, errors = analyze_js_units(entries)
            self.assertEqual(errors, [])
            self.assertTrue(nodes and edges)
            self.assertIsNone(edges[0].param_map)          # 未启用收集器：旧三返回值行为

    def test_all_data_endpoints_exist(self):
        r = build({
            "b.js": "export function helper(n) {\n  return n\n}\n",
            "a.js": (
                "import { helper } from './b'\n"
                "function main(flag) {\n"
                "  const out = helper(flag)\n"
                "  if (flag) {\n    out.value = 1\n  }\n"
                "  return out\n"
                "}\n"
            ),
        })
        func_ids = {n.symbol_id for n in r.nodes}
        node_ids = {n.id for n in r.data_nodes}
        for e in r.data_edges:
            for endpoint in (e.source, e.target):
                self.assertIn(endpoint, func_ids | node_ids,
                              f"数据边端点缺失: {e}")


if __name__ == "__main__":
    unittest.main()


@requires_js
class TestReviewLockins(unittest.TestCase):
    """Codex 复核点（GLM_VUE_DATAFLOW_REVIEW）逐条锁定，防回归。"""

    def _r(self, files):
        return build(files)

    def test_review2_spread_then_positional_kept_unknown(self):
        # f(...xs, v)：spread 后 v 不能按下标配给第 2 形参
        r = self._r({"a.js": (
            "function g(a, b) { return a }\n"
            "function f(xs, v) { return g(...xs, v)\n }\n"
        )})
        call_edge = [e for e in r.edges if e.target_raw == "g"][0]
        self.assertEqual(call_edge.param_map,
                         [{"param": "*", "arg": "...xs"}])
        self.assertFalse([e for e in r.data_edges
                          if e.kind == "param" and e.target.endswith("$param:b")])

    def test_review3_arrow_implicit_return(self):
        r = self._r({"a.js": "const twice = (x) => x * 2\n"})
        ret = dedges(r, "return", "a.js::twice", "$ret:return")
        self.assertTrue(ret)
        self.assertIn("x * 2", ret[0].expr)
        self.assertIn("静态简化表达式", ret[0].note)
        self.assertTrue(dedges(r, "read", "a.js::twice$param:x"))

    def test_review4_callback_return_and_locals_not_leaked(self):
        r = self._r({"a.js": (
            "function f(n) {\n"
            "  [1].forEach(function (n) {\n"        # 回调形参与外层同名（遮蔽）
            "    const inner = n\n"
            "    return inner\n"
            "  })\n"
            "  return n\n"
            "}\n"
        )})
        # 回调的 return 不冒充父函数的 return：父函数只有一条 return 边
        parent_rets = [e for e in r.data_edges
                       if e.kind == "return" and e.source == "a.js::f"]
        self.assertEqual(len(parent_rets), 1)
        self.assertEqual(parent_rets[0].expr, "return n")
        # 回调局部声明不进父函数变量表
        self.assertFalse(dnodes(r, "a.js::f$var:inner"))
        # 闭包读取（对外层 n 的回调内引用）仍保留：读取走 _iter_refs 且跳过遮蔽形参
        reads = dedges(r, "read", "a.js::f$param:n")
        self.assertGreaterEqual(len(reads), 1)

    def test_review5_compound_assign_reads_old_value(self):
        r = self._r({"a.js": "function f(x, y) {\n  x += y\n  return x\n}\n"})
        # 复合赋值：读旧值（形参身份保持：读写都在 $param:x）
        reads = [e for e in r.data_edges
                 if e.kind == "read" and e.source == "a.js::f$param:x"]
        self.assertTrue(reads)
        writes = [e for e in r.data_edges
                  if e.kind == "write" and e.target == "a.js::f$param:x"]
        self.assertTrue(writes)

    def test_review5_decl_recv_names_real_target(self):
        r = self._r({"a.js": (
            "function load() { return 1 }\n"
            "function f() {\n  const a = load()\n  return a\n}\n"
        )})
        recv = dedges(r, "recv", "a.js::load")[0]
        self.assertEqual(recv.expr, "load(...) → a")

    def test_review6_recv_confidence_follows_call(self):
        # possible 调用（类型追踪）不因赋值升级为 resolved——用未解析场景锁定下界
        r = self._r({"a.js": (
            "function f(cb) {\n  const b = cb()\n  return b\n}\n"
        )})
        recv = [e for e in r.data_edges if e.kind == "recv"][0]
        self.assertEqual(recv.confidence, "unresolved")
