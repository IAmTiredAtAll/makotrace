"""Round 1 回归：类表达式、私有方法、类字段/静态块初始化调用。

验收口径：
- `const C = class {}` 用变量名登记类符号，`new C()` 能解析；
- 私有方法保留 `#name`，只在所属类内解析，同名私有方法不跨类串线；
- 实例字段初始化与静态字段/静态块分别落在 `C.<instance_init>` / `C.<static_init>`，
  不硬塞进某个普通方法；`this` 在两类初始化里分别按实例/静态上下文解析。
"""

import tempfile
import unittest
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.graph import build_payload
from makotrace.js_parser import HAS_JS_PARSER


def build(files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, source in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        return build_call_graph(root)


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestClassExpressions(unittest.TestCase):
    def test_variable_named_class_expression_gets_a_class_symbol(self):
        result = build({"app.js": "const C = class { m() {} };\n"
                                  "function make() { return new C(); }\n"})
        self.assertEqual(result.errors, [])
        self.assertIn("app.js::C.m", {n.symbol_id for n in result.nodes})
        edge = next(e for e in result.edges if e.target_raw == "C")
        self.assertEqual((edge.callee_id, edge.target_kind, edge.confidence),
                         ("app.js::C", "class", "resolved"))
        payload = build_payload(result)
        self.assertIn("app.js::C", {node["id"] for node in payload["nodes"]})

    def test_internal_class_expression_name_does_not_leak_to_outer_scope(self):
        result = build({"app.js": "const C = class Inner { m() {} };\n"
                                  "function ok() { return new C(); }\n"
                                  "function bad() { return new Inner(); }\n"})
        edges = {e.caller_id: e for e in result.edges}
        self.assertEqual(edges["app.js::ok"].callee_id, "app.js::C")
        self.assertIsNone(edges["app.js::bad"].callee_id)
        self.assertEqual(edges["app.js::bad"].confidence, "unresolved")

    def test_class_expression_fields_use_variable_name_for_init_node(self):
        result = build({"app.js": "function build() {}\n"
                                  "const C = class { field = build(); };\n"
                                  "function make() { return new C(); }\n"})
        self.assertIn("app.js::C.<instance_init>",
                      {n.symbol_id for n in result.nodes})
        edge = next(e for e in result.edges
                    if e.caller_id == "app.js::C.<instance_init>")
        self.assertEqual((edge.target_raw, edge.callee_id),
                         ("build", "app.js::build"))
        constructor = next(e for e in result.edges if e.target_raw == "C")
        self.assertEqual(constructor.callee_id, "app.js::C")


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestPrivateMethods(unittest.TestCase):
    def test_same_private_name_is_scoped_to_owning_class(self):
        result = build({"app.js": """class A {
    #m() {}
    run() { this.#m(); }
}
class B {
    #m() {}
    run() { this.#m(); }
}
class C {
    run() { this.#m(); }
}
"""})
        self.assertEqual(result.errors, [])
        edges = {e.caller_id: e for e in result.edges}
        self.assertEqual(edges["app.js::A.run"].callee_id, "app.js::A.#m")
        self.assertEqual(edges["app.js::B.run"].callee_id, "app.js::B.#m")
        self.assertIsNone(edges["app.js::C.run"].callee_id)
        self.assertEqual(edges["app.js::C.run"].confidence, "unresolved")
        self.assertIn("app.js::A.#m", {n.symbol_id for n in result.nodes})

    def test_private_methods_work_from_instance_and_static_initializers(self):
        result = build({"app.js": """class C {
    #m() {}
    field = this.#m();
    static #s() {}
    static value = this.#s();
    static { this.#s(); }
}
"""})
        self.assertEqual(result.errors, [])
        instance = next(e for e in result.edges
                        if e.caller_id == "app.js::C.<instance_init>"
                        and e.target_raw == "this.#m")
        self.assertEqual(instance.callee_id, "app.js::C.#m")
        static = [e for e in result.edges
                  if e.caller_id == "app.js::C.<static_init>"
                  and e.target_raw == "this.#s"]
        self.assertEqual(len(static), 2)
        self.assertTrue(all(e.callee_id == "app.js::C.#s" for e in static))


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestClassInitializers(unittest.TestCase):
    def test_instance_and_static_initializers_are_separate_execution_nodes(self):
        result = build({"app.js": """function build() {}
function initStatic() {}
class C {
    field = build();
    #secret = build();
    static value = initStatic();
    static { initStatic(); }
    m() { build(); }
}
"""})
        self.assertEqual(result.errors, [])
        nodes = {n.symbol_id: n for n in result.nodes}
        self.assertIn("app.js::C.<instance_init>", nodes)
        self.assertIn("app.js::C.<static_init>", nodes)
        self.assertEqual(nodes["app.js::C.<instance_init>"].lineno, 4)
        self.assertEqual(nodes["app.js::C.<static_init>"].lineno, 6)

        instance = [e for e in result.edges
                    if e.caller_id == "app.js::C.<instance_init>"]
        static = [e for e in result.edges
                  if e.caller_id == "app.js::C.<static_init>"]
        method = [e for e in result.edges if e.caller_id == "app.js::C.m"]
        self.assertEqual([(e.lineno, e.target_raw) for e in instance],
                         [(4, "build"), (5, "build")])
        self.assertEqual([(e.lineno, e.target_raw) for e in static],
                         [(6, "initStatic"), (7, "initStatic")])
        self.assertEqual([(e.lineno, e.target_raw) for e in method], [(8, "build")])
        # 字段/静态块的调用不能硬塞进 m()
        self.assertFalse(any(e.target_raw == "initStatic" for e in method))

    def test_instance_initializer_uses_instance_this_context(self):
        result = build({"app.js": "class C { m() {} field = this.m(); }\n"})
        edge = next(e for e in result.edges if e.target_raw == "this.m")
        self.assertEqual(edge.caller_id, "app.js::C.<instance_init>")
        self.assertEqual(edge.callee_id, "app.js::C.m")

    def test_static_initializer_uses_static_this_context(self):
        result = build({"app.js": "class C { static m() {} static field = this.m(); }\n"})
        edge = next(e for e in result.edges if e.target_raw == "this.m")
        self.assertEqual(edge.caller_id, "app.js::C.<static_init>")
        self.assertEqual(edge.callee_id, "app.js::C.m")
        self.assertEqual(edge.confidence, "resolved")

    def test_function_valued_field_is_not_executed_during_initialization(self):
        result = build({"app.js": "function helper() {}\n"
                                  "class C { handler = () => helper(); }\n"})
        self.assertNotIn("app.js::C.<instance_init>",
                         {n.symbol_id for n in result.nodes})
        edge = next(e for e in result.edges if e.target_raw == "helper")
        self.assertEqual(edge.caller_id, "app.js::C.handler")


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestConditionalWording(unittest.TestCase):
    def test_conditional_false_does_not_claim_unconditional_execution(self):
        # conditional=False 只表示“未识别到受支持的条件”；if 提前 return 的控制流尚未建模
        result = build({"app.js": "function save() {}\n"
                                  "function run(ready) { if (!ready) return; save(); }\n"})
        edge = next(e for e in result.edges if e.target_raw == "save")
        self.assertEqual(edge.confidence, "resolved")
        self.assertFalse(edge.conditional)
        self.assertEqual(edge.condition, "")


if __name__ == "__main__":
    unittest.main()
