"""Git 提交对比支持（Week 4）：把某个修订版物化成目录快照，复用现有 Diff 管线。

用法（CLI 层）：makotrace graph <路径> --diff-git REV
- REV 为任意 git 修订号（HEAD~1、分支名、commit hash）
- 新版本 = 指定路径的**当前工作区**（含未提交改动）；旧版本 = REV 时的同名范围
- 只物化 makoTrace 支持的源码扩展名；跳过依赖/构建产物目录与 .min.js

诚实边界：
- 需要目标路径位于 git 仓库内且 git 可用；不在此情形时如实报错
- 子目录扫描范围按路径前缀映射到 REV；REV 中不存在的文件视为「当时还没有」
"""

from __future__ import annotations

import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

from .scanner import JS_SKIP_DIRS, _LANG_EXTS


class GitDiffError(Exception):
    """git 仓库不可用 / 修订号无法解析等用户可见错误。"""


def _git(args: List[str], cwd: Path, binary: bool = False):
    # 注意：errors 单独出现会隐式开启文本模式（Python 3.9 行为），binary 时必须一并置空
    proc = subprocess.run(
        ["git"] + args, cwd=str(cwd), capture_output=True,
        text=not binary, encoding=None if binary else "utf-8",
        errors=None if binary else "replace")
    if proc.returncode != 0:
        stderr = proc.stderr or b""
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        raise GitDiffError(f"git {' '.join(args[:2])} 失败: {stderr.strip()[:200]}")
    return proc.stdout


def _list_revision_files(root: Path, rev: str, prefix: str) -> List[str]:
    # pathspec 相对 cwd 解析，因此统一从仓库根目录执行，避免子目录语义歧义
    toplevel = Path(_git(["rev-parse", "--show-toplevel"], root).strip())
    out = _git(["ls-tree", "-r", "--name-only", rev, "--", prefix or "."], toplevel)
    files = []
    for rel in out.splitlines():
        rel = rel.strip()
        if not rel or "\\" in rel:
            continue
        path = Path(rel)
        if path.name.endswith(".min.js"):
            continue
        if path.suffix.lower() not in _LANG_EXTS:
            continue
        if any(part in JS_SKIP_DIRS for part in path.parts):
            continue
        files.append(rel)
    return files


@contextmanager
def materialize_revision(path: Path, rev: str) -> Iterator[Path]:
    """把 REV 时 <path> 范围内的源码物化到临时目录，yield 临时目录 Path。

    新版本侧应使用当前工作区（含未提交改动），由调用方自行扫描。
    """
    path = Path(path).resolve()
    try:
        inside = _git(["rev-parse", "--is-inside-work-tree"], path).strip()
    except (OSError, GitDiffError) as exc:
        raise GitDiffError(f"{path} 不在 git 仓库内或 git 不可用：{exc}")
    if inside != "true":
        raise GitDiffError(f"{path} 不在 git 工作区内")

    _git(["rev-parse", "--verify", rev + "^{commit}"], path)   # 校验修订号
    prefix = _git(["rev-parse", "--show-prefix"], path).strip().replace("\\", "/")
    rel_files = _list_revision_files(path, rev, prefix)

    with tempfile.TemporaryDirectory(prefix="makotrace-git-") as tmp:
        tmp_dir = Path(tmp)
        for rel in rel_files:
            # 去掉仓库前缀，映射回「以 path 为根」的相对结构
            if prefix and rel.startswith(prefix):
                out_rel = rel[len(prefix):]
            else:
                out_rel = rel
            if not out_rel or out_rel.startswith(".."):
                continue
            content = _git(["show", f"{rev}:{rel}"], path, binary=True)
            out_path = tmp_dir / Path(out_rel)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(content)
        yield tmp_dir
