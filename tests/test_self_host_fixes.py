"""Python 自举修复的回归测试（相对导入 / UTF-8 输出 / BOM 输入 / 扫描范围）。

纯标准库 unittest；与 test_query_usability 的查询便利性用例不重复。
运行：PYTHONPATH=<repo>/src python -m unittest tests.test_self_host_fixes
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.graph import build_payload
from makotrace.render import write_html
from makotrace.scanner import iter_source_files, scan_path, scan_source

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
PKG_SRC = SRC / "makotrace"


def build(src_files, bom_files=None):
    """在临时目录写源码并建图；bom_files 里的文件写成 UTF-8 with BOM。"""
    tmp = tempfile.mkdtemp()
    root = Path(tmp)
    for rel, src in src_files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src, encoding="utf-8")
    for rel in bom_files or ():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src_files[rel], encoding="utf-8-sig")
    return root, build_call_graph(root)


def edge_of(result, caller, raw):
    matches = [e for e in result.edges
               if e.caller_id == caller and e.target_raw == raw]
    if not matches:
        raise AssertionError(
            f"未找到边 {caller} -> {raw}；现有: "
            f"{[(e.caller_id, e.target_raw, e.confidence) for e in result.edges]}")
    return matches[0]


class TestRelativeImports(unittest.TestCase):
    def test_from_dot_module_resolved(self):
        _root, r = build({
            "pkg/b.py": "def helper(x):\n    return x + 1\n",
            "pkg/a.py": "from .b import helper\n\n\ndef run():\n    return helper(1)\n",
        })
        e = edge_of(r, "pkg/a.py::run", "helper")
        self.assertEqual(e.callee_id, "pkg/b.py::helper")
        self.assertEqual(e.confidence, "resolved")
        self.assertEqual(e.param_map, [{"param": "x", "arg": "1"}])

    def test_from_dot_module_alias_resolved(self):
        _root, r = build({
            "pkg/b.py": "def helper(x):\n    return x\n",
            "pkg/a.py": "from .b import helper as h\n\n\ndef run():\n    return h(2)\n",
        })
        self.assertEqual(edge_of(r, "pkg/a.py::run", "h").callee_id, "pkg/b.py::helper")

    def test_from_parent_module_resolved(self):
        _root, r = build({
            "pkg/b.py": "def helper(x):\n    return x\n",
            "pkg/sub/a.py": "from ..b import helper\n\n\ndef run():\n    return helper(3)\n",
        })
        e = edge_of(r, "pkg/sub/a.py::run", "helper")
        self.assertEqual(e.callee_id, "pkg/b.py::helper")
        self.assertEqual(e.confidence, "resolved")

    def test_from_dot_import_submodule_attribute(self):
        _root, r = build({
            "pkg/b.py": "def helper():\n    return 1\n",
            "pkg/a.py": "from . import b\n\n\ndef run():\n    return b.helper()\n",
        })
        e = edge_of(r, "pkg/a.py::run", "b.helper")
        self.assertEqual(e.callee_id, "pkg/b.py::helper")
        self.assertEqual(e.confidence, "resolved")

    def test_from_parent_import_submodule_alias(self):
        _root, r = build({
            "pkg/b.py": "def helper():\n    return 1\n",
            "pkg/sub/a.py": "from .. import b as module\n\n\ndef run():\n    return module.helper()\n",
        })
        e = edge_of(r, "pkg/sub/a.py::run", "module.helper")
        self.assertEqual(e.callee_id, "pkg/b.py::helper")

    def test_from_dot_import_package_definition(self):
        _root, r = build({
            "pkg/__init__.py": "def entry(v):\n    return v\n",
            "pkg/a.py": "from . import entry\n\n\ndef run():\n    return entry(4)\n",
        })
        e = edge_of(r, "pkg/a.py::run", "entry")
        self.assertEqual(e.callee_id, "pkg/__init__.py::entry")
        self.assertEqual(e.confidence, "resolved")

    def test_from_module_import_submodule_attribute(self):
        _root, r = build({
            "pkg/sub/deep.py": "def leaf():\n    return 0\n",
            "pkg/sub/__init__.py": "",
            "pkg/a.py": "from .sub import deep\n\n\ndef run():\n    return deep.leaf()\n",
        })
        e = edge_of(r, "pkg/a.py::run", "deep.leaf")
        self.assertEqual(e.callee_id, "pkg/sub/deep.py::leaf")

    def test_relative_imports_do_not_cross_packages(self):
        """嵌套包各有 b.py 时不能串包：同名函数只能连到自己的包。"""
        _root, r = build({
            "pkg1/b.py": "def dup():\n    return 1\n",
            "pkg2/b.py": "def dup():\n    return 2\n",
            "b.py": "def dup():\n    return 3\n",
            "pkg1/a.py": "from .b import dup\n\n\ndef run():\n    return dup()\n",
            "pkg2/a.py": "from .b import dup\n\n\ndef run():\n    return dup()\n",
        })
        self.assertEqual(edge_of(r, "pkg1/a.py::run", "dup").callee_id, "pkg1/b.py::dup")
        self.assertEqual(edge_of(r, "pkg2/a.py::run", "dup").callee_id, "pkg2/b.py::dup")
        # 反例：顶层 b.py 的同名函数不能因 stem 相同被连上
        incoming = {e.caller_id for e in r.edges if e.callee_id == "b.py::dup"}
        self.assertEqual(incoming, set())

    def test_out_of_root_relative_import_unresolved_not_external(self):
        _root, r = build({
            "pkg/deep.py": "from ...far import thing\n\n\ndef run():\n    return thing()\n",
        })
        e = edge_of(r, "pkg/deep.py::run", "thing")
        self.assertEqual(e.confidence, "unresolved")
        self.assertIsNone(e.callee_id)
        self.assertFalse(e.external)          # 扫描根外不等于已知外部
        self.assertIn("超出扫描根", e.note)

    def test_missing_relative_target_unresolved_not_external(self):
        _root, r = build({
            "pkg/a.py": "from .nope import ghost\n\n\ndef run():\n    return ghost()\n",
        })
        e = edge_of(r, "pkg/a.py::run", "ghost")
        self.assertEqual(e.confidence, "unresolved")
        self.assertFalse(e.external)
        self.assertIn("不在本次扫描范围", e.note)

    def test_star_import_unresolved_with_reason(self):
        _root, r = build({
            "pkg/b.py": "def helper():\n    return 1\n",
            "pkg/a.py": "from .b import *\n\n\ndef run():\n    return mystery()\n",
        })
        e = edge_of(r, "pkg/a.py::run", "mystery")
        self.assertEqual(e.confidence, "unresolved")
        self.assertFalse(e.external)
        self.assertIn("星号导入", e.note)

    def test_relative_resolution_keeps_edge_evidence_and_io(self):
        _root, r = build({
            "pkg/b.py": "def helper(x):\n    if x:\n        return x\n    return 0\n",
            "pkg/a.py": "from .b import helper\n\n\ndef run(flag):\n"
                        "    value = helper(flag)\n    return value\n",
        })
        e = edge_of(r, "pkg/a.py::run", "helper")
        self.assertEqual(e.args, ["flag"])
        self.assertFalse(e.conditional)           # 相对导入不伪造条件证据
        self.assertIn(e.guards, (None, []))
        self.assertEqual(e.confidence, "resolved")
        self.assertEqual(e.param_map, [{"param": "x", "arg": "flag"}])
        payload = build_payload(r, None)
        per_edge = [pe for pe in payload["edges"]
                    if pe["source"] == "pkg/a.py::run" and pe["target"] == "pkg/b.py::helper"]
        self.assertEqual(len(per_edge), 1)
        io = per_edge[0]["io"]
        self.assertEqual(io["arguments"], ["flag"])
        self.assertEqual([item["expr"] for item in io["returns"]], ["x", "0"])
        self.assertEqual([item["name"] for item in io["receivers"]], ["value"])
        self.assertEqual(io["basis"], "static-expressions")

    def test_absolute_import_resolution_unchanged(self):
        _root, r = build({
            "b.py": "def f(a):\n    return a\n",
            "a.py": "from b import f\n\n\ndef x():\n    return f(2)\n",
        })
        self.assertEqual(edge_of(r, "a.py::x", "f").callee_id, "b.py::f")

    def test_absolute_external_import_still_external(self):
        _root, r = build({
            "a.py": "from os.path import join\n\n\ndef x(p):\n    return join(p, 'y')\n",
        })
        e = edge_of(r, "a.py::x", "join")
        self.assertEqual(e.confidence, "unresolved")
        self.assertTrue(e.external)


class TestBomInput(unittest.TestCase):
    def test_bom_file_scanned_without_error(self):
        root, r = build({
            "bommod.py": "def 带BOM(x):\n    return x + 1\n",
        }, bom_files=["bommod.py"])
        s = scan_path(root)
        self.assertEqual(s.errors, [])
        self.assertEqual([f.name for f in s.functions], ["带BOM"])
        self.assertEqual(r.errors, [])

    def test_bom_file_call_resolved(self):
        root, r = build({
            "bommod.py": "def 带BOM(x):\n    return x\n\n\ndef 调用方():\n    return 带BOM(2)\n",
        }, bom_files=["bommod.py"])
        e = edge_of(r, "bommod.py::调用方", "带BOM")
        self.assertEqual(e.callee_id, "bommod.py::带BOM")
        self.assertEqual(e.confidence, "resolved")

    def test_bom_plus_invalid_syntax_still_reported(self):
        root, _r = build({
            "broken.py": "def 坏(:\n    pass\n",
        }, bom_files=["broken.py"])
        s = scan_path(root)
        self.assertEqual(len(s.errors), 1)
        self.assertIn("broken.py", s.errors[0])

    def test_scan_source_strips_only_leading_bom(self):
        # 开头 BOM 去掉；字符串内部的 U+FEFF 属于源码内容，必须保留
        funcs = scan_source("\ufeffdef f():\n    return \"\ufeff\"\n")
        self.assertEqual([f.name for f in funcs], ["f"])

    def test_bom_project_renders_html(self):
        root, r = build({
            "bommod.py": "def 带BOM():\n    return 1\n",
        }, bom_files=["bommod.py"])
        out = Path(root) / "graph.html"
        write_html(build_payload(r, None), out)
        text = out.read_text(encoding="utf-8")
        self.assertIn("带BOM", text)


class TestUtf8Output(unittest.TestCase):
    """真实子进程 + 管道原始 bytes：Windows 默认编码下也必须能直接按 UTF-8 解析。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp) / "中文项目"
        (self.root / "中文包").mkdir(parents=True)
        (self.root / "中文包" / "模块.py").write_text(
            "def 打招呼(名字):\n    return '你好 ' + 名字\n\n\ndef 主流程():\n"
            "    return 打招呼('世界')\n",
            encoding="utf-8")
        (self.root / "坏文件.py").write_text("def 坏(:\n    pass\n", encoding="utf-8")

    def _env(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC)
        env["PYTHONIOENCODING"] = "gbk"     # 模拟 Windows 默认机器编码
        env["PYTHONUTF8"] = "0"
        return env

    def _run(self, *args):
        return subprocess.run([sys.executable, "-m", "makotrace.cli"] + list(args),
                              capture_output=True, env=self._env(), cwd=self.tmp)

    def test_json_commands_are_utf8(self):
        cases = (
            ("calls", str(self.root), "--json"),
            ("scan", str(self.root), "--json"),
            ("graph", str(self.root), "--json"),
        )
        for args in cases:
            with self.subTest(cmd=args[0]):
                proc = self._run(*args)
                # 夹具含坏 Python 文件：scan 系命令按新契约报错退出 1；
                # 本用例测的是「输出必须能按 UTF-8 解析」，退出码非 0 也可测
                self.assertIn(proc.returncode, (0, 1), proc.stderr)
                text = proc.stdout.decode("utf-8")     # 不能是 GBK
                data = json.loads(text)
                self.assertIn("中文包/模块.py::打招呼", text)
                self.assertTrue(data)

    def test_diff_json_is_utf8(self):
        proc = self._run("diff", str(self.root), str(self.root), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(data["summary"]["unchanged"], 2)

    def test_chinese_stderr_is_utf8(self):
        proc = self._run("calls", str(self.root), "--json")
        text = proc.stderr.decode("utf-8")             # GBK 字节在此会解码失败
        self.assertIn("坏文件.py", text)

    def test_query_snapshot_json_is_utf8(self):
        snap = Path(self.tmp) / "snap.html"
        gen = self._run("graph", str(self.root), "--out", str(snap))
        self.assertEqual(gen.returncode, 0, gen.stderr)
        proc = self._run("query", str(snap), "--snapshot", "--action", "summary")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(data["schema_version"], "makotrace.query.v1")


class TestSelfHostScope(unittest.TestCase):
    def test_minified_and_declaration_files_skipped(self):
        root = Path(tempfile.mkdtemp())
        (root / "app.js").write_text("function run() { return 1 }\n", encoding="utf-8")
        (root / "vendor.min.js").write_text("function a(){}function b(){}\n", encoding="utf-8")
        (root / "dagre.min.js").write_text("!function(){}();\n", encoding="utf-8")
        (root / "types.d.ts").write_text("declare function t(): void;\n", encoding="utf-8")
        (root / "mod.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        names = sorted(p.name for p in iter_source_files(root))
        self.assertEqual(names, ["app.js", "mod.py"])

    def test_assets_dir_business_js_still_scanned(self):
        root = Path(tempfile.mkdtemp())
        (root / "assets").mkdir()
        (root / "assets" / "data.js").write_text("function load() { return 1 }\n", encoding="utf-8")
        names = [p.name for p in iter_source_files(root)]
        self.assertEqual(names, ["data.js"])

    def test_self_host_relative_chain(self):
        """自举：把本包源码按包路径复制到临时目录，检查具体跨文件链。"""
        tmp = Path(tempfile.mkdtemp())
        pkg = tmp / "makotrace"
        pkg.mkdir()
        for source in PKG_SRC.glob("*.py"):
            (pkg / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        r = build_call_graph(tmp)
        self.assertEqual(r.errors, [])

        main_to_write = edge_of(r, "makotrace/cli.py::main", "write_html")
        self.assertEqual(main_to_write.callee_id, "makotrace/render.py::write_html")
        self.assertEqual(main_to_write.confidence, "resolved")

        write_to_render = edge_of(r, "makotrace/render.py::write_html", "render_html")
        self.assertEqual(write_to_render.callee_id, "makotrace/render.py::render_html")
        self.assertEqual(write_to_render.confidence, "resolved")

        self.assertEqual(edge_of(r, "makotrace/cli.py::main", "scan_path").callee_id,
                         "makotrace/scanner.py::scan_path")
        self.assertEqual(edge_of(r, "makotrace/cli.py::main", "build_call_graph").callee_id,
                         "makotrace/calls.py::build_call_graph")

        scanned = {n.file for n in r.nodes}
        for edge in r.edges:
            if edge.confidence == "resolved" and edge.callee_id:
                self.assertIn(edge.callee_id.split("::", 1)[0], scanned)

        incoming = {e.caller_id for e in r.edges if e.callee_id == "makotrace/scanner.py::scan_path"}
        self.assertIn("makotrace/cli.py::main", incoming)


if __name__ == "__main__":
    unittest.main()


class TestScanHonestBoundary(unittest.TestCase):
    """scan 的 Python-only 边界：不再把 Vue/JS 当 Python 硬解析报语法错误。"""

    def test_single_vue_file_reports_redirect_not_syntax_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vue = root / "c.vue"
            vue.write_text("<script>const x = 1</script>", encoding="utf-8")
            result = scan_path(vue)
            self.assertEqual(result.files_scanned, 0)
            self.assertEqual(len(result.errors), 1)
            self.assertIn("scan 仅分析 Python", result.errors[0])
            self.assertIn("calls / graph / query", result.errors[0])
            self.assertNotIn("invalid syntax", result.errors[0])

    def test_directory_with_vue_gets_skip_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "c.vue").write_text("<script>const x = 1</script>", encoding="utf-8")
            (root / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
            result = scan_path(root)
            self.assertEqual(result.files_scanned, 1)
            self.assertEqual([n.name for n in result.functions], ["f"])
            self.assertTrue(any("跳过 1 个" in e for e in result.errors))

    def test_single_py_file_still_scans(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            py = root / "a.py"
            py.write_text("def f():\n    return 1\n", encoding="utf-8")
            result = scan_path(py)
            self.assertEqual(result.files_scanned, 1)
            self.assertEqual([n.name for n in result.functions], ["f"])
            self.assertEqual(result.errors, [])


class TestParenFidelity(unittest.TestCase):
    """Codex 实测回归：摘要不得改变运算符优先级语义（括号丢失=语义颠倒）。"""

    def _returns(self, files):
        from makotrace.calls import build_call_graph
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, src in files.items():
                (root / rel).write_text(src, encoding="utf-8")
            r = build_call_graph(root)
            return {e.source.split("::")[-1]: e.expr
                    for e in r.data_edges if e.kind == "return"}

    def test_codex_case_nullish_parenthesized_addition(self):
        exprs = self._returns({"a.js": (
            "function bump(research) {\n"
            "  return (research.installed ?? 0) + 1\n"
            "}\n")})
        self.assertEqual(exprs["bump"], "return (research.installed ?? 0) + 1")

    def test_mixed_and_plain_and_chain(self):
        exprs = self._returns({"a.js": (
            "function mixed(a, b) {\n  return (a + b) * 2\n}\n"
            "function plain(a, b, c) {\n  return a + b * c\n}\n"
            "function neg(a) {\n  return -(a + 1)\n}\n")})
        self.assertEqual(exprs["mixed"], "return (a + b) * 2")
        # AST 不保留源码括号，无法区分 a+(b*c) 原文；策略：宁可多括号不可少括号
        self.assertEqual(exprs["plain"], "return a + (b * c)")
        self.assertEqual(exprs["neg"], "return -(a + 1)")

    def test_scan_exit_code(self):
        import contextlib, io as _io
        from makotrace.cli import main
        # 真错误（单文件 vue 重定向提示也算用户输入错误）→ 退出码 1
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("def broken(:\n", encoding="utf-8")
            out = _io.StringIO()
            with contextlib.redirect_stdout(out):
                code = main(["scan", str(root)])
            self.assertEqual(code, 1)
        # 纯 [提示]（目录含 Vue 跳过）→ 退出码 0
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "c.vue").write_text("<script>const x=1</script>", encoding="utf-8")
            out = _io.StringIO()
            with contextlib.redirect_stdout(out):
                code = main(["scan", str(root)])
            self.assertEqual(code, 0)
