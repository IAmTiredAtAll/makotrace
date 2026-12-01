"""Recover Python branch evidence from embedded sources for overview grouping."""
import ast
from collections import defaultdict

from .scanner import extract_function_nodes


def python_guards(payload):
    result = {}
    for file, source in (payload.get("sources") or {}).get("new", {}).items():
        if not file.endswith(".py"):
            continue
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        for qual, _, function in extract_function_nodes(tree):
            found = defaultdict(list)

            def visit(node, guards):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    return
                if isinstance(node, ast.Call):
                    found[node.lineno].append(guards)
                if isinstance(node, ast.If):
                    visit(node.test, guards)
                    expr = ast.get_source_segment(source, node.test) or ast.unparse(node.test)
                    for child in node.body:
                        visit(child, guards + [("if", expr, "positive")])
                    for child in node.orelse:
                        visit(child, guards + [("if", expr, "negative")])
                    return
                if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
                    condition = node.test if isinstance(node, ast.While) else node.iter
                    visit(condition, guards)
                    expr = ast.get_source_segment(source, condition) or ast.unparse(condition)
                    for child in node.body:
                        visit(child, guards + [("while" if isinstance(node, ast.While) else "for", expr, "body")])
                    for child in node.orelse:
                        visit(child, guards)
                    return
                for child in ast.iter_child_nodes(node):
                    visit(child, guards)

            for child in function.body:
                visit(child, [])
            for line, alternatives in found.items():
                # A line can contain multiple calls. Retain only guards common to
                # every call on it rather than inventing a column-level pairing.
                shared = [guard for guard in alternatives[0] if all(guard in other for other in alternatives[1:])]
                if shared:
                    result[file + "::" + qual, line] = [{"kind": kind, "expr": expr, "branch": branch} for kind, expr, branch in shared]
    return result
