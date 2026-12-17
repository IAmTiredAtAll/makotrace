"""JS 适配层回归：符号、调用归属、导出与混合语言管线。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from makotrace.calls import build_call_graph
from makotrace.graph import build_payload
from makotrace.js_adapter import HAS_JS_PARSER, extract_script_blocks


def build(files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, source in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        return build_call_graph(root)


@unittest.skipUnless(HAS_JS_PARSER, "需要可选依赖 tree-sitter")
class TestJSAdapter(unittest.TestCase):
    def test_plain_and_nested_functions_do_not_recurse_or_disappear(self):
        result = build({"app.js": """
function helper() { return 1; }
function outer() {
    function inner() { return helper(); }
    return inner();
}
"""})
        self.assertEqual(result.errors, [])
        self.assertEqual({n.symbol_id for n in result.nodes},
                         {"app.js::helper", "app.js::outer", "app.js::outer.inner"})
        self.assertEqual({(e.caller_id, e.callee_id) for e in result.edges}, {
            ("app.js::outer.inner", "app.js::helper"),
            ("app.js::outer", "app.js::outer.inner"),
        })

    def test_vue_setup_collects_computed_callback_and_timer_functions(self):
        result = build({"Timer.vue": """<template><div /></template>
<script>
import { computed } from 'vue';
export default {
    setup() {
        const formatted = computed(() => format());
        function format() { return '00:00'; }
        function startTimer() { setTimeout(() => format(), 100); }
        startTimer();
        return { formatted, startTimer };
    }
};
</script>"""})
        self.assertEqual(result.errors, [])
        self.assertEqual({n.symbol_id for n in result.nodes}, {
            "Timer.vue::setup", "Timer.vue::setup.formatted.callback_1",
            "Timer.vue::setup.format", "Timer.vue::setup.startTimer",
            "Timer.vue::setup.startTimer.setTimeout.callback_1",
        })
        format_edges = [e for e in result.edges if e.target_raw == "format"]
        self.assertEqual({e.caller_id for e in format_edges}, {
            "Timer.vue::setup.formatted.callback_1",
            "Timer.vue::setup.startTimer.setTimeout.callback_1",
        })
        self.assertTrue(all(e.callee_id == "Timer.vue::setup.format" for e in format_edges))
        callback = next(n for n in result.nodes if n.name == "callback_1")
        self.assertEqual(callback.lineno, 6)

    def test_expression_arrow_records_its_root_call(self):
        result = build({"app.js": "const helper = () => 1; const run = () => helper();"})
        self.assertEqual([(e.caller_id, e.callee_id) for e in result.edges],
                         [("app.js::run", "app.js::helper")])

    def test_named_arrow_control_and_calls_belong_only_to_inner_function(self):
        result = build({"app.js": """
const helper = () => 1;
const outer = () => {
    const inner = () => { if (true) { return helper(); } };
    const unused = () => 0, value = helper();
    return inner();
};
"""})
        controls = {n.name: n.control for n in result.nodes}
        self.assertEqual(controls["outer"], {"return": 1})
        self.assertEqual(controls["inner"], {"if": 1, "return": 1})
        self.assertEqual([(e.caller_id, e.target_raw) for e in result.edges], [
            ("app.js::outer", "helper"), ("app.js::outer", "inner"),
            ("app.js::outer.inner", "helper"),
        ])

    def test_object_method_calls_are_not_counted_in_enclosing_function(self):
        result = build({"app.js": """
const helper = () => 1;
const outer = () => {
    const first = { run() { return helper(); } };
    const second = { run() { return helper(); } };
};
"""})
        self.assertEqual({e.caller_id for e in result.edges},
                         {"app.js::outer.first.run", "app.js::outer.second.run"})
        self.assertEqual(len({n.symbol_id for n in result.nodes}), len(result.nodes))

    def test_parameter_and_local_shadowing_do_not_resolve_to_top_level(self):
        result = build({"app.js": """
function helper() {}
function run(helper) { helper(); }
function local() { const helper = unknown; helper(); }
function callback() { items.map(helper => helper()); }
"""})
        calls = [e for e in result.edges if e.target_raw == "helper"]
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(e.confidence == "unresolved" and e.callee_id is None for e in calls))

    def test_sibling_nested_functions_resolve_in_enclosing_scope(self):
        result = build({"app.js": """
