"""Compact logic summary for call-graph payloads (``makotrace.logic.v1``).

Pure and read-only: no file, network or subprocess access, no source parsing and
no evaluation of ``sources``.  The function formats evidence that is already in
the payload; it never re-infers call targets, re-filters scope, re-runs BFS or
re-derives parameter maps.

The adapter is responsible for:

* deciding the snapshot (``scope``) and the version filter (``new``/``old``),
* picking the symbol and *original call-edge* ids (``selection``),
* keeping the payload untouched and complete for the selected records.

See ``docs/ONLY_LOGIC_V1.md`` for the contract and
``docs/fixtures/only-logic-v1.json`` for the fixed sample.
"""

from copy import deepcopy
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

SCHEMA_VERSION = "makotrace.logic.v1"

FIXED_LIMITATIONS = (
    "static_evidence_not_runtime_execution",
    "return_expressions_are_candidates",
    "parameter_maps_may_be_partial",
    "empty_receivers_do_not_prove_unused_return",
    "source_and_comments_omitted",
    "intra_function_dataflow_omitted",
)

#: node kinds whose ``params`` is a real signature rather than "not applicable"
_SIGNATURE_KINDS = frozenset(("function", "method", "async", "class"))
_VERSIONS = frozenset(("new", "old"))
_RETURN_FIELDS = ("expr", "lineno", "confidence")


