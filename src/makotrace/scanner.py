"""AST 扫描器：提取函数/方法符号、参数、控制结构与结构指纹。

Week 1 范围（对应 Notion 计划）：
- 扫描目录或单个 .py 文件（跳过 .git/__pycache__/.venv 等噪声目录）
- 提取函数、方法（类限定名）、参数简化表示、主要控制结构计数
- 结构指纹：基于 docstring 剥离后的 AST dump 哈希；
  注释、空白、格式、docstring 变化均不改变指纹（ast 本身不含注释/空白）
- 已知边界：本机 Python 3.9 解析器，无法解析 3.10+ 语法（如 match 语句），
  此类文件计入 errors 而不是假装成功
"""

from __future__ import annotations

import ast
import hashlib
import os
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from .model import FunctionInfo, ScanResult

SKIP_DIRS = {
    ".git", "__pycache__", ".venv", "venv", "node_modules",
    "build", "dist", ".idea", ".vscode", ".pytest_cache",
}
# JS 生态的构建产物/依赖目录（uni-app: unpackage / miniprogram_npm）
JS_SKIP_DIRS = SKIP_DIRS | {"unpackage", "miniprogram_npm", "coverage", ".cache"}

# 多语言支持（P2）：scan 仍仅 Python；calls/graph 覆盖全部已登记语言
_LANG_EXTS = {
    ".py": "python",
    ".js": "js", ".mjs": "js",
    ".ts": "ts", ".tsx": "tsx",       # Round 3：TypeScript（需 tree-sitter-typescript）
    ".vue": "vue",
    ".html": "html", ".htm": "html",
}

_FUNC_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)
_DOCSTRING_HOLDER = (ast.Module, ast.ClassDef) + _FUNC_TYPES

# 计入「主要控制结构」的节点类型名 -> 展示名（供 Week 3 悬停卡片复用）
_CONTROL_NAMES = {
    "If": "if",
    "For": "for",
    "AsyncFor": "for",
    "While": "while",
    "Try": "try",
    "With": "with",
    "AsyncWith": "with",
    "Return": "return",
    "Raise": "raise",
    "Assert": "assert",
}


def iter_python_files(root: Path) -> Iterator[Path]:
    """按稳定顺序产出待扫描的 .py 文件。

    单文件输入必须自身是 Python（按扩展名判定）：其他受支持语言交给
    calls/graph 管线，这里喂给 ast.parse 只会产生误导性的语法错误。
    """
    root = Path(root)
    if root.is_file():
        if root.suffix.lower() == ".py":
            yield root
        return
    for path in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def source_lang(path: Path) -> Optional[str]:
    """按扩展名登记语言；未登记返回 None（视为不分析）。"""
    return _LANG_EXTS.get(Path(path).suffix.lower())


def iter_source_files(root: Path) -> Iterator[Path]:
    """产出全部受支持语言的源文件（Python + JS/Vue/HTML）。

    用 os.walk 目录剪枝跳过 node_modules/unpackage 等，避免大前端项目扫描被拖死。
    """
    root = Path(root)
    if root.is_file():
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in JS_SKIP_DIRS)
        for name in sorted(filenames):
            if name.endswith(".min.js"):
                continue                     # 压缩产物不是源码（如内嵌的 cytoscape.min.js）
            if name.endswith(".d.ts"):
                continue                     # TS 声明文件：类型层，无运行时逻辑
            path = Path(dirpath) / name
            if path.suffix.lower() in _LANG_EXTS:
                yield path


def file_key(root: Path, path: Path) -> str:
    """文件在扫描内的稳定标识：相对根目录的 posix 风格路径。"""
    if Path(root).is_file():
        return Path(path).name
    try:
        rel = Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        rel = Path(Path(path).name)
    return rel.as_posix()


def format_params(args: ast.arguments) -> List[str]:
    """参数列表的简化表示：位置参数、/ 分隔、默认值、*args、kw-only、**kwargs。"""

    def default_repr(node: ast.expr) -> str:
        try:
            return ast.unparse(node)
        except Exception:
            return "?"

    out: List[str] = []
    posonly = list(getattr(args, "posonlyargs", []))
    plain = list(args.args)
    positional = posonly + plain
    defaults = list(args.defaults)
    first_default = len(positional) - len(defaults)
    for i, a in enumerate(positional):
        name = a.arg
        if i >= first_default:
            name += "=" + default_repr(defaults[i - first_default])
        out.append(name)
    if posonly:
        out.insert(len(posonly), "/")
    if args.vararg is not None:
        out.append("*" + args.vararg.arg)
    elif args.kwonlyargs:
        out.append("*")
    for a, d in zip(args.kwonlyargs, args.kw_defaults):
        name = a.arg
        if d is not None:
            name += "=" + default_repr(d)
        out.append(name)
    if args.kwarg is not None:
        out.append("**" + args.kwarg.arg)
    return out


