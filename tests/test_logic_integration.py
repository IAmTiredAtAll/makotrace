"""Independent CLI and scope/evidence checks for DS's compact formatter."""
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from makotrace.cli import main
from makotrace.graph import focus_payload
from makotrace.query import GraphQuery, QueryError


REPO = Path(__file__).resolve().parents[1]


def fixture():
    return json.loads((REPO / "docs/fixtures/only-logic-v1.json").read_text(encoding="utf-8"))["input"]["payload"]


class TestLogicScopeAndEvidence(unittest.TestCase):
    def test_impact_keeps_exact_edge_ids_mapping_receivers_and_original_digest(self):
        payload = fixture()
        before = copy.deepcopy(payload)
        query = GraphQuery(payload)
        impact = query.impact("app.py::double")
        self.assertEqual(impact["call_sites"][0]["id"], "e0")
        self.assertEqual(impact["call_sites"][0]["callee"], "app.py::double")
        result = query.run_logic_impact({"symbol": "app.py::double"})
        self.assertEqual(result["schema_version"], "makotrace.logic.v1")
        self.assertEqual(result["scope"]["snapshot_id"], query.project["snapshot_id"])
        call = result["calls"][0]
        self.assertEqual(call["args"], ["value"])
        self.assertEqual(call["param_map"], [{"arg": "value", "param": "n"}])
        self.assertEqual(call["receivers"][0]["name"], "answer")
        self.assertEqual(result["symbols"]["app.py::double"]["returns"]["candidates"][0]["expr"], "n * 2")
        self.assertNotIn("sources", result)
        self.assertEqual(payload, before)

    def test_same_line_calls_keep_identity_ambiguity_and_distinct_args(self):
        payload = fixture()
        first = payload["edges"][0]
        first["io"]["receiver_ambiguous"] = True
        first["io"]["receivers"] = []
        second = copy.deepcopy(first)
        second.update(id="e1", args=["other"], param_map=[{"arg": "other", "param": "n"}])
        payload["edges"].append(second)
        result = GraphQuery(payload).run_logic_impact({"symbol": "app.py::double"})
        self.assertEqual([c["id"] for c in result["calls"]], ["e0", "e1"])
        self.assertEqual([c["args"] for c in result["calls"]], [["value"], ["other"]])
        self.assertTrue(all(c["receiver_ambiguous"] for c in result["calls"]))
        self.assertEqual(len(result["symbols"]["app.py::double"]["returns"]["candidates"]), 1)

    def test_call_limit_is_exact_and_node_limit_has_unknown_omission_counts(self):
        payload = fixture()
        second = copy.deepcopy(payload["edges"][0])
        second["id"] = "e1"
        payload["edges"].append(second)
        query = GraphQuery(payload)
        limited = query.run_logic_impact({"symbol": "app.py::double", "max_edges": 1})
        self.assertEqual(limited["selection"]["included"]["calls"], 1)
        self.assertEqual(limited["selection"]["omitted_counts"], {"symbols": 0, "calls": 1})
        self.assertTrue(limited["selection"]["truncated"])
        no_room = query.run_logic_impact({"symbol": "app.py::double", "max_nodes": 1})
        self.assertEqual(set(no_room["symbols"]), {"app.py::double"})
        self.assertEqual(no_room["calls"], [])
        self.assertTrue(no_room["selection"]["truncated"])
        self.assertEqual(no_room["selection"]["omitted_counts"], {"symbols": None, "calls": None})

    def test_graph_all_confidences_and_ghost_remain_visible(self):
        payload = fixture()
        payload["ghosts"] = [{"id": "ghost:unknown", "label": "unknown", "kind": "ghost", "external": False}]
        payload["edges"].append({
            "id": "e1", "source": "app.py::main", "target": "ghost:unknown", "target_raw": "unknown",
            "args": ["value"], "confidence": "unresolved", "lineno": 6, "external": False,
        })
        query = GraphQuery(payload)
        graph = query.run_logic_graph()
        self.assertEqual(graph["scope"]["confidence"], "all")
        self.assertEqual([call["id"] for call in graph["calls"]], ["e0", "e1"])
        self.assertEqual(graph["symbols"]["ghost:unknown"]["label"], "unknown")
        self.assertIsNone(graph["calls"][1]["receivers"])
        self.assertEqual(len(query.run_logic_impact({"symbol": "app.py::double"})["calls"]), 1)
        unresolved = query.run_logic_impact({"symbol": "ghost:unknown", "confidence": "all"})
        self.assertEqual(unresolved["calls"][0]["target_raw"], "unknown")

    def test_graph_focus_uses_original_snapshot_identity(self):
        payload = fixture()
        payload["nodes"].append({"id": "unused.py::unused", "kind": "function", "file": "unused.py", "params": []})
        query = GraphQuery(payload)
        focused = focus_payload(payload, "app.py::double", hops=1)
        result = query.run_logic_graph(focused)
        self.assertNotIn("unused.py::unused", result["symbols"])
        self.assertEqual(result["scope"]["snapshot_id"], query.project["snapshot_id"])
        self.assertNotEqual(result["scope"]["snapshot_id"], GraphQuery(focused).project["snapshot_id"])
        self.assertEqual(result["scope"]["hops"], 1)

    def test_conditions_deferred_notes_and_analysis_errors_are_kept(self):
        payload = fixture()
        edge = payload["edges"][0]
        guards = [{"kind": "if", "expr": "ready", "branch": "positive", "lineno": 5, "text": "ready"}]
        edge.update(conditional=True, condition="ready", guards=guards, note="lambda deferred execution")
        payload["errors"] = ["broken.py: syntax error"]
        result = GraphQuery(payload).run_logic_impact({"symbol": "app.py::double"})
        call = result["calls"][0]
        self.assertEqual(call["guards"], guards)
        self.assertEqual(call["condition"], "ready")
        self.assertEqual(call["note"], edge["note"])
        self.assertEqual(result["errors"], payload["errors"])

    def test_old_diff_does_not_present_new_signature_or_call_evidence_as_old(self):
        payload = fixture()
        payload["meta"]["mode"] = "diff"
        for node in payload["nodes"]:
            node["status"] = "modified"
        payload["edges"][0]["status"] = "unchanged"
        before = copy.deepcopy(payload)
        query = GraphQuery(payload)
        result = query.run_logic_impact({"symbol": "app.py::double", "version": "old"})
        self.assertIsNone(result["symbols"]["app.py::double"]["params"])
        self.assertIsNone(result["symbols"]["app.py::double"].get("lineno"))
        call = result["calls"][0]
        self.assertIsNone(call["args"])
        self.assertIsNone(call["param_map"])
        self.assertIsNone(call["receivers"])
        self.assertNotIn("argument_check", call)
        self.assertIn("old_call_evidence_unavailable", result["limitations"])
        self.assertEqual(payload, before)

    def test_old_removed_calls_keep_real_old_evidence_without_added_calls(self):
        payload = fixture()
        payload["meta"]["mode"] = "diff"
        for node in payload["nodes"]:
            node["status"] = "removed"
        payload["edges"][0]["status"] = "removed"
        result = GraphQuery(payload).run_logic_impact({"symbol": "app.py::double", "version": "old"})
        self.assertEqual(result["symbols"]["app.py::double"]["params"], ["n"])
        self.assertEqual(result["calls"][0]["args"], ["value"])
        self.assertEqual(result["calls"][0]["status"], "removed")
        self.assertNotIn("old_call_evidence_unavailable", result["limitations"])
        with self.assertRaises(QueryError):
            GraphQuery(payload).prepare_logic_impact({"symbol": "app.py::double", "version": "new"})

    def test_invalid_query_arguments_still_use_existing_bounds(self):
        query = GraphQuery(fixture())
        for args in ({"symbol": "app.py::double", "hops": 0}, {"symbol": "app.py::double", "max_edges": 501}):
            with self.subTest(args=args), self.assertRaises(QueryError):
                query.prepare_logic_impact(args)

    def test_new_and_old_select_exact_original_edges_without_mixing_versions(self):
        payload = fixture()
        payload["meta"]["mode"] = "diff"
        for node in payload["nodes"]:
            node["status"] = "modified"
        added = payload["edges"][0]
        added["status"] = "added"
        removed = copy.deepcopy(added)
        removed.update(id="e-old", status="removed", args=["old_value"])
        payload["edges"].append(removed)
        query = GraphQuery(payload)
        new = query.run_logic_impact({"symbol": "app.py::double", "version": "new"})
        old = query.run_logic_impact({"symbol": "app.py::double", "version": "old"})
        self.assertEqual([call["id"] for call in new["calls"]], ["e0"])
        self.assertEqual([call["id"] for call in old["calls"]], ["e-old"])
        self.assertEqual(old["calls"][0]["args"], ["old_value"])
        self.assertIsNone(old["symbols"]["app.py::double"]["params"])

    def test_logic_query_still_limits_total_response_size(self):
        with patch("makotrace.query._compact_logic", return_value={"text": "x" * 250001}):
            with self.assertRaisesRegex(QueryError, "250000"):
                GraphQuery(fixture()).run_logic_impact({"symbol": "app.py::double"})