# --------------------------------------------------------------------------- #
# validation helpers
# --------------------------------------------------------------------------- #
def _require_mapping(value: Any, name: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("%s must be a dict, got %s" % (name, type(value).__name__))
    return value


def _require_string_list(value: Any, name: str) -> List[str]:
    if not isinstance(value, list):
        raise ValueError("%s must be a list" % name)
    for item in value:
        if not isinstance(item, str):
            raise ValueError("%s must contain only strings" % name)
    return list(value)


def _reject_duplicates(values: Sequence[str], name: str) -> None:
    seen: Set[str] = set()
    for value in values:
        if value in seen:
            raise ValueError("%s contains a duplicate id: %s" % (name, value))
        seen.add(value)


def _version_of(scope: Dict[str, Any]) -> str:
    version = scope.get("version")
    if version not in _VERSIONS:
        raise ValueError("scope.version must be 'new' or 'old', got %r" % (version,))
    return version


def _check_record_version(status: Any, version: str, what: str, ident: str) -> None:
    """Reject records the adapter should already have filtered out."""
    if version == "new" and status == "removed":
        raise ValueError(
            "%s %s belongs to the removed (old) version; filter it before "
            "calling compact_logic" % (what, ident)
        )
    if version == "old" and status == "added":
        raise ValueError(
            "%s %s was added in the new version; filter it before calling "
            "compact_logic" % (what, ident)
        )


def _index_symbols(payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    index: Dict[str, Dict[str, Any]] = {}
    for key in ("nodes", "ghosts"):
        items = payload.get(key)
        if items is None:
            continue
        if not isinstance(items, list):
            raise ValueError("payload.%s must be a list" % key)
        for node in items:
            if not isinstance(node, dict):
                raise ValueError("payload.%s entries must be dicts" % key)
            symbol_id = node.get("id")
            if not isinstance(symbol_id, str) or not symbol_id:
                raise ValueError("payload.%s entry without a string id" % key)
            if symbol_id in index:
                raise ValueError("duplicate symbol id in payload: %s" % symbol_id)
            index[symbol_id] = node
    return index


def _index_edges(payload: Dict[str, Any]):
    """Index payload edges by their original id.

    ``build_payload`` currently emits edges without ids; the adapter is expected
    to add the original edge id.  Edges without an id are counted so the error
    for a missing selection id can point at that interface gap instead of
    pretending the edge does not exist.
    """
    items = payload.get("edges")
    if items is None:
        return {}, 0
    if not isinstance(items, list):
        raise ValueError("payload.edges must be a list")
    index: Dict[str, Dict[str, Any]] = {}
    without_id = 0
    for edge in items:
        if not isinstance(edge, dict):
            raise ValueError("payload.edges entries must be dicts")
        edge_id = edge.get("id")
        if not isinstance(edge_id, str) or not edge_id:
            without_id += 1
            continue
        if edge_id in index:
            raise ValueError("duplicate edge id in payload: %s" % edge_id)
        index[edge_id] = edge
    return index, without_id


# --------------------------------------------------------------------------- #
# per-record projections
# --------------------------------------------------------------------------- #
def _receivers_of(io: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    if "receivers" not in io:
        return None
    raw = io.get("receivers")
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValueError("io.receivers must be a list")
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("io.receivers entries must be dicts")
        out.append({"id": item.get("id"), "name": item.get("name")})
    return out


def _call_entry(edge: Dict[str, Any]) -> Dict[str, Any]:
    io = edge.get("io")
    has_io = isinstance(io, dict)
    io = io if has_io else {}

    args = edge.get("args")
    entry: Dict[str, Any] = {
        "id": edge["id"],
        "source": edge.get("source"),
        "target": edge.get("target"),
        "lineno": edge.get("lineno"),
        "confidence": edge.get("confidence"),
        "args": deepcopy(args) if isinstance(args, list) else None,
        "param_map": deepcopy(edge.get("param_map")) if "param_map" in edge else None,
        "receivers": _receivers_of(io),
        "receiver_ambiguous": io.get("receiver_ambiguous") if "receiver_ambiguous" in io else None,
        "conditional": edge.get("conditional") if edge.get("conditional") is not None else None,
    }

    target_raw = edge.get("target_raw")
    if isinstance(target_raw, str) and target_raw:
        entry["target_raw"] = target_raw
    if "external" in edge and edge.get("external") is not None:
        entry["external"] = bool(edge["external"])
    condition = edge.get("condition")
    if isinstance(condition, str) and condition.strip():
        entry["condition"] = condition
    guards = edge.get("guards")
    if isinstance(guards, list) and guards:
        entry["guards"] = deepcopy(guards)
    if edge.get("status") is not None:
        entry["status"] = edge["status"]
    note = edge.get("note")
    if isinstance(note, str) and note.strip():
        entry["note"] = note
    warnings = edge.get("warnings")
    if isinstance(warnings, list) and warnings:
        entry["warnings"] = deepcopy(warnings)
    argument_check = edge.get("argument_check")
    if argument_check:
        entry["argument_check"] = deepcopy(argument_check)
    return entry


def _merge_returns(
    incoming: Sequence[Dict[str, Any]],
    add_limitation: Callable[[str], None],
) -> Dict[str, Any]:
    """Merge ``io.returns`` of the selected edges that target this symbol."""
    candidates: List[Dict[str, Any]] = []
    totals: Set[int] = set()
    truncated_any = False

    for edge in incoming:
        io = edge.get("io")
        if not isinstance(io, dict):
            continue
        raw_candidates = io.get("returns")
        if isinstance(raw_candidates, list):
            for candidate in raw_candidates:
                if not isinstance(candidate, dict):
                    continue
                item = {field: candidate[field] for field in _RETURN_FIELDS if field in candidate}
                note = candidate.get("note")
                if isinstance(note, str) and note.strip():
                    item["note"] = note
                if item not in candidates:
                    candidates.append(item)
        total = io.get("returns_total")
        if isinstance(total, int) and not isinstance(total, bool):
            totals.add(total)
        if io.get("returns_truncated") is True:
            truncated_any = True

    total_value: Optional[int] = None
    conflicting = False
    if len(totals) == 1:
        total_value = next(iter(totals))
    elif len(totals) > 1:
        conflicting = True
        add_limitation("return_total_conflicting")

    # A known total that exceeds what we keep, an upstream truncation flag, a
    # conflicting total or a missing total all mean "do not claim complete".
    truncated = bool(truncated_any or conflicting)
    if total_value is not None and total_value > len(candidates):
        truncated = True
    elif total_value is None and candidates:
        truncated = True

    return {
        "status": "recorded" if candidates else "unknown",
        "candidates": candidates,
        "total": total_value,
        "truncated": truncated,
    }


def _unknown_symbol(symbol_id: str, label: Optional[str], add_limitation: Callable[[str], None]) -> Dict[str, Any]:
    add_limitation("missing_symbol_definition")
    entry: Dict[str, Any] = {"kind": "unknown", "params": None}
    if label:
        entry["label"] = label
    entry["returns"] = {
        "status": "unknown",
        "candidates": [],
        "total": None,
        "truncated": False,
    }
    return entry


def _symbol_entry(
    node: Dict[str, Any],
    incoming: Sequence[Dict[str, Any]],
    version: str,
    add_limitation: Callable[[str], None],
) -> Dict[str, Any]:
    kind = node.get("kind")
    entry: Dict[str, Any] = {}
    if kind is not None:
        entry["kind"] = kind

    # a named function/method repeats its own id in label; only unresolvable
    # targets need the readable name, because their id is synthetic
    if kind in ("ghost", "unknown"):
        label = node.get("label")
        if isinstance(label, str) and label:
            entry["label"] = label

    for field in ("file", "lineno", "end_lineno"):
        if node.get(field) is not None:
            entry[field] = node[field]

    if node.get("status") is not None:
        entry["status"] = node["status"]

    params = node.get("params")
    if kind in _SIGNATURE_KINDS:
        if isinstance(params, list):
            entry["params"] = list(params)
        else:
            entry["params"] = None
            if version == "old":
                add_limitation("old_signature_unavailable")
            else:
                add_limitation("signature_unavailable")
    else:
        # ghost / unknown definitions have no signature; null is not "no params"
        entry["params"] = None

    if kind == "ghost" and node.get("external") is not None:
        entry["external"] = bool(node["external"])

    note = node.get("note")
    if isinstance(note, str) and note.strip():
        entry["note"] = note

    if version == "old" and (node.get("lineno") is None or node.get("end_lineno") is None):
        add_limitation("old_coordinates_unavailable")

    entry["returns"] = _merge_returns(incoming, add_limitation)
    return entry


# --------------------------------------------------------------------------- #
# public entry point
# --------------------------------------------------------------------------- #
def compact_logic(payload: Dict[str, Any], *, scope: Dict[str, Any], selection: Dict[str, Any]) -> Dict[str, Any]:
    """Return a ``makotrace.logic.v1`` document for the caller's selection.

    Raises ``ValueError`` for unknown/duplicate ids, an invalid version and
    records from the other version that were not filtered beforehand.  Inputs
    are never modified.
    """
    payload = _require_mapping(payload, "payload")
    scope = _require_mapping(scope, "scope")
    selection = _require_mapping(selection, "selection")

    version = _version_of(scope)
    if not isinstance(scope.get("snapshot_id"), str):
        raise ValueError("scope.snapshot_id must be a string")

    symbol_ids = _require_string_list(selection.get("symbol_ids"), "selection.symbol_ids")
    edge_ids = _require_string_list(selection.get("edge_ids"), "selection.edge_ids")
    _reject_duplicates(symbol_ids, "selection.symbol_ids")
    _reject_duplicates(edge_ids, "selection.edge_ids")

    truncated = selection.get("truncated")
    if not isinstance(truncated, bool):
        raise ValueError("selection.truncated must be a bool")

    limits = selection.get("limits")
    if not isinstance(limits, dict):
        raise ValueError("selection.limits must be a dict")

    omitted_raw = selection.get("omitted_counts")
    omitted: Dict[str, Optional[int]]
    if omitted_raw is None:
        omitted = {"symbols": None, "calls": None}
    else:
        if not isinstance(omitted_raw, dict):
            raise ValueError("selection.omitted_counts must be a dict or null")
        extra = set(omitted_raw) - {"symbols", "calls"}
        if extra:
            raise ValueError("selection.omitted_counts has unknown keys: %s" % ", ".join(sorted(extra)))
        omitted = {}
        for key in ("symbols", "calls"):
            value = omitted_raw.get(key)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
                raise ValueError("selection.omitted_counts.%s must be an int or null" % key)
            omitted[key] = value

    errors = payload.get("errors", [])
    if not isinstance(errors, list):
        raise ValueError("payload.errors must be a list")

    symbols_index = _index_symbols(payload)
    edges_index, edges_without_id = _index_edges(payload)

    for symbol_id in symbol_ids:
        if symbol_id not in symbols_index:
            raise ValueError("unknown symbol id in payload: %s" % symbol_id)
        _check_record_version(symbols_index[symbol_id].get("status"), version, "symbol", symbol_id)

    selected_edges: List[Dict[str, Any]] = []
    for edge_id in edge_ids:
        edge = edges_index.get(edge_id)
        if edge is None:
            hint = ""
            if edges_without_id:
                hint = (
                    " (%d payload edge(s) carry no id; the adapter must add the "
                    "original edge id)" % edges_without_id
                )
            raise ValueError("unknown edge id in payload: %s%s" % (edge_id, hint))
        _check_record_version(edge.get("status"), version, "call edge", edge_id)
        selected_edges.append(edge)

    limitations: List[str] = []
    limitation_set: Set[str] = set()

    def add_limitation(name: str) -> None:
        if name not in limitation_set:
            limitation_set.add(name)
            limitations.append(name)

    for name in FIXED_LIMITATIONS:
        add_limitation(name)

    calls: List[Dict[str, Any]] = []
    incoming: Dict[str, List[Dict[str, Any]]] = {}
    io_missing = False
    for edge in selected_edges:
        calls.append(_call_entry(edge))
        if not isinstance(edge.get("io"), dict):
            io_missing = True
        target = edge.get("target")
        if isinstance(target, str) and target:
            incoming.setdefault(target, []).append(edge)
    if io_missing:
        add_limitation("edge_io_unavailable")

    included: Set[str] = set(symbol_ids)
    for edge in selected_edges:
        for endpoint in ("source", "target"):
            value = edge.get(endpoint)
            if isinstance(value, str) and value:
                included.add(value)
            elif value is not None:
                raise ValueError("call edge %s has a non-string %s" % (edge["id"], endpoint))

    symbols: Dict[str, Dict[str, Any]] = {}
    label_hints: Dict[str, str] = {}
    for edge in selected_edges:
        target = edge.get("target")
        raw = edge.get("target_raw")
        if isinstance(target, str) and isinstance(raw, str) and raw and target not in label_hints:
            label_hints[target] = raw

    for symbol_id in sorted(included):
        node = symbols_index.get(symbol_id)
        if node is None:
            symbols[symbol_id] = _unknown_symbol(symbol_id, label_hints.get(symbol_id), add_limitation)
        else:
            symbols[symbol_id] = _symbol_entry(node, incoming.get(symbol_id, []), version, add_limitation)

    return {
        "schema_version": SCHEMA_VERSION,
        "scope": deepcopy(scope),
        "symbols": symbols,
        "calls": calls,
        "selection": {
            "truncated": truncated,
            "limits": deepcopy(limits),
            "omitted_counts": omitted,
            "included": {"symbols": len(symbols), "calls": len(calls)},
        },
        "errors": deepcopy(errors),
        "limitations": limitations,
    }
