"""Git 提交对比测试（Week 4）：--diff-git 物化旧修订并与当前工作区比对。"""

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from makotrace.cli import main
from makotrace.gitdiff import GitDiffError, materialize_revision


def git(args, cwd):
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t"] + args,
        cwd=str(cwd), check=True, capture_output=True)


V1 = (
    "def g(n):\n"
    "    return n + 1\n"
    "\n"
    "def f(x):\n"
    "    return g(x)\n"
    "\n"
    "def gone():\n"
    "    return f(1)\n"
)
V2 = (
    "def g(n):\n"
    "    return n + 2\n"          # g 修改
    "\n"
    "def f(x):\n"
    "    return g(x) + h(x)\n"    # f 修改 + 新增调用
    "\n"
    "def h(x):\n"                 # h 新增
    "    return x * 2\n"
)


def make_repo(tmp: Path) -> Path:
    root = tmp / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text(V1, encoding="utf-8")
    git(["init", "-q"], root)
    git(["add", "-A"], root)
    git(["commit", "-q", "-m", "v1"], root)
    (root / "src" / "app.py").write_text(V2, encoding="utf-8")
    git(["add", "-A"], root)
    git(["commit", "-q", "-m", "v2"], root)
    return root


class TestMaterialize(unittest.TestCase):
    def test_materialize_head_parents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp))
            with materialize_revision(root / "src", "HEAD~1") as old_dir:
                self.assertEqual(
                    (old_dir / "app.py").read_text(encoding="utf-8"), V1)
            with materialize_revision(root / "src", "HEAD") as old_dir:
                self.assertEqual(
                    (old_dir / "app.py").read_text(encoding="utf-8"), V2)

    def test_bad_revision_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp))
            with self.assertRaises(GitDiffError):
                with materialize_revision(root, "no-such-rev"):
                    pass

    def test_outside_repo_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "plain"
            empty.mkdir()
            with self.assertRaises(GitDiffError):
                with materialize_revision(empty, "HEAD"):
                    pass


class TestGraphDiffGit(unittest.TestCase):
    def test_cli_graph_diff_git_statuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp))
            # 工作区再做一处未提交修改：新增 u 函数
            (root / "src" / "app.py").write_text(
                V2 + "\n\ndef u():\n    return h(1)\n", encoding="utf-8")
            out = root / "diff.html"
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["graph", str(root / "src"), "--diff-git", "HEAD~1",
                             "--out", str(out)])
            self.assertEqual(code, 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("app.py::h", text)           # v2 提交里新增
            self.assertIn("app.py::gone", text)        # 旧版本删除项保留
            self.assertIn("app.py::u", text)           # 工作区未提交改动也被捕获

    def test_cli_graph_diff_git_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp))
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["graph", str(root / "src"), "--diff-git", "HEAD~1",
                             "--json"])
            self.assertEqual(code, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["meta"]["mode"], "diff")
            statuses = {n["id"]: n["status"] for n in data["nodes"]}
            self.assertEqual(statuses["app.py::h"], "added")
            self.assertEqual(statuses["app.py::gone"], "removed")
            self.assertEqual(statuses["app.py::g"], "modified")

    def test_diff_and_diff_git_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp))
            buf, err = io.StringIO(), io.StringIO()
            import contextlib
            with redirect_stdout(buf), contextlib.redirect_stderr(err):
                code = main(["graph", str(root / "src"), "--diff", str(root / "src"),
                             "--diff-git", "HEAD~1"])
            self.assertEqual(code, 2)

    def test_self_repo_git_diff_smoke(self):
        """用 makoTrace 仓库自己做一次真实 git 对比（Week 4 验收要求）。

        只检查「在真实仓库上跑得通、产出结构正确」：
        新增数量取决于「HEAD~3 到工作区」之间提交了多少东西，提交历史一变就会漂，
        所以不断言具体条数（源码级 diff 的正确性由上面的临时仓库用例覆盖）。
        """
        repo = Path(__file__).resolve().parents[1]
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["graph", str(repo / "src" / "makotrace"),
                         "--diff-git", "HEAD~3", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["meta"]["mode"], "diff")
        self.assertIn("HEAD~3", data["meta"]["old_root"])
        self.assertTrue(data["nodes"])
        statuses = {n["status"] for n in data["nodes"]}
        self.assertTrue(statuses <= {"added", "removed", "modified", "unchanged"}, statuses)
        self.assertIn("edges", data)


if __name__ == "__main__":
    unittest.main()