class TestLogicCLI(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.snap = self.root / "snap.json"
        self.snap.write_text(json.dumps(fixture()), encoding="utf-8")

    def cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_real_query_formatter_and_complete_default_output_coexist(self):
        base = ["query", str(self.snap), "--snapshot", "--action", "impact", "--symbol", "app.py::double"]
        code, text, err = self.cli(base + ["--only-logic", "--only-json", "--limit", "10"])
        self.assertEqual(code, 0, err + text)
        result = json.loads(text)
        self.assertEqual(result["schema_version"], "makotrace.logic.v1")
        self.assertNotIn("\n ", text)
        self.assertEqual(result["selection"]["limits"]["max_edges"], 10)
        code, text, err = self.cli(base)
        self.assertEqual(code, 0, err + text)
        self.assertEqual(json.loads(text)["schema_version"], "makotrace.query.v1")

    def test_query_flag_conflicts_and_unsupported_actions_fail_before_loading(self):
        for flags in (["--no-json"], ["--no-json", "--only-json"]):
            code, text, _err = self.cli(["query", "missing-snapshot", "--action", "impact", "--only-logic"] + flags)
            self.assertEqual(code, 2)
            self.assertIn("--no-json", json.loads(text)["error"]["message"])
        code, text, _err = self.cli(["query", "missing-snapshot", "--only-logic"])
        self.assertEqual(code, 2)
        self.assertIn("impact only", json.loads(text)["error"]["message"])

    def test_missing_formatter_returns_actionable_json_error(self):
        with patch.dict(sys.modules, {"makotrace.logic": None}):
            code, text, _err = self.cli(["query", str(self.snap), "--snapshot", "--action", "impact",
                                       "--symbol", "app.py::double", "--only-logic"])
        self.assertEqual(code, 2)
        self.assertIn("DS formatter", json.loads(text)["error"]["message"])

    def test_real_graph_and_focused_graph_delegate_to_formatter_without_html(self):
        source = self.root / "app.py"
        source.write_text(fixture()["sources"]["new"]["app.py"], encoding="utf-8")
        for json_flag in ("--json", "--only-json"):
            code, text, err = self.cli(["graph", str(source), json_flag, "--only-logic"])
            self.assertEqual(code, 0, err + text)
            self.assertEqual(json.loads(text)["schema_version"], "makotrace.logic.v1")
            self.assertNotIn("双击", text)
        code, text, err = self.cli(["graph", str(source), "--only-json", "--only-logic",
                                   "--impact", "app.py::double", "--hops", "1"])
        self.assertEqual(code, 0, err + text)
        self.assertEqual(json.loads(text)["scope"]["root"], "app.py::double")
        self.assertFalse((self.root / "makotrace-graph.html").exists())

    def test_graph_invalid_combinations_do_not_scan_or_silently_drop_versions(self):
        with patch("makotrace.cli.build_call_graph") as scan:
            code, text, err = self.cli(["graph", "missing-project", "--only-logic"])
            self.assertEqual(code, 2)
            self.assertIn("--json", err)
            for diff_flag in ("--diff", "--diff-git"):
                code, text, err = self.cli(["graph", "missing-project", "--only-json", "--only-logic", diff_flag, "HEAD"])
                self.assertEqual(code, 2)
                self.assertIn("--diff", json.loads(text)["error"]["message"])
            scan.assert_not_called()

    def test_graph_missing_root_is_json_error_for_logic_mode(self):
        source = self.root / "app.py"
        source.write_text("def main():\n    pass\n", encoding="utf-8")
        code, text, err = self.cli(["graph", str(source), "--only-json", "--only-logic", "--impact", "app.py::nope"])
        self.assertEqual(code, 2)
        self.assertIn("没有符号", json.loads(text)["error"]["message"])

    def test_real_subprocess_json_remains_utf8_under_gbk_environment(self):
        source = self.root / "app.py"
        source.write_text("def 翻倍(n):\n    return n * 2\ndef main(value):\n    answer = 翻倍(value)\n", encoding="utf-8")
        env = dict(os.environ, PYTHONIOENCODING="gbk", PYTHONUTF8="0", PYTHONPATH=str(REPO / "src"))
        result = subprocess.run([sys.executable, "-m", "makotrace.cli", "graph", str(source),
                                 "--only-json", "--only-logic"], capture_output=True, env=env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8"))
        compact = json.loads(result.stdout.decode("utf-8"))
        self.assertIn("app.py::翻倍", compact["symbols"])


if __name__ == "__main__":
    unittest.main()