function helper() {}
function outer() {
    function helper() {}
    const run = () => helper();
    return run();
}
"""})
        edge = next(e for e in result.edges if e.target_raw == "helper")
        self.assertEqual(edge.callee_id, "app.js::outer.helper")

    def test_anonymous_default_export_has_a_real_target_node(self):
        for source in ("export default function () { return 1; }",
                       "export default () => 1;"):
            with self.subTest(source=source):
                result = build({"lib.js": source,
                                "app.js": "import run from './lib.js'; const main = () => run();"})
                edge = result.edges[0]
                self.assertEqual(edge.callee_id, "lib.js::default")
                self.assertIn(edge.callee_id, {n.symbol_id for n in result.nodes})

    def test_only_explicit_exports_are_resolved_including_alias_and_default(self):
        result = build({
            "lib.mjs": "const visible = () => 1; const hidden = () => 0; "
                       "export { visible as publicName, visible as default };",
            "app.js": "import run, { publicName, hidden } from './lib.mjs'; "
                      "const main = () => { run(); publicName(); hidden(); };",
        })
        edges = {e.target_raw: e for e in result.edges}
        for name in ("run", "publicName"):
            self.assertEqual(edges[name].callee_id, "lib.mjs::visible")
        self.assertEqual(edges["hidden"].confidence, "unresolved")

    def test_named_and_namespace_imports(self):
        result = build({
            "lib.js": "export function helper() { return 1; }",
            "app.js": "import {helper as h} from './lib'; import * as lib from './lib'; "
                      "function main() { h(); lib.helper(); }",
        })
        self.assertEqual(result.errors, [])
        self.assertEqual([e.callee_id for e in result.edges], ["lib.js::helper"] * 2)

    def test_default_exported_classes_do_not_crash_and_have_class_targets(self):
        for declaration, name in (("class { run() {} }", "default"),
                                  ("class Service { run() {} }", "Service")):
            with self.subTest(declaration=declaration):
                result = build({"lib.js": "export default " + declaration,
                                "app.js": "import C from './lib'; function main() { return new C(); }"})
                self.assertEqual(result.errors, [])
                self.assertEqual((result.edges[0].callee_id, result.edges[0].target_kind),
                                 ("lib.js::" + name, "class"))

    def test_imported_class_requires_new_including_namespace_access(self):
        result = build({"lib.js": "export class C {}",
                        "app.js": "import {C} from './lib'; import * as lib from './lib'; "
                                  "function run() { C(); lib.C(); }"})
        self.assertTrue(all(e.confidence == "unresolved" for e in result.edges))

    def test_class_this_does_not_fall_back_to_another_class(self):
        result = build({"app.js": """
class A { act() {} }
class B { run() { this.act(); } }
function main() { return new B(); }
"""})
        unknown = next(e for e in result.edges if e.target_raw == "this.act")
        self.assertEqual(unknown.confidence, "unresolved")
        constructor = next(e for e in result.edges if e.target_raw == "B")
        self.assertEqual((constructor.callee_id, constructor.target_kind), ("app.js::B", "class"))
        payload = build_payload(result)
        ids = {n["id"] for n in payload["nodes"] + payload["ghosts"]}
        self.assertTrue(all(e["target"] in ids for e in payload["edges"]))

    def test_vue_methods_and_lexical_this_in_arrow_callbacks(self):
        result = build({"App.vue": """<script>
export default { methods: {
    act() {},
    run() { items.map(() => this.act()); function inner() { this.act(); } }
} };
</script>"""})
        edges = {e.caller_id: e for e in result.edges if e.target_raw == "this.act"}
        self.assertEqual(
            edges["App.vue::methods.run.items.map.callback_1"].callee_id,
            "App.vue::methods.act")
        self.assertEqual(edges["App.vue::methods.run.inner"].confidence, "unresolved")

    def test_static_and_instance_methods_have_separate_this_contexts(self):
        result = build({"app.js": """
class C {
    static act() {}
    run() { this.act(); }
    static run() { this.act(); }
}
"""})
        edges = [e for e in result.edges if e.target_raw == "this.act"]
        self.assertEqual(len(edges), 2)
        self.assertEqual(edges[0].confidence, "unresolved")
        self.assertEqual(edges[1].callee_id, "app.js::C.act")

    def test_block_binding_does_not_shadow_calls_outside_block(self):
        result = build({"app.js": """
function helper() {}
function run() {
    { const helper = unknown; helper(); }
    helper();
}
"""})
        self.assertEqual([e.confidence for e in result.edges], ["unresolved", "resolved"])

    def test_loop_binding_does_not_shadow_calls_after_loop(self):
        result = build({"app.js": """
