"""scanner 测试：符号提取、参数表示、控制结构计数、结构指纹稳定性。

纯标准库 unittest，无需第三方依赖（pytest 也可直接运行本文件）。
运行：python -m unittest tests.test_scanner
"""

import tempfile
import unittest
from pathlib import Path

from makotrace.scanner import file_key, scan_path, scan_source


def find(funcs, symbol_id):
    matches = [f for f in funcs if f.symbol_id.endswith(symbol_id)]
    if not matches:
        raise AssertionError(
            f"未找到符号 {symbol_id}，现有: {[f.symbol_id for f in funcs]}")
    return matches[0]


class TestExtract(unittest.TestCase):
    def test_top_level_function(self):
        funcs = scan_source(
            "def greet(name, excited=False):\n"
            "    if excited:\n"
            "        return 'hi!'\n"
            "    return 'hi'\n",
            key="m.py",
        )
        self.assertEqual(len(funcs), 1)
        f = funcs[0]
        self.assertEqual(f.symbol_id, "m.py::greet")
        self.assertIsNone(f.class_name)
        self.assertEqual(f.params, ["name", "excited=False"])
        self.assertEqual(f.control, {"if": 1, "return": 2})
        self.assertFalse(f.is_async)

    def test_method_has_class_qualname(self):
        funcs = scan_source(
            "class Service:\n"
            "    def start(self):\n"
            "        pass\n",
            key="m.py",
        )
        self.assertEqual([f.symbol_id for f in funcs], ["m.py::Service.start"])
        self.assertEqual(funcs[0].class_name, "Service")

    def test_nested_function(self):
        funcs = scan_source(
            "def outer():\n"
            "    def inner(x):\n"
            "        return x\n"
            "    return inner\n",
            key="m.py",
        )
        self.assertEqual(
            {f.symbol_id for f in funcs}, {"m.py::outer", "m.py::outer.inner"})
        self.assertIsNone(find(funcs, "outer.inner").class_name)

    def test_async_and_special_params(self):
        funcs = scan_source(
            "async def run(a, /, b=1, *args, c, d=2, **kw):\n"
            "    async with open('x') as fh:\n"
            "        return fh\n",
            key="m.py",
        )
        f = funcs[0]
        self.assertTrue(f.is_async)
        self.assertEqual(f.params, ["a", "/", "b=1", "*args", "c", "d=2", "**kw"])
        self.assertEqual(f.control, {"with": 1, "return": 1})

    def test_control_skips_nested_defs(self):
        # 内层函数的 if 不应计入外层函数
        funcs = scan_source(
            "def outer():\n"
            "    def inner():\n"
            "        if True:\n"
            "            pass\n"
            "    return inner\n",
            key="m.py",
        )
        self.assertEqual(find(funcs, "outer").control, {"return": 1})
        self.assertEqual(find(funcs, "outer.inner").control, {"if": 1})


class TestFingerprint(unittest.TestCase):
    def test_comment_whitespace_docstring_do_not_change(self):
        plain = scan_source(
            "def f(x):\n"
            "    if x:\n"
            "        return 1\n"
            "    return 0\n",
            key="m.py",
        )
        noisy = scan_source(
            "def f(x):\n"
            "    '''docstring 不影响指纹'''\n"
            "\n"
            "    # 一条注释\n"
            "    if x:   # 行尾注释\n"
            "        return 1\n"
            "\n"
            "    # 另一条注释\n"
            "    return 0\n",
            key="m.py",
        )
        self.assertEqual(plain[0].fingerprint, noisy[0].fingerprint)

    def test_body_change_alters_fingerprint(self):
        v1 = scan_source("def f(x):\n    return x\n", key="m.py")
        v2 = scan_source("def f(x):\n    return x + 1\n", key="m.py")
        self.assertNotEqual(v1[0].fingerprint, v2[0].fingerprint)

    def test_param_change_alters_fingerprint(self):
        v1 = scan_source("def f(x):\n    return x\n", key="m.py")
        v2 = scan_source("def f(x, y):\n    return x\n", key="m.py")
        self.assertNotEqual(v1[0].fingerprint, v2[0].fingerprint)


class TestScanPath(unittest.TestCase):
    def test_skips_junk_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "__pycache__").mkdir()
            (tmp_path / "__pycache__" / "junk.py").write_text(
                "def junk():\n    pass\n", encoding="utf-8")
            (tmp_path / ".git").mkdir()
            (tmp_path / ".git" / "hook.py").write_text(
                "def hook():\n    pass\n", encoding="utf-8")
            (tmp_path / "app.py").write_text("def main():\n    pass\n", encoding="utf-8")
            (tmp_path / "pkg").mkdir()
            (tmp_path / "pkg" / "util.py").write_text(
                "def util():\n    pass\n", encoding="utf-8")

            result = scan_path(tmp_path)
            self.assertEqual(result.files_scanned, 2)
            self.assertEqual(
                {f.symbol_id for f in result.functions},
                {"app.py::main", "pkg/util.py::util"})
            self.assertEqual(result.errors, [])

    def test_syntax_error_reported_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "bad.py").write_text("def broken(:\n", encoding="utf-8")
            (tmp_path / "good.py").write_text("def ok():\n    pass\n", encoding="utf-8")
            result = scan_path(tmp_path)
            self.assertEqual(len(result.errors), 1)
            self.assertIn("bad.py", result.errors[0])
            self.assertEqual([f.name for f in result.functions], ["ok"])

    def test_file_key_is_posix_style(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "a").mkdir()
            f = tmp_path / "a" / "b.py"
            f.write_text("def x():\n    pass\n", encoding="utf-8")
            self.assertEqual(file_key(tmp_path, f), "a/b.py")


if __name__ == "__main__":
    unittest.main()
