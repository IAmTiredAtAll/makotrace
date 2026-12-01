"""P1/P2 回归：静态块作用域、数组空位、可选链后续计算属性守卫。"""

import tempfile
import unittest
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.graph import build_payload
from makotrace.js_parser import HAS_JS_PARSER, parse_js


def build(files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, source in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        return build_call_graph(root)


def declaration_init(source):
    return parse_js(source).body[0].declarations[0].init


def node_status(old_source, new_source):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_root = root / "old"
        new_root = root / "new"
        old_root.mkdir()
        new_root.mkdir()
        (old_root / "a.js").write_text(old_source, encoding="utf-8")
        (new_root / "a.js").write_text(new_source, encoding="utf-8")
        old = build_call_graph(old_root)
        new = build_call_graph(new_root)
    payload = build_payload(new, old)
    return {node["id"]: node["status"] for node in payload["nodes"]}


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestStaticBlockScope(unittest.TestCase):
    def test_block_function_is_not_visible_outside_static_block(self):
        result = build({"a.js": """class C {
    static { function hidden() {} }
}
function main() { hidden(); }
"""})
        edge = next(e for e in result.edges
                    if e.caller_id == "a.js::main" and e.target_raw == "hidden")
        self.assertIsNone(edge.callee_id)
        self.assertEqual(edge.confidence, "unresolved")
        symbol_ids = {n.symbol_id for n in result.nodes}
        self.assertNotIn("a.js::hidden", symbol_ids)
        self.assertIn("a.js::C.<static_init>.hidden", symbol_ids)

    def test_block_local_const_does_not_shadow_next_static_block(self):
        result = build({"a.js": """function helper() {}
class C {
    static { const helper = unknown; helper(); }
    static { helper(); }
}
"""})
        by_line = {e.lineno: e for e in result.edges if e.target_raw == "helper"}
        self.assertEqual(by_line[3].confidence, "unresolved")
        self.assertEqual(by_line[4].callee_id, "a.js::helper")
        self.assertEqual(by_line[4].confidence, "resolved")

    def test_block_var_does_not_shadow_outer_function(self):
        result = build({"a.js": """function hidden() {}
class C {
    static { var hidden = 1; }
}
function main() { hidden(); }
"""})
        edge = next(e for e in result.edges
                    if e.caller_id == "a.js::main" and e.target_raw == "hidden")
        self.assertEqual(edge.callee_id, "a.js::hidden")
        self.assertEqual(edge.confidence, "resolved")

    def test_block_let_does_not_shadow_outer_function(self):
        result = build({"a.js": """function hidden() {}
class C {
    static { let hidden = 1; }
}
function main() { hidden(); }
"""})
        edge = next(e for e in result.edges
                    if e.caller_id == "a.js::main" and e.target_raw == "hidden")
        self.assertEqual(edge.callee_id, "a.js::hidden")
        self.assertEqual(edge.confidence, "resolved")

    def test_block_function_can_be_called_inside_same_block(self):
        result = build({"a.js": "class C { static { function local() {} local(); } }\n"})
        edge = next(e for e in result.edges if e.target_raw == "local")
        self.assertEqual(edge.caller_id, "a.js::C.<static_init>")
        self.assertEqual(edge.callee_id, "a.js::C.<static_init>.local")
        self.assertEqual(edge.confidence, "resolved")


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestArrayHoles(unittest.TestCase):
    def test_array_holes_are_preserved_as_null_elements(self):
        cases = {
            "const x = [];": [],
            "const x = [,];": [None],
            "const x = [1];": ["Literal"],
            "const x = [,1];": [None, "Literal"],
            "const x = [1,];": ["Literal"],          # 尾逗号不是空位
            "const x = [1,,];": ["Literal", None],   # 中间/末尾空位
            "const x = [,,];": [None, None],
            "const x = [1, /* c */ 2];": ["Literal", "Literal"],  # 注释不占位
            "const x = [...xs];": ["SpreadElement"],
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                elements = declaration_init(source).elements
                actual = [None if item is None else item.type for item in elements]
                self.assertEqual(actual, expected)

    def test_array_pattern_holes_are_preserved(self):
        declaration = parse_js("const [a, , b] = xs;").body[0].declarations[0]
        pattern = declaration.id
        self.assertEqual(pattern.type, "ArrayPattern")
        actual = [None if item is None else item.type for item in pattern.elements]
        self.assertEqual(actual, ["Identifier", None, "Identifier"])

    def test_hole_change_is_reported_by_graph_diff(self):
        self.assertEqual(node_status("function run() { return [1]; }",
                                     "function run() { return [,1]; }")["a.js::run"],
                         "modified")
        self.assertEqual(node_status("function run() { return [1]; }",
                                     "function run() { return [1,,]; }")["a.js::run"],
                         "modified")
        self.assertEqual(node_status("function run(xs) { const [a, b] = xs; }",
                                     "function run(xs) { const [a, , b] = xs; }")["a.js::run"],
                         "modified")

    def test_trailing_comma_is_not_a_hole(self):
        self.assertEqual(node_status("function run() { return [1]; }",
                                     "function run() { return [1,]; }")["a.js::run"],
                         "unchanged")


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestChainGuardPropagation(unittest.TestCase):
    def test_computed_property_call_is_guarded_by_earlier_optional_link(self):
        result = build({"a.js": "function key() {}\n"
                                "function run(obj) { obj?.x[key()]; }\n"})
        edge = next(e for e in result.edges if e.target_raw == "key")
        self.assertTrue(edge.conditional)
        self.assertIn("obj", edge.condition)

    def test_multiple_computed_properties_keep_the_same_guard(self):
        result = build({"a.js": "function key1() {}\nfunction key2() {}\n"
                                "function run(obj) { obj?.[key1()][key2()]; }\n"})
        by_raw = {e.target_raw: e for e in result.edges}
        self.assertTrue(by_raw["key1"].conditional)
        self.assertTrue(by_raw["key2"].conditional)
        self.assertIn("obj", by_raw["key1"].condition)
        self.assertIn("obj", by_raw["key2"].condition)

    def test_computed_property_guard_survives_following_call(self):
        result = build({"a.js": "function key() {}\n"
                                "function run(obj) { obj?.x[key()](); }\n"})
        edge = next(e for e in result.edges if e.target_raw == "key")
        self.assertTrue(edge.conditional)
        self.assertIn("obj", edge.condition)
        call = next(e for e in result.edges if e.target_raw.startswith("obj?.x["))
        self.assertTrue(call.conditional)

    def test_parentheses_stop_guard_propagation(self):
        result = build({"a.js": "function key() {}\n"
                                "function run(obj) { (obj?.x)[key()]; }\n"})
        edge = next(e for e in result.edges if e.target_raw == "key")
        self.assertFalse(edge.conditional)
        self.assertEqual(edge.condition, "")


if __name__ == "__main__":
    unittest.main()
