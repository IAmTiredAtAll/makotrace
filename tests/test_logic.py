"""Contract tests for ``makotrace.logic.v1`` (DS-only pure function)."""

import copy
import json
import unittest
from pathlib import Path

from makotrace.logic import FIXED_LIMITATIONS, compact_logic

FIXTURE = Path(__file__).resolve().parents[1] / "docs" / "fixtures" / "only-logic-v1.json"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def node(symbol_id, **overrides):
    file_key, label = symbol_id.split("::", 1)
    base = {
        "id": symbol_id,
        "label": label,
        "kind": "function",
        "file": file_key,
        "lineno": 1,
        "end_lineno": 2,
        "params": [],
        "control": {},
        "doc": None,
        "status": None,
    }
    base.update(overrides)
    return base


def ghost(symbol_id, **overrides):
    base = {"id": symbol_id, "label": symbol_id.split(":", 1)[-1], "kind": "ghost",
            "count": 1, "status": None, "external": False}
    base.update(overrides)
    return base


def edge(edge_id, source, target, **overrides):
    base = {
        "id": edge_id,
        "source": source,
        "target": target,
        "target_raw": target.split("::", 1)[-1],
        "target_kind": "function",
        "lineno": 3,
        "confidence": "resolved",
        "args": [],
        "param_map": None,
        "conditional": False,
        "condition": "",
        "guards": [],
        "external": False,
        "status": None,
        "note": "",
    }
    base.update(overrides)
    return base


def io(returns=None, total=0, truncated=False, receivers=None, ambiguous=False, status=None):
    if returns is None:
        returns = []
    payload = {
        "arguments": [],
        "returns": returns,
        "returns_total": total,
        "returns_truncated": truncated,
        "return_status": status or ("recorded" if returns else "unknown"),
        "receivers": [] if receivers is None else receivers,
        "receiver_ambiguous": ambiguous,
        "basis": "static-expressions",
    }
    return payload


def payload(nodes=None, edges=None, ghosts=None, errors=None):
    return {
        "meta": {"root": "test", "mode": "single"},
        "nodes": nodes or [],
        "ghosts": ghosts or [],
        "edges": edges or [],
        "data_nodes": [],
        "data_edges": [],
        "errors": errors or [],
        "sources": {"new": {}, "old": {}},
    }


def scope(version="new", **overrides):
    base = {
        "snapshot_id": "0" * 64,
        "version": version,
        "confidence": "resolved",
        "operation": "impact",
    }
    base.update(overrides)
    return base


def selection(symbols, edges, truncated=False, limits=None, omitted=None):
    return {
        "symbol_ids": list(symbols),
        "edge_ids": list(edges),
        "truncated": truncated,
        "limits": limits if limits is not None else {"max_nodes": 80, "max_edges": 200, "hops": 1},
        "omitted_counts": omitted if omitted is not None else {"symbols": 0, "calls": 0},
    }


