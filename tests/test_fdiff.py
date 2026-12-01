"""fdiff 与 CLI 测试：新增/修改/删除判定、注释不误报、重命名=删旧增新。

纯标准库 unittest，无需第三方依赖（pytest 也可直接运行本文件）。
运行：python -m unittest tests.test_fdiff
"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from makotrace.cli import main
from makotrace.fdiff import diff_functions
from makotrace.scanner import scan_source


def diff_sources(old_src: str, new_src: str):
    return diff_functions(
        scan_source(old_src, "app.py"),
        scan_source(new_src, "app.py"),
    )


def run_cli(argv):
    """运行 CLI 并捕获 stdout，返回 (退出码, 输出文本)。"""
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(argv)
    return code, buf.getvalue()


def make_versions(tmp: Path, v1_src: str, v2_src: str):
    v1 = tmp / "v1"
    v2 = tmp / "v2"
    v1.mkdir()
    v2.mkdir()
    (v1 / "app.py").write_text(v1_src, encoding="utf-8")
    (v2 / "app.py").write_text(v2_src, encoding="utf-8")
    return v1, v2


class TestDiff(unittest.TestCase):
    def test_added_removed_modified(self):
        result = diff_sources(
            "def keep():\n"
            "    return 1\n"
            "\n"
            "def changed(a):\n"
            "    return a\n"
            "\n"
            "def gone():\n"
            "    pass\n",
            "def keep():\n"
            "    return 1\n"
            "\n"
            "def changed(a):\n"
            "    return a * 2\n"
            "\n"
            "def fresh():\n"
            "    pass\n",
        )
        self.assertEqual([r.symbol_id for r in result.added], ["app.py::fresh"])
        self.assertEqual([r.symbol_id for r in result.removed], ["app.py::gone"])
        self.assertEqual([r.symbol_id for r in result.modified], ["app.py::changed"])
        self.assertEqual(result.unchanged_count, 1)

    def test_comment_only_change_not_flagged(self):
        result = diff_sources(
            "def f():\n    return 1\n",
            "# 头部注释\ndef f():\n    '''新增 docstring'''\n"
            "    # 尾注释\n    return 1\n",
        )
        self.assertEqual(result.all_changes, [])
        self.assertEqual(result.unchanged_count, 1)

    def test_rename_is_delete_and_add(self):
        result = diff_sources(
            "def old_name(x):\n    return x\n",
            "def new_name(x):\n    return x\n",
        )
        self.assertEqual([r.status for r in result.removed], ["removed"])
        self.assertEqual([r.status for r in result.added], ["added"])
        self.assertEqual(result.unchanged_count, 0)

    def test_param_change_detail(self):
        result = diff_sources(
            "def f(a):\n    return a\n",
            "def f(a, b):\n    return a\n",
        )
        self.assertEqual(len(result.modified), 1)
        self.assertIn("参数变化", result.modified[0].detail)

    def test_lineno_shift_not_a_change(self):
        # 前面插入无关语句导致行号平移，不应视为函数变化
        result = diff_sources(
            "X = 1\n\n\ndef f():\n    return 1\n",
            "X = 1\nY = 2\n\n\ndef f():\n    return 1\n",
        )
        self.assertEqual(result.all_changes, [])
        self.assertEqual(result.unchanged_count, 1)


class TestCli(unittest.TestCase):
    def test_diff_human_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            v1, v2 = make_versions(
                Path(tmp),
                "def f(a):\n    return a\n\n\ndef gone():\n    pass\n",
                "def f(a):\n    return a + 1\n\n\ndef fresh():\n    pass\n",
            )
            code, out = run_cli(["diff", str(v1), str(v2)])
            self.assertEqual(code, 0)
            self.assertIn("app.py::f", out)
            self.assertIn("修改", out)
            self.assertIn("app.py::fresh", out)
            self.assertIn("新增", out)
            self.assertIn("app.py::gone", out)
            self.assertIn("删除", out)

    def test_diff_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            v1, v2 = make_versions(
                Path(tmp),
                "def f():\n    pass\n",
                "def f():\n    return 1\n",
            )
            code, out = run_cli(["diff", str(v1), str(v2), "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(
                data["summary"],
                {"added": 0, "modified": 1, "removed": 0, "unchanged": 0})

    def test_scan_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "m.py").write_text("def f(x):\n    return x\n", encoding="utf-8")
            code, out = run_cli(["scan", str(tmp_path), "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["function_count"], 1)
            self.assertEqual(data["functions"][0]["symbol_id"], "m.py::f")


if __name__ == "__main__":
    unittest.main()
