"""现代 JavaScript 回归：可选链 / 空值合并的 AST、目标可信度与有条件执行。

覆盖 docs/DS_MODERN_JS_TASK.md 的验收点：
- `obj?.method()`、`obj.method?.()`、`fn?.()`、`obj?.[key]`、连续链、括号组合、
  `a?.b ?? fallback()` 的最小 fixture；
- confidence（目标是否确定）与 conditional/condition（是否一定执行）分开；
- this 接收者、实参、原文件行号、调用归属唯一、payload 边目标有效；
- 客户端不重写源码；不支持的 TypeScript 语法如实报错。
"""

import tempfile
import unittest
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.graph import build_payload
from makotrace.js_parser import HAS_JS_PARSER, parse_js

MODERN_JS = """function helper() {}
function fallback() {}
function run(obj, fn, key) {
    obj?.method();
    obj.method?.();
    fn?.();
    const value = obj?.[key];
    obj?.[key]();
    obj?.a?.b.c();
    (obj?.a).b();
    a?.b ?? fallback();
    a?.b ?? helper();
}
"""


def build(files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, source in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        return build_call_graph(root)


def edges_by_line(result):
    return {(edge.lineno, edge.target_raw): edge for edge in result.edges}


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestOptionalChainAst(unittest.TestCase):
    def test_optional_member_and_call_flags_are_preserved(self):
        tree = parse_js(
            "const a = obj?.method(); const b = obj.method?.(); "
            "const c = fn?.(); const d = obj?.[key];")
        decls = [statement.declarations[0] for statement in tree.body]

        chain = decls[0].init
        self.assertEqual(chain.type, "ChainExpression")
        call = chain.expression
        self.assertEqual(call.type, "CallExpression")
        self.assertFalse(call.optional)              # `?.` 在成员访问上
        self.assertTrue(call.callee.optional)
        self.assertEqual(call.callee.object.name, "obj")

        call = decls[1].init.expression
        self.assertEqual(call.type, "CallExpression")
        self.assertTrue(call.optional)               # `?.()` 在调用上
        self.assertFalse(call.callee.optional)

        call = decls[2].init.expression
        self.assertTrue(call.optional)
        self.assertEqual(call.callee.name, "fn")

        member = decls[3].init.expression
        self.assertEqual(member.type, "MemberExpression")
        self.assertTrue(member.computed)
        self.assertTrue(member.optional)
        self.assertEqual(member.property.name, "key")

    def test_nullish_coalescing_is_a_logical_expression(self):
        tree = parse_js("const x = a?.b ?? fallback();")
        init = tree.body[0].declarations[0].init
        self.assertEqual(init.type, "LogicalExpression")
        self.assertEqual(init.operator, "??")
        self.assertEqual(init.left.type, "ChainExpression")
        self.assertTrue(init.left.expression.optional)
        self.assertEqual(init.right.type, "CallExpression")

    def test_parentheses_end_the_optional_chain(self):
        # 正确语义：括号截断可选链；a 为空时 (a?.b).c 的 .c 访问抛错，而不是短路
        tree = parse_js("const y = (a?.b).c();")
        call = tree.body[0].declarations[0].init
        self.assertEqual(call.type, "CallExpression")
        self.assertEqual(call.callee.type, "MemberExpression")
        self.assertEqual(call.callee.object.type, "ChainExpression")
        self.assertFalse(call.callee.optional)
        self.assertTrue(call.callee.object.expression.optional)


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestOptionalChainCallGraph(unittest.TestCase):
    def test_minimal_fixture_keeps_confidence_and_condition_separate(self):
        result = build({"modern.js": MODERN_JS})
        self.assertEqual(result.errors, [])
        edges = edges_by_line(result)

        member = edges[(4, "obj?.method")]
        self.assertIsNone(member.callee_id)
        self.assertEqual(member.confidence, "unresolved")   # 动态对象不乱连边
        self.assertTrue(member.conditional)
        self.assertIn("obj", member.condition)

        optional_call = edges[(5, "obj.method")]
        self.assertEqual(optional_call.confidence, "unresolved")
        self.assertTrue(optional_call.conditional)
        self.assertIn("obj.method", optional_call.condition)

        optional_fn = edges[(6, "fn")]
        self.assertEqual(optional_fn.confidence, "unresolved")
        self.assertTrue(optional_fn.conditional)

        self.assertNotIn(7, [line for line, _ in edges])    # 纯属性访问不产生调用边

        computed = edges[(8, "obj?.[key]")]
        self.assertEqual(computed.confidence, "unresolved")
        self.assertTrue(computed.conditional)

        chained = edges[(9, "obj?.a?.b.c")]
        self.assertTrue(chained.conditional)
        self.assertEqual(chained.condition.count("；") + 1, 2)  # 两级可选链

        grouped = edges[(10, "obj?.a.b")]
        self.assertFalse(grouped.conditional)               # 括号截断可选链（正确语义）
        self.assertEqual(grouped.condition, "")

        fallback = edges[(11, "fallback")]
        self.assertEqual(fallback.confidence, "resolved")    # 目标确定
        self.assertTrue(fallback.conditional)                # 但只在 ?? 右侧执行
        self.assertIn("??", fallback.condition)
        self.assertEqual(fallback.callee_id, "modern.js::fallback")

        helper = edges[(12, "helper")]
        self.assertEqual((helper.callee_id, helper.confidence),
                         ("modern.js::helper", "resolved"))
        self.assertTrue(helper.conditional)

    def test_optional_call_target_is_certain_but_not_unconditional(self):
        result = build({"app.js": "function helper() {}\n"
                                  "function run() { helper?.(); }\n"})
        edge = result.edges[0]
        self.assertEqual(edge.callee_id, "app.js::helper")
        self.assertEqual(edge.confidence, "resolved")
        self.assertTrue(edge.conditional)
        self.assertIn("可选调用", edge.condition)

    def test_argument_calls_are_conditionally_evaluated_too(self):
        result = build({"app.js": "function helper() {}\n"
                                  "function run(obj) { obj?.m?.(helper()); }\n"})
        helper_edge = next(e for e in result.edges if e.target_raw == "helper")
        self.assertTrue(helper_edge.conditional)
        self.assertIn("obj", helper_edge.condition)
        self.assertEqual(helper_edge.callee_id, "app.js::helper")

    def test_nullish_left_call_stays_unconditional(self):
        result = build({"app.js": "function left() {}\n"
                                  "function right() {}\n"
                                  "function run() { left() ?? right(); }\n"})
        left = next(e for e in result.edges if e.target_raw == "left")
        right = next(e for e in result.edges if e.target_raw == "right")
        self.assertFalse(left.conditional)
        self.assertTrue(right.conditional)
        self.assertIn("??", right.condition)

    def test_this_receiver_arguments_and_original_line(self):
        result = build({"App.vue": """<script>
export default { methods: {
    act(a, b) {},
    run() {
        this?.act?.(1, this?.x);
        helper?.();
    }
} };
</script>"""})
        self.assertEqual(result.errors, [])
        edge = next(e for e in result.edges if e.target_raw == "this?.act")
        self.assertEqual(edge.caller_id, "App.vue::methods.run")
        self.assertEqual(edge.callee_id, "App.vue::methods.act")  # 保留 this 接收者
        self.assertEqual(edge.confidence, "resolved")
        self.assertTrue(edge.conditional)
        self.assertEqual(edge.args, ["1", "this?.x"])
        self.assertEqual(edge.lineno, 5)                          # 原文件行号

    def test_each_call_point_has_one_owner_and_payload_targets_exist(self):
        result = build({"app.js": """function helper() {}
function outer() {
    function inner() { helper?.(); }
    helper?.();
    obj?.m?.(helper?.());
}
"""})
        self.assertEqual(result.errors, [])
        keys = [(e.caller_id, e.lineno, e.target_raw) for e in result.edges]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(result.edges), 4)
        self.assertEqual({e.caller_id for e in result.edges if e.lineno == 3},
                         {"app.js::outer.inner"})
        self.assertEqual({e.caller_id for e in result.edges if e.lineno == 5},
                         {"app.js::outer"})

        payload = build_payload(result)
        ids = {node["id"] for node in payload["nodes"]}
        ids |= {ghost["id"] for ghost in payload["ghosts"]}
        self.assertTrue(all(edge["target"] in ids for edge in payload["edges"]))
        self.assertTrue(all(edge["source"] in ids for edge in payload["edges"]))


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestHonestBoundaries(unittest.TestCase):
    def test_typescript_syntax_is_reported_not_silently_accepted(self):
        result = build({"bad.js": "const value: number = 1;"})
        self.assertEqual(result.nodes, [])
        self.assertEqual(len(result.errors), 1)
        self.assertIn("bad.js", result.errors[0])
        self.assertIn("L1", result.errors[0])
        self.assertIn("解析失败", result.errors[0])

    def test_original_source_is_not_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "a.js"
            source = ("const run = () => obj?.m();\n"
                      "const value = a?.b ?? fallback();\n")
            path.write_text(source, encoding="utf-8")
            result = build_call_graph(root)
            self.assertEqual(result.errors, [])
            self.assertEqual(path.read_text(encoding="utf-8"), source)
        edge = next(e for e in result.edges if e.target_raw == "obj?.m")
        self.assertEqual(edge.lineno, 1)
        chain = parse_js("const x = obj?.m();").body[0].declarations[0].init
        self.assertEqual(chain.type, "ChainExpression")
        self.assertTrue(chain.expression.callee.optional)


if __name__ == "__main__":
    unittest.main()