# --------------------------------------------------------------------------- #
# contract fixture
# --------------------------------------------------------------------------- #
class ContractFixtureTest(unittest.TestCase):
    def test_fixture_output_matches_exactly(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        data = fixture["input"]
        result = compact_logic(
            copy.deepcopy(data["payload"]),
            scope=data["scope"],
            selection=data["selection"],
        )
        self.assertEqual(fixture["expected"], result)


class ImmutabilityTest(unittest.TestCase):
    def test_inputs_are_not_modified(self):
        data = payload(
            nodes=[node("a.py::f", params=["x"]), node("a.py::g")],
            edges=[edge("e0", "a.py::g", "a.py::f", args=["x"], io=io(
                returns=[{"expr": "x", "lineno": 2, "confidence": "resolved"}],
                total=1,
                receivers=[{"id": "a.py::g$var:r", "name": "r"}],
            ))],
        )
        sc, sl = scope(), selection(["a.py::g"], ["e0"])
        before = copy.deepcopy((data, sc, sl))

        result = compact_logic(data, scope=sc, selection=sl)
        self.assertEqual(before, (data, sc, sl))

        # mutating the output must not reach the inputs
        result["symbols"]["a.py::f"]["params"].append("hacked")
        result["calls"][0]["args"].append("hacked")
        result["scope"]["version"] = "old"
        self.assertEqual(before, (data, sc, sl))

    def test_scope_and_errors_are_deep_copied(self):
        data = payload(errors=[{"message": "boom"}])
        sc = scope()
        result = compact_logic(data, scope=sc, selection=selection([], []))
        result["errors"][0]["message"] = "changed"
        result["scope"]["snapshot_id"] = "x"
        self.assertEqual([{"message": "boom"}], data["errors"])
        self.assertEqual("0" * 64, sc["snapshot_id"])


# --------------------------------------------------------------------------- #
# deduplication vs every call point
# --------------------------------------------------------------------------- #
class DeduplicationTest(unittest.TestCase):
    def test_symbols_deduped_but_each_call_kept(self):
        data = payload(
            nodes=[node("a.py::f", params=["x"]), node("a.py::g"), node("a.py::h")],
            edges=[
                edge("e0", "a.py::g", "a.py::f", args=["v"], io=io(
                    returns=[{"expr": "x + 1", "lineno": 2, "confidence": "resolved"}], total=1)),
                edge("e1", "a.py::h", "a.py::f", lineno=9, args=["w"], io=io(
                    returns=[{"expr": "x + 1", "lineno": 2, "confidence": "resolved"}], total=1)),
            ],
        )
        result = compact_logic(data, scope=scope(), selection=selection(
            ["a.py::g", "a.py::h"], ["e0", "e1"]))

        self.assertEqual(1, len(result["symbols"]["a.py::f"]["returns"]["candidates"]))
        self.assertEqual(["e0", "e1"], [call["id"] for call in result["calls"]])
        self.assertEqual({"symbols": 3, "calls": 2}, result["selection"]["included"])

    def test_two_calls_on_the_same_line_are_not_merged(self):
        data = payload(
            nodes=[node("a.py::f"), node("a.py::g")],
            edges=[
                edge("e0", "a.py::g", "a.py::f", lineno=7),
                edge("e1", "a.py::g", "a.py::f", lineno=7),
            ],
        )
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0", "e1"]))
        self.assertEqual(2, len(result["calls"]))
        self.assertEqual(["e0", "e1"], [call["id"] for call in result["calls"]])

    def test_call_order_follows_selection(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f", lineno=3),
            edge("e1", "a.py::g", "a.py::f", lineno=5),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e1", "e0"]))
        self.assertEqual(["e1", "e0"], [call["id"] for call in result["calls"]])


# --------------------------------------------------------------------------- #
# arguments, parameter maps, receivers
# --------------------------------------------------------------------------- #
class TransferEvidenceTest(unittest.TestCase):
    def test_dynamic_arguments_keep_their_syntax(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f", args=["*xs", "**values", "0", "...items"])
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        self.assertEqual(["*xs", "**values", "0", "...items"], result["calls"][0]["args"])

    def test_partial_param_map_is_not_invented(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f", args=["a", "b"],
                 param_map=[{"arg": "a", "param": "x"}]),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        call = result["calls"][0]
        self.assertEqual([{"arg": "a", "param": "x"}], call["param_map"])
        self.assertEqual(["a", "b"], call["args"])

    def test_unknown_and_empty_param_map_stay_distinct(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f", param_map=None),
            edge("e1", "a.py::g", "a.py::f", param_map=[]),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0", "e1"]))
        self.assertIsNone(result["calls"][0]["param_map"])
        self.assertEqual([], result["calls"][1]["param_map"])

    def test_receivers_do_not_cross_between_callers(self):
        data = payload(
            nodes=[node("a.py::f"), node("a.py::g"), node("a.py::h")],
            edges=[
                edge("e0", "a.py::g", "a.py::f", io=io(
                    receivers=[{"id": "a.py::g$var:left", "name": "left"}])),
                edge("e1", "a.py::h", "a.py::f", io=io(
                    receivers=[{"id": "a.py::h$var:right", "name": "right"}])),
            ],
        )
        result = compact_logic(data, scope=scope(), selection=selection(
            ["a.py::g", "a.py::h"], ["e0", "e1"]))
        self.assertEqual([{"id": "a.py::g$var:left", "name": "left"}], result["calls"][0]["receivers"])
        self.assertEqual([{"id": "a.py::h$var:right", "name": "right"}], result["calls"][1]["receivers"])

    def test_missing_io_uses_null_and_reports_limitation(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f"),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        call = result["calls"][0]
        self.assertIsNone(call["receivers"])
        self.assertIsNone(call["receiver_ambiguous"])
        self.assertIn("edge_io_unavailable", result["limitations"])

    def test_empty_receivers_stay_empty(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f", io=io(receivers=[])),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        self.assertEqual([], result["calls"][0]["receivers"])


# --------------------------------------------------------------------------- #
# semantic fidelity
# --------------------------------------------------------------------------- #
class FidelityTest(unittest.TestCase):
    def test_condition_guards_status_external_are_preserved(self):
        guards = [{"kind": "if", "expr": "flag", "branch": "then", "lineno": 4, "text": "if flag:"}]
        data = payload(
            nodes=[node("a.py::f"), node("a.py::g", status="modified")],
            edges=[edge(
                "e0", "a.py::g", "a.py::f",
                conditional=True, condition="flag", guards=guards,
                external=True, status="modified", confidence="unresolved",
                note="lambda 延迟执行",
            )],
        )
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        call = result["calls"][0]
        self.assertTrue(call["conditional"])
        self.assertEqual("flag", call["condition"])
        self.assertEqual(guards, call["guards"])
        self.assertTrue(call["external"])
        self.assertEqual("modified", call["status"])
        self.assertEqual("unresolved", call["confidence"])
        self.assertEqual("lambda 延迟执行", call["note"])
        self.assertEqual("modified", result["symbols"]["a.py::g"]["status"])

    def test_unresolved_target_keeps_ghost_and_raw_name(self):
        data = payload(
            nodes=[node("a.py::g")],
            ghosts=[ghost("ghost:plugin.run", external=True)],
            edges=[edge("e0", "a.py::g", "ghost:plugin.run", target_raw="plugin.run",
                        target_kind="ghost", confidence="unresolved", external=True)],
        )
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        entry = result["symbols"]["ghost:plugin.run"]
        self.assertEqual("ghost", entry["kind"])
        self.assertEqual("plugin.run", entry["label"])
        self.assertIsNone(entry["params"])
        self.assertTrue(entry["external"])
        self.assertEqual("plugin.run", result["calls"][0]["target_raw"])

    def test_return_candidates_are_never_collapsed_to_one(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f", io=io(
                returns=[
                    {"expr": "a", "lineno": 2, "confidence": "resolved"},
                    {"expr": "b", "lineno": 3, "confidence": "unresolved",
                     "note": "lambda 内延迟执行"},
                ],
                total=2,
            )),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        returns = result["symbols"]["a.py::f"]["returns"]
        self.assertEqual("recorded", returns["status"])
        self.assertEqual(2, len(returns["candidates"]))
        self.assertEqual("lambda 内延迟执行", returns["candidates"][1]["note"])
        self.assertEqual(2, returns["total"])
        self.assertFalse(returns["truncated"])

    def test_returns_truncation_and_ambiguity_are_kept(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f", io=io(
                returns=[{"expr": "x", "lineno": 2, "confidence": "resolved"}],
                total=12, truncated=True, ambiguous=True)),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        self.assertTrue(result["symbols"]["a.py::f"]["returns"]["truncated"])
        self.assertTrue(result["calls"][0]["receiver_ambiguous"])

    def test_conflicting_return_totals_become_null(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f", io=io(
                returns=[{"expr": "x", "lineno": 2, "confidence": "resolved"}], total=1)),
            edge("e1", "a.py::g", "a.py::f", lineno=8, io=io(
                returns=[{"expr": "y", "lineno": 4, "confidence": "resolved"}], total=2)),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0", "e1"]))
        returns = result["symbols"]["a.py::f"]["returns"]
        self.assertIsNone(returns["total"])
        self.assertTrue(returns["truncated"])
        self.assertIn("return_total_conflicting", result["limitations"])

    def test_symbol_without_calls_has_unknown_returns(self):
        data = payload(nodes=[node("a.py::lonely")])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::lonely"], []))
        self.assertEqual(
            {"status": "unknown", "candidates": [], "total": None, "truncated": False},
            result["symbols"]["a.py::lonely"]["returns"],
        )


# --------------------------------------------------------------------------- #
# scope, selection and incompleteness
# --------------------------------------------------------------------------- #
class SelectionTest(unittest.TestCase):
    def test_empty_selection(self):
        result = compact_logic(payload(), scope=scope(), selection=selection([], []))
        self.assertEqual({}, result["symbols"])
        self.assertEqual([], result["calls"])
        self.assertEqual({"symbols": 0, "calls": 0}, result["selection"]["included"])
        self.assertEqual(list(FIXED_LIMITATIONS), result["limitations"])

    def test_isolated_root_survives(self):
        data = payload(nodes=[node("a.py::root")])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::root"], []))
        self.assertEqual(["a.py::root"], list(result["symbols"]))

    def test_endpoints_are_filled_from_payload(self):
        data = payload(nodes=[node("a.py::f"), node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::f"),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        self.assertEqual(["a.py::f", "a.py::g"], list(result["symbols"]))
        self.assertEqual({"symbols": 2, "calls": 1}, result["selection"]["included"])

    def test_missing_endpoint_definition_creates_unknown_stub(self):
        data = payload(nodes=[node("a.py::g")], edges=[
            edge("e0", "a.py::g", "b.py::vanished", target_raw="vanished"),
        ])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        stub = result["symbols"]["b.py::vanished"]
        self.assertEqual("unknown", stub["kind"])
        self.assertIsNone(stub["params"])
        self.assertEqual("vanished", stub["label"])
        self.assertIn("missing_symbol_definition", result["limitations"])

    def test_truncation_and_omitted_counts(self):
        data = payload(nodes=[node("a.py::g")])
        sel = selection(["a.py::g"], [], truncated=True,
                        omitted={"symbols": None, "calls": 7})
        result = compact_logic(data, scope=scope(), selection=sel)
        self.assertTrue(result["selection"]["truncated"])
        self.assertEqual({"symbols": None, "calls": 7}, result["selection"]["omitted_counts"])

    def test_limits_are_preserved(self):
        data = payload(nodes=[node("a.py::g")])
        sel = selection(["a.py::g"], [], limits={"hops": 2, "max_nodes": 5, "max_edges": 9})
        result = compact_logic(data, scope=scope(), selection=sel)
        self.assertEqual({"hops": 2, "max_nodes": 5, "max_edges": 9}, result["selection"]["limits"])

    def test_symbols_are_sorted_by_id(self):
        data = payload(nodes=[node("z.py::b"), node("a.py::a"), node("m.py::m")])
        result = compact_logic(data, scope=scope(), selection=selection(
            ["z.py::b", "m.py::m", "a.py::a"], []))
        self.assertEqual(["a.py::a", "m.py::m", "z.py::b"], list(result["symbols"]))

    def test_scope_is_copied_verbatim(self):
        sc = scope(operation="impact", root="a.py::f", hops=2, confidence="all")
        result = compact_logic(payload(), scope=sc, selection=selection([], []))
        self.assertEqual(sc, result["scope"])


# --------------------------------------------------------------------------- #
# version handling
# --------------------------------------------------------------------------- #
class VersionTest(unittest.TestCase):
    def test_old_version_null_signature_is_reported(self):
        data = payload(nodes=[node("a.py::f", params=None, lineno=None, end_lineno=None)])
        result = compact_logic(data, scope=scope("old"), selection=selection(["a.py::f"], []))
        self.assertIsNone(result["symbols"]["a.py::f"]["params"])
        self.assertIn("old_signature_unavailable", result["limitations"])
        self.assertIn("old_coordinates_unavailable", result["limitations"])

    def test_new_version_unknown_signature_is_reported(self):
        data = payload(nodes=[node("a.py::f", params=None)])
        result = compact_logic(data, scope=scope(), selection=selection(["a.py::f"], []))
        self.assertIsNone(result["symbols"]["a.py::f"]["params"])
        self.assertIn("signature_unavailable", result["limitations"])

    def test_removed_record_in_new_scope_is_rejected(self):
        data = payload(nodes=[node("a.py::f", status="removed")])
        with self.assertRaises(ValueError):
            compact_logic(data, scope=scope(), selection=selection(["a.py::f"], []))

    def test_added_edge_in_old_scope_is_rejected(self):
        data = payload(
            nodes=[node("a.py::g"), node("a.py::f")],
            edges=[edge("e0", "a.py::g", "a.py::f", status="added")],
        )
        with self.assertRaises(ValueError):
            compact_logic(data, scope=scope("old"), selection=selection(["a.py::g"], ["e0"]))

    def test_removed_definitions_survive_in_old_scope(self):
        data = payload(
            nodes=[
                node("a.py::gone", status="removed", lineno=3, end_lineno=4),
                node("a.py::f"),
            ],
            edges=[edge("e0", "a.py::gone", "a.py::f", status="removed")],
        )
        result = compact_logic(data, scope=scope("old"), selection=selection(["a.py::gone"], ["e0"]))
        self.assertEqual("removed", result["symbols"]["a.py::gone"]["status"])
        self.assertEqual(3, result["symbols"]["a.py::gone"]["lineno"])


# --------------------------------------------------------------------------- #
# validation errors
# --------------------------------------------------------------------------- #
class ValidationTest(unittest.TestCase):
    def test_unknown_edge_id(self):
        data = payload(nodes=[node("a.py::g")])
        with self.assertRaises(ValueError):
            compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["nope"]))

    def test_unknown_symbol_id(self):
        with self.assertRaises(ValueError):
            compact_logic(payload(), scope=scope(), selection=selection(["a.py::missing"], []))

    def test_duplicate_edge_ids_in_payload(self):
        data = payload(nodes=[node("a.py::g"), node("a.py::f")], edges=[
            edge("e0", "a.py::g", "a.py::f"),
            edge("e0", "a.py::g", "a.py::f"),
        ])
        with self.assertRaises(ValueError):
            compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))

    def test_duplicate_symbol_ids_in_payload(self):
        data = payload(nodes=[node("a.py::g"), node("a.py::g")])
        with self.assertRaises(ValueError):
            compact_logic(data, scope=scope(), selection=selection(["a.py::g"], []))

    def test_duplicate_ids_in_selection(self):
        data = payload(nodes=[node("a.py::g")])
        with self.assertRaises(ValueError):
            compact_logic(data, scope=scope(), selection=selection(["a.py::g", "a.py::g"], []))

    def test_bad_version(self):
        with self.assertRaises(ValueError):
            compact_logic(payload(), scope={"snapshot_id": "x", "version": "latest"},
                          selection=selection([], []))

    def test_non_bool_truncated(self):
        data = payload()
        sel = selection([], [])
        sel["truncated"] = "no"
        with self.assertRaises(ValueError):
            compact_logic(data, scope=scope(), selection=sel)

    def test_unknown_omitted_count_key(self):
        data = payload()
        sel = selection([], [], omitted={"symbols": 0, "calls": 0, "edges": 1})
        with self.assertRaises(ValueError):
            compact_logic(data, scope=scope(), selection=sel)

    def test_edges_without_ids_point_at_adapter_gap(self):
        data = payload(nodes=[node("a.py::g")], edges=[
            edge("e0", "a.py::g", "a.py::g"),
        ])
        del data["edges"][0]["id"]
        with self.assertRaises(ValueError) as ctx:
            compact_logic(data, scope=scope(), selection=selection(["a.py::g"], ["e0"]))
        self.assertIn("adapter", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
