"""Conservative JS numeric evidence. Never execute analyzed code or open paths from a snapshot."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Hard cap for branch candidates.  Exceeding it must turn into "unknown" rather
# than silently dropping alternatives or asserting one value.
CANDIDATE_BUDGET = 8
_MAX_COMBINATIONS = 256
EVAL_STEP_LIMIT = 512


def member_path(node):
    """A syntactic path only. Equal names in different scopes need not alias."""
    parts = []
    while getattr(node, "type", "") == "MemberExpression":
        if node.computed or getattr(node.property, "type", "") != "Identifier":
            return None
        parts.append(node.property.name)
        node = node.object
    base = getattr(node, "type", "")
    if base == "Identifier":
        root = node.name
    elif base == "ThisExpression":
        root = "this"
    else:
        return None
    return ".".join([root, *reversed(parts)])


def _number(value):
    return type(value) in (int, float) and abs(value) <= 2**53 - 1 and math.isfinite(value)


def _reject_constant(value):
    raise ValueError("non-finite JSON number: " + str(value))


def _display_config(value):
    """Keep source clues while bounding snapshot size for composite JSON values."""
    if _number(value) or isinstance(value, bool) or value is None:
        return value
    if isinstance(value, str):
        return value if len(value) <= 120 else value[:120] + "…"
    if isinstance(value, list):
        return f"<array:{len(value)}>"
    if isinstance(value, dict):
        return f"<object:{len(value)}>"
    if isinstance(value, (int, float)):
        return f"<number_out_of_range>"
    return f"<{type(value).__name__}>"


def _load_table(root, file, spec):
    if not spec.startswith(("./", "../")) or not spec.endswith(".json") or ":" in spec or "\\" in spec:
        return None
    try:
        base = Path(root).resolve()
        path = (base / Path(file).parent / spec).resolve()
        key = path.relative_to(base).as_posix()
        if not path.is_file() or path.stat().st_size > 65536:
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=_reject_constant)
        if isinstance(data, dict):
            return key, data
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _lookup_shape(fn, table):
    """Whitelist two whole function bodies, including the sign guard if present.

    Compare parsed nodes, not source substrings. A changed guard or extra
    statement must disable folding. Identifiers may vary across projects.
    """
    from .js_parser import JSParseError, parse_js
    if (fn.type != "FunctionDeclaration" or len(fn.params) != 1
            or fn.params[0].type != "Identifier" or getattr(fn, "async", False)
            or getattr(fn, "generator", False)):
        return None
    p = fn.params[0].name
    body = fn.body.body
    if len(body) == 1:
        ret = getattr(body[0], "argument", None)
        if (body[0].type == "ReturnStatement" and getattr(ret, "type", "") == "MemberExpression"
                and ret.computed and member_path(ret.object) == table and member_path(ret.property) == p
                and p != table):
            return "lookup"
        return None
    if len(body) not in (3, 4) or body[-1].type != "ReturnStatement":
        return None
    names = []
    for statement in body[-3:-1]:
        if statement.type != "VariableDeclaration" or len(statement.declarations) != 1:
            return None
        name = getattr(statement.declarations[0].id, "name", None)
        if not name:
            return None
        names.append(name)
    neg, val = names
    if len({table, p, neg, val}) != 4:
        return None
    guard = (rf"if (typeof {p} !== 'string' || !/^(\+{{1,4}}|-{{1,4}})$/.test({p})) return null;"
             if len(body) == 4 else "")
    pattern = (f"function convert({p}) {{ {guard} const {neg} = {p}[0] === '-';"
               f"const {val} = {table}['+'.repeat({p}.length)]; return {neg} ? -{val} : {val}; }}")
    try:
        expected = parse_js(pattern).body[0].body.toDict()
    except JSParseError:
        return None
    if fn.body.toDict() == expected:
        return "signed"
    return None


def lookup_rules(units, root):
    rules = {}
    if root is None:
        return rules
    for file, unit in units.items():
        for table, (spec, imported) in unit.imports.items():
            if imported != "default" or not spec.endswith(".json"):
                continue
            for sym in unit.symbols:
                fn = sym.node
                if "." in sym.qual or getattr(fn, "type", "") != "FunctionDeclaration":
                    continue
                shape = _lookup_shape(fn, table)
                if shape:
                    found = _load_table(root, file, spec)
                    if found:
                        rules[f"{file}::{sym.qual}"] = (shape, *found, fn.loc.start.line + sym.base_line - 1)
    return rules


# ---------------------------------------------------------------- expression evidence

@dataclass(frozen=True)
class _Val:
    """One candidate value.

    kind == "num":    absolute constant (coef 0, const = value)
    kind == "target": target field plus const (coef 1), i.e. pre-bound delta = const
    kind == "null":   nullish literal/identifier
    kind == "unknown": insufficient evidence
    neg_sub remembers that this candidate came from subtracting a negative term.
    """

    kind: str
    coef: int = 0
    const: Any = 0
    neg_sub: bool = False
    # Correlated branch choices: ((conditional_node_id, branch_index), ...).
    # Two references to the same const/conditional must keep the same choice.
    choices: Tuple[Tuple[int, int], ...] = ()


_UNKNOWN = _Val("unknown")
_NULL = _Val("null")


def _unk(choices=()):
    return _Val("unknown", choices=choices)


def _num(value, neg_sub=False, choices=()):
    return _Val("num", 0, value, neg_sub, choices) if _number(value) else _unk(choices)


def _target(const, neg_sub=False, choices=()):
    return _Val("target", 1, const, neg_sub, choices) if _number(const) else _unk(choices)


def _merge_choices(left, right):
    merged = dict(left or ())
    for marker, branch in right or ():
        if marker in merged and merged[marker] != branch:
            return None
        merged[marker] = branch
    return tuple(sorted(merged.items()))


def _with_choices(value, choices):
    return _Val(value.kind, value.coef, value.const, value.neg_sub, choices)


def _tag_choice(values, marker, branch):
    out = []
    for value in values:
        choices = _merge_choices(value.choices, ((marker, branch),))
        if choices is not None:
            out.append(_with_choices(value, choices))
    return out or [_UNKNOWN]


def _with_extra_choices(values, extra):
    out = []
    for value in values:
        choices = _merge_choices(value.choices, extra)
        if choices is not None:
            out.append(_with_choices(value, choices))
    return out or [_UNKNOWN]


def _collapse_values(options):
    """Drop internal choice bookkeeping for presentation; keep distinct values."""
    out = []
    seen = set()
    for value in options:
        key = (value.kind, value.coef, value.const, value.neg_sub)
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out or [_UNKNOWN]


def _val_key(value):
    return (value.kind, value.coef, value.const, value.neg_sub, value.choices)


def _iter_children(node):
    out = []
    for name, value in vars(node).items():
        if name in ("loc", "range", "tokens", "comments"):
            continue
        if isinstance(getattr(value, "type", None), str):
            out.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(getattr(item, "type", None), str):
                    out.append(item)
    return out


def _mentions_target(node, target):
    if target is None or node is None:
        return False
    stack = [node]
    seen = set()
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if len(seen) > EVAL_STEP_LIMIT:
            return True                 # too large to prove; treat as target-dependent
        if member_path(current) == target:
            return True
        stack.extend(_iter_children(current))
    return False


def _merge_options(items, evidence):
    out: List[_Val] = []
    seen = set()
    count = 0
    for item in items:
        count += 1
        if count > _MAX_COMBINATIONS:
            evidence["candidate_budget_exceeded"] = True
            break
        if item is None:
            continue
        key = _val_key(item)
        if key in seen:
            continue
        if len(out) >= CANDIDATE_BUDGET:
            evidence["candidate_budget_exceeded"] = True
            break
        seen.add(key)
        out.append(item)
    if not out:
        out = [_UNKNOWN]
    if evidence.get("candidate_budget_exceeded"):
        out = [item for item in out if item.kind != "unknown"]
        if len(out) >= CANDIDATE_BUDGET:
            out = out[:CANDIDATE_BUDGET - 1]
        out.append(_UNKNOWN)
    return out


def _scope_of(collector, node):
    return getattr(getattr(collector, "unit", None), "node_scopes", {}).get(id(node), 0)


def _is_bound(collector, name, node):
    unit = getattr(collector, "unit", None)
    if unit is None:
        return False
    scope = _scope_of(collector, node)
    try:
        bound, _ = unit.lookup(name, scope)
    except (KeyError, AttributeError):
        bound = False
    return bool(bound or name in getattr(unit, "imports", {}))


def _clamp_wrapper(node, collector):
    """Return (max|min, bound, inner) only for unshadowed builtin Math.max/min."""
    if getattr(node, "type", "") != "CallExpression":
        return None
    callee = getattr(node, "callee", None)
    if getattr(callee, "type", "") != "MemberExpression" or getattr(callee, "computed", False):
        return None
    obj, prop = getattr(callee, "object", None), getattr(callee, "property", None)
    if getattr(obj, "type", "") != "Identifier" or obj.name != "Math":
        return None
    if getattr(prop, "type", "") != "Identifier" or prop.name not in ("max", "min"):
        return None
    if getattr(getattr(collector, "unit", None), "mutated_math", False):
        return None
    if _is_bound(collector, "Math", obj):
        return None
    args = getattr(node, "arguments", [])
    if len(args) != 2:
        return None
    first = args[0]
    bound = None
    if getattr(first, "type", "") == "Literal" and _number(getattr(first, "value", None)):
        bound = first.value
    elif (getattr(first, "type", "") == "UnaryExpression" and first.operator == "-"
          and getattr(first.argument, "type", "") == "Literal"
          and _number(getattr(first.argument, "value", None))):
        bound = -first.argument.value
    if bound is None:
        return None
    return prop.name, bound, args[1]


def _apply_bounds_value(value, bounds):
    if not _number(value):
        return None
    current = value
    for bound in bounds or []:
        kind, limit = bound.get("kind"), bound.get("bound")
        if not _number(limit):
            return None
        current = max(limit, current) if kind == "max" else min(limit, current)
        if not _number(current):
            return None
    return current


def _record_meta(evidence, meta):
    evidence.setdefault("_meta", []).append(meta)


def _record_via(evidence, name, line):
    evidence.setdefault("_vias", []).append({"via": name, "via_line": line})


def _rule_call_value(node, collector, evidence):
    if len(getattr(node, "arguments", [])) != 1:
        return None
    arg = node.arguments[0]
    if (getattr(arg, "type", "") != "Literal" or getattr(arg, "regex", None)
            or not isinstance(getattr(arg, "value", None), str) or len(arg.value) > 128):
        return None
    if id(node) not in getattr(getattr(collector, "unit", None), "call_scopes", {}):
        return None
    try:
        target, _kind, confidence, *_ = collector.resolve_call(
            node, collector.unit, collector.units, collector.keys)
    except Exception:
        return None
    if confidence != "resolved" or target not in collector.rules:
        return None
    shape, path, data, line = collector.rules[target]
    raw_key = arg.value
    key = raw_key
    if shape == "signed":
        if not re.fullmatch(r"\+{1,4}|-{1,4}", raw_key):
            _record_meta(evidence, {"callee": target, "callee_line": line,
                                    "argument": raw_key, "config": path, "key": raw_key})
            return _UNKNOWN
        key = "+" * len(raw_key)
    meta = {"callee": target, "callee_line": line, "argument": raw_key,
            "config": path, "key": key}
    if key not in data:
        meta["configured_present"] = False
        _record_meta(evidence, meta)
        return _UNKNOWN
    raw = data[key]
    meta["configured"] = _display_config(raw)
    meta["configured_present"] = True
    if not _number(raw):
        meta["value_unknown"] = True
        _record_meta(evidence, meta)
        return _UNKNOWN
    value = -raw if shape == "signed" and raw_key.startswith("-") else raw
    meta["returned"] = value
    _record_meta(evidence, meta)
    return _num(value)


def _safe_power(base, exponent):
    if not (_number(base) and _number(exponent)):
        return None
    if base == 0:
        if exponent == 0:
            return 1
        return 0 if exponent > 0 else None
    if base == 1:
        return 1
    if base == -1:
        if float(exponent).is_integer():
            return 1 if int(exponent) % 2 == 0 else -1
        return None
    if base < 0 and not float(exponent).is_integer():
        return None
    if abs(exponent) > 64:
        return None
    try:
        value = base ** exponent
    except (ArithmeticError, OverflowError, ValueError):
        return None
    return value if _number(value) else None


def _combine_binary(left, right, operator):
    choices = _merge_choices(left.choices, right.choices)
    if choices is None:
        return None
    if left.kind == "unknown" or right.kind == "unknown":
        return _unk(choices)
    if left.kind == "null" or right.kind == "null":
        return _unk(choices)
    if operator in ("+", "-"):
        if left.kind not in ("num", "target") or right.kind not in ("num", "target"):
            return _unk(choices)
        lc = left.coef if left.kind == "target" else 0
        rc = right.coef if right.kind == "target" else 0
        if operator == "+":
            coef, const = lc + rc, left.const + right.const
        else:
            coef, const = lc - rc, left.const - right.const
        if coef not in (0, 1) or not _number(const):
            return _unk(choices)
        neg = left.neg_sub or right.neg_sub
        if operator == "-" and right.kind == "num" and right.const < 0:
            neg = True
        return _Val("num" if coef == 0 else "target", coef, const, neg, choices)
    if operator in ("*", "/", "**"):
        if left.kind != "num" or right.kind != "num":
            return _unk(choices)
        if operator == "*":
            value = left.const * right.const
        elif operator == "/":
            if right.const == 0:
                return _unk(choices)
            value = left.const / right.const
        else:
            value = _safe_power(left.const, right.const)
        if value is None or not _number(value):
            return _unk(choices)
        return _num(value, left.neg_sub or right.neg_sub, choices)
    return _unk(choices)


def _eval_expr(node, collector, evidence, target=None, const_stack=()):
    if evidence is not None:
        steps = evidence.get("_steps", 0) + 1
        if steps > EVAL_STEP_LIMIT:
            evidence["_eval_limited"] = True
            return [_UNKNOWN]
        evidence["_steps"] = steps
    t = getattr(node, "type", "")
    if t == "ChainExpression":
        return _eval_expr(getattr(node, "expression", None), collector, evidence, target, const_stack)
    if t == "Literal":
        if getattr(node, "regex", None):
            return [_UNKNOWN]
        value = node.value
        if value is None:
            return [_NULL]
        if isinstance(value, bool):
            return [_UNKNOWN]
        if _number(value):
            return [_num(value)]
        return [_UNKNOWN]
    if t == "Identifier":
        name = node.name
        if name == "undefined" and not _is_bound(collector, name, node):
            return [_NULL]
        constants = getattr(collector, "constants", {})
        if name in constants and name not in const_stack:
            init = constants[name]
            line = getattr(getattr(init, "loc", None), "start", None)
            if line is not None:
                _record_via(evidence, name, line.line + getattr(collector, "base_line", 1) - 1)
            cache = evidence.setdefault("_const_cache", {})
            cache_key = (id(init), target, const_stack)
            if cache_key in cache:
                return list(cache[cache_key])
            # A const that captured x.v is historical evidence.  Re-evaluating
            # its initializer as the current x.v would turn an old snapshot into
            # a wrong zero delta after later writes/calls.
            if target is not None and _mentions_target(init, target):
                cache[cache_key] = [_UNKNOWN]
                return [_UNKNOWN]
            result = _eval_expr(init, collector, evidence, target, const_stack + (name,))
            cache[cache_key] = list(result)
            return result
        return [_UNKNOWN]
    if t == "MemberExpression":
        path = member_path(node)
        if target is not None and path == target:
            return [_target(0)]
        return [_UNKNOWN]
    if t == "UnaryExpression":
        operator = node.operator
        if operator == "void":
            return [_NULL]
        values = _eval_expr(node.argument, collector, evidence, target, const_stack)
        if operator == "-":
            out = []
            for value in values:
                if value.kind == "num":
                    out.append(_num(-value.const, value.neg_sub, value.choices))
                else:
                    out.append(_unk(value.choices))
            return _merge_options(out, evidence)
        if operator == "+":
            out = []
            for value in values:
                if value.kind == "num":
                    out.append(value)
                else:
                    out.append(_unk(value.choices))
            return _merge_options(out, evidence)
        return [_UNKNOWN]
    if t == "BinaryExpression":
        left = _eval_expr(node.left, collector, evidence, target, const_stack)
        right = _eval_expr(node.right, collector, evidence, target, const_stack)
        items = (_combine_binary(a, b, node.operator) for a in left for b in right)
        return _merge_options(items, evidence)
    if t == "LogicalExpression":
        operator = node.operator
        left = _eval_expr(node.left, collector, evidence, target, const_stack)
        needs_right = False
        if operator == "??":
            needs_right = any(v.kind != "num" for v in left)
        elif operator == "||":
            needs_right = any(v.kind == "null" or (v.kind == "num" and v.const == 0)
                              or v.kind in ("unknown", "target") for v in left)
        elif operator == "&&":
            needs_right = any((v.kind == "num" and v.const != 0)
                              or v.kind in ("target", "unknown") for v in left)
        right = (_eval_expr(node.right, collector, evidence, target, const_stack)
                 if needs_right or operator == "&&" else [])
        out = []
        right_values = right or [_UNKNOWN]
        if operator == "??":
            for value in left:
                if value.kind == "null":
                    out.extend(_with_extra_choices(right_values, value.choices))
                elif value.kind == "num":
                    out.append(value)
                else:
                    out.append(_unk(value.choices))
                    out.extend(_with_extra_choices(right_values, value.choices))
        elif operator == "||":
            for value in left:
                if value.kind == "null":
                    out.extend(_with_extra_choices(right_values, value.choices))
                elif value.kind == "num":
                    if value.const == 0:
                        out.extend(_with_extra_choices(right_values, value.choices))
                    else:
                        out.append(value)
                else:
                    out.append(_unk(value.choices))
                    out.extend(_with_extra_choices(right_values, value.choices))
        elif operator == "&&":
            for value in left:
                if value.kind == "null" or (value.kind == "num" and value.const == 0):
                    out.append(value)
                elif value.kind == "num":
                    out.extend(_with_extra_choices(right_values, value.choices))
                else:
                    out.append(_unk(value.choices))
                    out.extend(_with_extra_choices(right_values, value.choices))
        else:
            return [_UNKNOWN]
        return _merge_options(out, evidence)
    if t == "ConditionalExpression":
        marker = id(node)
        consequent = _tag_choice(_eval_expr(node.consequent, collector, evidence, target, const_stack),
                                 marker, 0)
        alternate = _tag_choice(_eval_expr(node.alternate, collector, evidence, target, const_stack),
                                marker, 1)
        return _merge_options([*consequent, *alternate], evidence)
    if t == "CallExpression":
        clamp = _clamp_wrapper(node, collector)
        if clamp is not None:
            kind, bound, inner = clamp
            values = _eval_expr(inner, collector, evidence, target, const_stack)
            out = []
            for value in values:
                if value.kind == "num":
                    out.append(_num(_apply_bounds_value(value.const, [{"kind": kind, "bound": bound}]),
                                    value.neg_sub, value.choices))
                else:
                    out.append(_unk(value.choices))
            return _merge_options(out, evidence)
        value = _rule_call_value(node, collector, evidence)
        if value is not None:
            return [value]
        return [_UNKNOWN]
    if t == "NewExpression":
        return [_UNKNOWN]
    return [_UNKNOWN]


def _finish_evidence(info):
    info.pop("_steps", None)
    info.pop("_const_cache", None)
    if info.pop("_eval_limited", False):
        info["evaluation_limit_exceeded"] = True
    metas = []
    for meta in info.pop("_meta", []):
        if meta not in metas:
            metas.append(meta)
    if len(metas) == 1:
        info.update(metas[0])
    elif len(metas) > 1:
        info["evidence_sources"] = metas
    vias = []
    for via in info.pop("_vias", []):
        if via not in vias:
            vias.append(via)
    if len(vias) == 1:
        info["via"] = vias[0]["via"]
        info["via_line"] = vias[0]["via_line"]
    elif len(vias) > 1:
        info["via_sources"] = vias


def _add_delta_aliases(info):
    """Expose the same candidate increments under common read-only names."""
    if "delta_candidates" in info:
        values = list(info["delta_candidates"])
        info.setdefault("deltas", values)
        info.setdefault("candidate_deltas", values)


def _simple_target_operation(inner, path, collector, info):
    if (getattr(inner, "type", "") == "BinaryExpression"
            and inner.operator in ("+", "-") and member_path(inner.left) == path):
        temp = {}
        right = _eval_expr(inner.right, collector, temp, None)
        if len(right) == 1 and right[0].kind == "num":
            info["operation"] = inner.operator
            info["operand"] = right[0].const


def _candidate_detail(value, info, direct, operator):
    if value.kind == "target":
        return {"kind": "delta", "delta": value.const,
                **({"subtract_negative": True} if value.neg_sub else {})}
    if value.kind == "num":
        if direct:
            result = _apply_bounds_value(value.const, info.get("bounds"))
            detail = {"kind": "assign", "operand": value.const}
            if result is not None:
                detail["result"] = result
            return detail
        delta = value.const if operator == "+" else -value.const
        return {"kind": "delta", "operand": value.const, "delta": delta}
    if value.kind == "null":
        return {"kind": "null"}
    return {"kind": "unknown"}


def inspect_write(node, path, collector):
    op = node.operator
    info = {"operator": op, "column": node.loc.start.column, "operation": "assign",
            "delta": None, "warning": None}
    if path == "this" or path.startswith("this."):
        known = bool(getattr(collector, "this_known", False))
        info["this_scope"] = "class" if known else "function"
        info["this_uncertain"] = not known
    if op in ("++", "--"):
        info.update(operation=op[0], delta=1 if op == "++" else -1)
        return info
    if op == "=":
        rhs = node.right
        inner = rhs
        stripped = []
        while True:
            clamp = _clamp_wrapper(inner, collector)
            if clamp is None:
                break
            kind, bound, inner = clamp
            stripped.append({"kind": kind, "bound": bound})
        if stripped:
            info["bounded"] = True
            info["bounds"] = list(reversed(stripped))
        options = _collapse_values(_eval_expr(inner, collector, info, path))
        kinds = {value.kind for value in options}
        complete = (not info.get("candidate_budget_exceeded")
                    and not info.get("_eval_limited")
                    and "unknown" not in kinds and "null" not in kinds)
        if kinds == {"target"} and complete:
            deltas = sorted({value.const for value in options})
            info["delta_candidates"] = deltas
            if len(deltas) == 1:
                info["delta"] = deltas[0]
            _simple_target_operation(inner, path, collector, info)
            if all(value.neg_sub for value in options):
                info["warning"] = "subtract_negative"
        elif kinds == {"num"} and complete:
            operands = sorted({value.const for value in options})
            results = []
            for value in options:
                result = _apply_bounds_value(value.const, info.get("bounds"))
                if result is not None:
                    results.append(result)
            if len(operands) == 1:
                info["operand"] = operands[0]
            else:
                info["operands"] = operands
                info["operand_candidates"] = operands
            result_values = sorted(set(results))
            if results and len(result_values) == 1:
                info["result"] = result_values[0]
            elif results:
                info["result_candidates"] = result_values
        needs_candidates = len(options) > 1 or bool(info.get("candidate_budget_exceeded"))
        if needs_candidates:
            info["candidates"] = [_candidate_detail(value, info, True, op) for value in options]
            info["candidates_complete"] = complete
        elif not complete:
            info["candidates_complete"] = False
        _add_delta_aliases(info)
        _finish_evidence(info)
        return info
    if op in ("+=", "-="):
        options = _collapse_values(_eval_expr(node.right, collector, info, path))
        kinds = {value.kind for value in options}
        complete = (not info.get("candidate_budget_exceeded")
                    and not info.get("_eval_limited")
                    and kinds == {"num"})
        if complete:
            positive = op == "+="
            deltas = sorted({(value.const if positive else -value.const) for value in options})
            operands = sorted({value.const for value in options})
            info["delta_candidates"] = deltas
            info["operand_candidates"] = operands
            if len(deltas) == 1:
                info["delta"] = deltas[0]
            if len(operands) == 1:
                info["operand"] = operands[0]
            else:
                info["operands"] = operands
            if op == "-=" and all(value.const < 0 for value in options):
                info["warning"] = "subtract_negative"
        else:
            # Still expose known numeric candidates, but never assert a unique
            # direction when a branch is unknown or mixed.
            known = [value for value in options if value.kind == "num"]
            if known:
                positive = op == "+="
                info["operand_candidates"] = sorted({v.const for v in known})
                info["delta_candidates"] = sorted({(v.const if positive else -v.const) for v in known})
        needs_candidates = len(options) > 1 or bool(info.get("candidate_budget_exceeded"))
        if needs_candidates:
            info["candidates"] = [_candidate_detail(value, info, False, op[0]) for value in options]
            info["candidates_complete"] = complete
        elif not complete:
            info["candidates_complete"] = False
        _add_delta_aliases(info)
        _finish_evidence(info)
        info["operation"] = op[0]
        return info
    _finish_evidence(info)
    info["operation"] = op
    return info
