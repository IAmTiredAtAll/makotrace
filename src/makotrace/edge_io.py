"""Call-edge summaries derived from existing graph evidence, never source evaluation."""

from collections import Counter, defaultdict
from typing import Any, Dict


def attach_edge_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Add static input/return/receiver summaries to the shared payload in place.

    Return expressions are candidates from a function body, not a prediction of
    which branch runs. Missing evidence remains unknown. Also works on old saved
    payloads, without reading source or assuming data-flow support by language.
    """
    edges = payload.get("edges", [])
    data_nodes = {n["id"]: n for n in payload.get("data_nodes", [])}
    scopes = {}
    for version, excluded in (("new", "removed"), ("old", "added")):
        returns, receivers = defaultdict(list), defaultdict(list)
        calls = Counter((e["source"], e["target"], e.get("lineno")) for e in edges if e.get("status") != excluded)
        for de in payload.get("data_edges", []):
            if de.get("status") == excluded:
                continue
            if de.get("dkind") == "return":
                expr = de.get("expr", "")
                if expr.startswith("return "):
                    expr = expr[7:]
                item = {"expr": expr, "lineno": de.get("lineno", 0), "confidence": de.get("confidence", "unresolved")}
                if de.get("note"):
                    item["note"] = de["note"]
                if item not in returns[de["source"]]:
                    returns[de["source"]].append(item)
            elif de.get("dkind") == "recv" and de.get("target") in data_nodes:
                receivers[(de["source"], de.get("lineno"))].append(data_nodes[de["target"]])
        scopes[version] = returns, receivers, calls
    for edge in edges:
        returns, receivers, calls = scopes["old" if edge.get("status") == "removed" else "new"]
        candidates = returns.get(edge["target"], [])
        ambiguous = calls[(edge["source"], edge["target"], edge.get("lineno"))] > 1
        received = []
        if not ambiguous:
            keys = [(edge["target"], edge.get("lineno")),
                    (edge["source"] + "$call:" + edge.get("target_raw", ""), edge.get("lineno"))]
            for key in keys:
                for node in receivers.get(key, []):
                    if node.get("owner") == edge["source"] and node["id"] not in {n["id"] for n in received}:
                        received.append({"id": node["id"], "name": node.get("label", node["id"])})
        edge["io"] = {"arguments": list(edge.get("args", [])),
                      "returns": candidates[:8], "returns_total": len(candidates),
                      "returns_truncated": len(candidates) > 8,
                      "return_status": "recorded" if candidates else "unknown",
                      "receivers": received, "receiver_ambiguous": ambiguous,
                      "basis": "static-expressions"}
    return payload
