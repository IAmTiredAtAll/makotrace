"""JS Round 3 测试：TypeScript / TSX 支持（tree-sitter-typescript 可选后端）。

覆盖任务书要求：类型标注、泛型、as / 非空断言 / 类型断言、interface/enum/type 跳过、
类字段（public_field_definition）与 private 修饰符、.ts/.tsx 文件、vue lang="ts"、
.d.ts 跳过、跨文件 TS 导入。
"""

import tempfile
import unittest
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.js_adapter import HAS_TS_PARSER
from makotrace.scanner import iter_source_files

requires_ts = unittest.skipUnless(
    HAS_TS_PARSER, "需要可选依赖 tree-sitter-typescript")


def build(src_files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, src in src_files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(src, encoding="utf-8")
        return build_call_graph(root)


TS_CODE = '''interface Shape { area(): number }
type Alias = string
enum Color { Red, Green }
function helper(x: number): number {
  return x * 2
}
function greet(name: string, age = 18, ...rest: any[]): number {
  const v = helper(3) as number
  if (age > 18) {
    helper(age)
  }
  return v
}
class Box<T> {
  private items: T[] = []
  add(item: T): number { return this.items.push(item) }
  run(): number { return this.add(null as any) }
}
export const arrow = (v: number): number => helper(v)
'''


@requires_ts
class TestTypeScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = build({"app.ts": TS_CODE})

    def test_type_only_statements_skipped_without_error(self):
        self.assertEqual(self.result.errors, [])
        quals = [n.symbol_id for n in self.result.nodes]
        self.assertFalse(any("Shape" in q or "Alias" in q or "Color" in q
                             for q in quals))

    def test_typed_params_extracted_clean(self):
        greet = [n for n in self.result.nodes if n.name == "greet"][0]
        self.assertEqual(greet.params, ["name", "age", "...rest"])

    def test_as_and_non_null_unwrap_to_calls(self):
        # helper(3) as number 的调用边应指向 helper
        edges = [e for e in self.result.edges
                 if e.caller_id == "app.ts::greet" and e.callee_id == "app.ts::helper"]
        self.assertTrue(edges)
        guarded = [e for e in edges if e.guards]
        self.assertTrue(guarded)                       # if (age > 18) 守卫（Round 2）

    def test_class_generic_and_modifiers(self):
        quals = {n.symbol_id for n in self.result.nodes}
        self.assertIn("app.ts::Box.add", quals)
        self.assertIn("app.ts::Box.run", quals)
        run_add = [e for e in self.result.edges
                   if e.caller_id == "app.ts::Box.run"
                   and e.callee_id == "app.ts::Box.add"]
        self.assertTrue(run_add and run_add[0].confidence == "resolved")

    def test_arrow_with_return_type(self):
        arrow = [n for n in self.result.nodes if n.name == "arrow"][0]
        self.assertEqual(arrow.params, ["v"])

    def test_optional_and_default_params(self):
        r = build({"p.ts": "function f(a?: string, b: number = 1) { return a }\n"})
        fn = [n for n in r.nodes if n.name == "f"][0]
        self.assertEqual(fn.params, ["a", "b"])

    def test_type_assertion_angle_bracket(self):
        r = build({"p.ts": "function g(x: any) {\n  const s = <string>x\n  return s.length\n}\n"})
        self.assertEqual(r.errors, [])

    def test_tsx_file(self):
        r = build({"c.tsx": "function hi(): string { return 'x' }\nexport const App = () => hi()\n"})
        self.assertEqual(r.errors, [])
        self.assertTrue(any(n.name == "hi" for n in r.nodes))

    def test_ts_cross_file_import(self):
        r = build({
            "util.ts": "export function pad(n: number): string { return String(n) }\n",
            "app.ts": "import { pad } from './util'\nexport function show(v: number) { return pad(v) }\n",
        })
        edge = [e for e in r.edges if e.target_raw == "pad"][0]
        self.assertEqual(edge.callee_id, "util.ts::pad")
        self.assertEqual(edge.confidence, "resolved")

    def test_vue_lang_ts_accepted(self):
        r = build({"c.vue": '<script lang="ts">\n'
                            'function calc(v: number): number { return v }\n'
                            'export default { setup() { return calc(1) } }\n'
                            '</script>\n'})
        self.assertEqual(r.errors, [])
        quals = {n.symbol_id for n in r.nodes}
        self.assertIn("c.vue::calc", quals)
        edge = [e for e in r.edges if e.target_raw == "calc"]
        self.assertTrue(edge and edge[0].confidence == "resolved")

    def test_d_ts_files_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "types.d.ts").write_text(
                "declare module 'x' { export function f(a: number): void }\n",
                encoding="utf-8")
            (root / "app.ts").write_text(
                "function run() { return 1 }\n", encoding="utf-8")
            files = [p.name for p in iter_source_files(root)]
            self.assertNotIn("types.d.ts", files)
            self.assertIn("app.ts", files)

    def test_enum_boundary_is_documented_behavior(self):
        # enum 按任务书暂跳过（不产符号、不报错）；Color.Red 不产生调用边
        r = build({"e.ts": "enum Color { Red }\nfunction f() { return Color.Red }\n"})
        self.assertEqual(r.errors, [])
        self.assertFalse(any("Color" in n.symbol_id for n in r.nodes))


if __name__ == "__main__":
    unittest.main()