def count_control(func: ast.AST) -> Dict[str, int]:
    """统计函数自身的控制结构；不深入嵌套函数/类（它们是独立符号）。"""
    counts: Dict[str, int] = {}

    def walk(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _FUNC_TYPES + (ast.ClassDef,)):
                continue
            kind = _CONTROL_NAMES.get(type(child).__name__)
            if kind is not None:
                counts[kind] = counts.get(kind, 0) + 1
            walk(child)

    walk(func)
    return counts


def _strip_docstrings_deep(func: ast.AST) -> None:
    """就地剥离本函数及内部所有嵌套定义的 docstring（仅指纹计算前调用）。"""
    for node in ast.walk(func):
        if isinstance(node, _DOCSTRING_HOLDER):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                node.body = body[1:] if len(body) > 1 else [ast.Pass()]


def structural_fingerprint(func: ast.AST) -> str:
    """AST 结构指纹：sha256(docstring 剥离后的 dump)。

    dump 不含行号等位置属性，因此纯格式/注释变化不会改变指纹。
    指纹一致 ≠ 行为等价，仅用于「结构是否变化」的判定。
    """
    _strip_docstrings_deep(func)
    dump = ast.dump(func, include_attributes=False)
    return hashlib.sha256(dump.encode("utf-8")).hexdigest()


def extract_function_nodes(tree: ast.Module):
    """产出 (限定名, 类限定名, 函数节点)，供需要 AST 节点的分析（如调用图）复用。

    限定名规则与 FunctionInfo.symbol_id 一致：顶层函数、Class.method、outer.inner。
    """
    def visit(node: ast.AST, prefix: str, class_name: Optional[str]):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _FUNC_TYPES):
                qual = f"{prefix}.{child.name}" if prefix else child.name
                yield qual, class_name, child
                yield from visit(child, qual, None)   # 嵌套函数不属于任何类
            elif isinstance(child, ast.ClassDef):
                qual = f"{prefix}.{child.name}" if prefix else child.name
                yield from visit(child, qual, qual)   # 类内方法带类限定名

    yield from visit(tree, "", None)


def extract_functions(tree: ast.Module, key: str) -> List[FunctionInfo]:
    """从一棵解析树中提取全部函数/方法符号（含嵌套函数）。"""
    funcs: List[FunctionInfo] = []
    for qual, class_name, node in extract_function_nodes(tree):
        control = count_control(node)
        doc = ast.get_docstring(node)   # 必须在指纹计算前读取：指纹会就地剥离 docstring
        funcs.append(FunctionInfo(
            symbol_id=f"{key}::{qual}",
            name=node.name,
            file=key,
            class_name=class_name,
            params=format_params(node.args),
            lineno=node.lineno,
            end_lineno=getattr(node, "end_lineno", None) or node.lineno,
            control=control,
            fingerprint=structural_fingerprint(node),
            doc_summary=doc.strip().splitlines()[0] if doc else None,
            is_async=isinstance(node, ast.AsyncFunctionDef),
        ))
    return funcs


def scan_source(source: str, key: str = "<source>") -> List[FunctionInfo]:
    """扫描一段源码文本（主要供测试使用）。

    只去掉开头的 UTF-8 BOM（\ufeff）：字符串内部的 U+FEFF 属于源码内容，不能动。
    """
    if source.startswith("\ufeff"):
        source = source[1:]
    return extract_functions(ast.parse(source), key)


def scan_path(root: Path) -> ScanResult:
    """扫描目录或单个文件，返回全部函数符号与错误列表。"""
    root = Path(root)
    functions: List[FunctionInfo] = []
    errors: List[str] = []
    files_scanned = 0

    skipped_js = 0
    if root.is_dir():
        for path in iter_source_files(root):
            if source_lang(path) not in (None, "python"):
                skipped_js += 1
    if root.is_file() and root.suffix.lower() != ".py":
        lang = source_lang(root) or "未知扩展名"
        errors.append(f"{root.name}: scan 仅分析 Python（检测到 {lang}）；"
                      f"调用图请使用 calls / graph / query")
    for path in iter_python_files(root):
        key = file_key(root, path)
        files_scanned += 1
        try:
            source = path.read_text(encoding="utf-8-sig")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError, ValueError) as exc:
            errors.append(f"{key}: {exc}")
            continue
        functions.extend(extract_functions(tree, key))

    functions.sort(key=lambda f: (f.file, f.lineno, f.name))
    if skipped_js:
        errors.append(f"[提示] 跳过 {skipped_js} 个 JS/Vue/TS 文件：scan 仅分析 Python；"
                      f"调用图请使用 calls / graph / query")
    return ScanResult(
        root=str(root),
        files_scanned=files_scanned,
        functions=functions,
        errors=errors,
    )