function helper() {}
function run() {
    for (let helper of items) { helper(); }
    helper();
}
"""})
        self.assertEqual([e.confidence for e in result.edges], ["unresolved", "resolved"])

    def test_imported_namespace_and_builtins_can_be_shadowed(self):
        result = build({
            "lib.js": "export const helper = () => 1;",
            "app.js": "import * as lib from './lib'; function run(lib, console) { lib.helper(); console.log(); }",
        })
        self.assertEqual(len(result.edges), 2)
        self.assertTrue(all(e.confidence == "unresolved" for e in result.edges))

    def test_reassigned_function_is_not_reported_as_certain(self):
        result = build({"app.js": "let helper = () => 1; function run() { helper = other; helper(); }"})
        self.assertEqual(result.edges[0].confidence, "unresolved")

    def test_single_source_file_uses_its_filename_in_symbol_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.js"
            path.write_text("function run() {}", encoding="utf-8")
            result = build_call_graph(path)
        self.assertEqual([n.symbol_id for n in result.nodes], ["app.js::run"])

    def test_js_fingerprint_ignores_formatting_and_detects_body_changes(self):
        original = build({"app.js": "const run = x => x + 1;"})
        formatted = build({"app.js": "// comment\nconst run = x =>\n    x + 1;"})
        changed = build({"app.js": "const run = x => x + 2;"})
        self.assertEqual(original.nodes[0].fingerprint, formatted.nodes[0].fingerprint)
        self.assertNotEqual(original.nodes[0].fingerprint, changed.nodes[0].fingerprint)

    def test_callback_factory_result_is_not_assumed_callable(self):
        result = build({"App.vue": """<script>
export default { setup() { const value = computed(() => 1); value(); } };
</script>"""})
        edge = next(e for e in result.edges if e.target_raw == "value")
        self.assertEqual(edge.confidence, "unresolved")

    def test_mixed_languages_and_dependency_directories(self):
        result = build({"a.py": "def helper():\n    return 1\n",
                        "b.js": "function main() {}",
                        "node_modules/bad.js": "???",
                        "unpackage/bad.vue": "<script>???</script>"})
        self.assertEqual(result.files_scanned, 2)
        self.assertEqual({n.symbol_id for n in result.nodes}, {"a.py::helper", "b.js::main"})
        self.assertEqual(result.errors, [])

    def test_unsupported_syntax_reports_error_and_keeps_other_files(self):
        # 现代 JS（?. / ??）已支持；这里用 tree-sitter-javascript 不接受的 TypeScript 语法
        result = build({"bad.js": "const value: number = 1;",
                        "good.js": "const helper = () => 1;"})
        self.assertEqual(len(result.errors), 1)
        self.assertIn("bad.js", result.errors[0])
        self.assertEqual([n.symbol_id for n in result.nodes], ["good.js::helper"])

    def test_bad_script_block_does_not_discard_valid_block_and_uses_original_line(self):
        result = build({"index.html": "\n<script>\nconst bad: number = 1;\n</script>\n"
                                      "<script>function run() {}</script>"})
        self.assertEqual([n.symbol_id for n in result.nodes], ["index.html::run"])
        self.assertEqual(len(result.errors), 1)
        self.assertIn("L3", result.errors[0])

    def test_html_filters_data_scripts_and_preserves_original_lines(self):
        result = build({"index.html": """<script type="application/ld+json">{"name": "demo"}</script>
<script src="external.js"></script>
<script type="text/template">{{ value }}</script>
<script>
const helper = () => 1;
const run = () => helper();
</script>"""})
        self.assertEqual(result.errors, [])
        self.assertEqual([(n.name, n.lineno) for n in result.nodes], [("helper", 5), ("run", 6)])
        self.assertEqual(result.edges[0].lineno, 6)

    def test_vue_typescript_now_parsed_when_ts_backend_available(self):
        # Round 3 起 lang=ts 受支持：有 TS 后端则解析，无则明确报需要依赖
        from makotrace.js_adapter import HAS_TS_PARSER
        result = build({"App.vue": '<script lang="ts">const run = () => 1;</script>'})
        if HAS_TS_PARSER:
            self.assertEqual(result.errors, [])
            self.assertEqual([n.symbol_id for n in result.nodes],
                             ["App.vue::run"])
        else:
            self.assertEqual(result.nodes, [])
            self.assertEqual(len(result.errors), 1)
            self.assertIn("tree-sitter-typescript", result.errors[0])


class TestScriptExtraction(unittest.TestCase):
    def test_script_tag_boundary_and_attribute_names(self):
        text = ('<scripture>bad</scripture>'
                '<script data-src="example">const run = () => 1;</script>')
        self.assertEqual(extract_script_blocks(text, "html"),
                         [("const run = () => 1;", 1, "js")])

    def test_missing_optional_dependency_is_reported_without_breaking_python(self):
        with patch("makotrace.js_adapter.HAS_JS_PARSER", False):
            result = build({"a.py": "def run():\n    pass\n", "a.js": "const run = () => 1;"})
        self.assertEqual([n.symbol_id for n in result.nodes], ["a.py::run"])
        self.assertEqual(len(result.errors), 1)
        self.assertIn("tree-sitter", result.errors[0])


if __name__ == "__main__":
    unittest.main()
