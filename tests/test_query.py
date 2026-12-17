import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

from makotrace.cli import main
from makotrace.mcp_server import MCPServer, serve
from makotrace.query import GraphQuery, QueryError
from makotrace.render import render_html


def fixture():
    nodes = [{"id": name, "label": name, "kind": "function", "file": "app.py", "lineno": i + 1, "end_lineno": i + 1}
             for i, name in enumerate(["a", "b", "c", "d"])]
    edges = [{"id": "e" + str(i), "source": a, "target": b, "confidence": confidence,
              "conditional": i == 0, "guards": [{"kind": "if", "expr": "ready", "branch": "positive", "lineno": 1}] if i == 0 else [], "lineno": i + 1}
             for i, (a, b, confidence) in enumerate([("a", "b", "resolved"), ("b", "c", "resolved"),
                                                   ("a", "c", "resolved"), ("c", "a", "resolved"), ("c", "d", "possible"), ("a", "ghost:x", "unresolved")])]
    edges[-1]["external"] = True
    return {"meta": {"root": "demo", "mode": "single", "files": 1, "summary": {"nodes": 4, "edges": 6, "confidence": {"resolved": 4, "possible": 1, "unresolved": 1}}},
            "nodes": nodes, "edges": edges, "ghosts": [{"id": "ghost:x", "kind": "ghost", "label": "x", "external": True}],
            "data_nodes": [], "data_edges": [], "errors": [], "sources": {"new": {"app.py": "alpha\nbeta\ngamma\ndelta\n"}}}


class TestQuery(unittest.TestCase):
    def setUp(self):
        self.payload = fixture()
        self.query = GraphQuery(self.payload)

    def test_search_pages_exact_ids_and_errors(self):
        first = self.query.run("find_symbols", {"file": "app.py", "limit": 2})["data"]
        second = self.query.run("find_symbols", {"file": "app.py", "limit": 2, "offset": first["next_offset"]})["data"]
        self.assertEqual([n["id"] for n in first["symbols"] + second["symbols"]], ["a", "b", "c", "d"])
        self.assertIsNone(second["next_offset"])
        with self.assertRaises(QueryError):
            self.query.run("get_symbol", {"symbol": "typo"})
        self.assertEqual(self.query.run("get_symbol", {"symbol": "a"})["data"]["outgoing"][0]["guards"][0]["expr"], "ready")

    def test_cycles_direction_limits_and_uncertainty(self):
        outgoing = self.query.run("trace_neighbors", {"symbol": "a", "hops": 3, "direction": "outgoing"})["data"]
        self.assertEqual({n["id"] for n in outgoing["nodes"]}, {"a", "b", "c"})
        self.assertTrue(all(e["confidence"] == "resolved" for e in outgoing["edges"]))
        limited = self.query.run("trace_neighbors", {"symbol": "a", "hops": 3, "confidence": "all", "max_nodes": 2, "max_edges": 1})["data"]
        self.assertEqual(len(limited["nodes"]), 2)
        self.assertLessEqual(len(limited["edges"]), 1)
        self.assertTrue(limited["truncated"])
        incoming = self.query.run("trace_neighbors", {"symbol": "d", "direction": "incoming", "confidence": "possible"})["data"]
        self.assertEqual({n["id"] for n in incoming["nodes"]}, {"c", "d"})

    def test_path_is_shortest_and_never_promotes_uncertain_edges(self):
        direct = self.query.run("find_call_path", {"source": "a", "target": "c"})["data"]
        self.assertEqual(direct["hops"], 1)
        self.assertEqual(direct["edges"][0]["id"], "e2")
        self.assertFalse(self.query.run("find_call_path", {"source": "a", "target": "d"})["data"]["found"])
        uncertain = self.query.run("find_call_path", {"source": "a", "target": "d", "confidence": "all"})["data"]
        self.assertTrue(uncertain["found"])
        self.assertEqual(uncertain["edges"][-1]["confidence"], "possible")
        exhausted = self.query.run("find_call_path", {"source": "a", "target": "d", "max_visited": 1})["data"]
        self.assertTrue(exhausted["truncated"])
        self.assertEqual(self.query.run("find_call_path", {"source": "a", "target": "a"})["data"]["hops"], 0)

    def test_diff_paths_do_not_mix_versions_and_old_locations_are_honest(self):
        p = copy.deepcopy(self.payload)
        p["meta"]["mode"] = "diff"
        p["edges"] = p["edges"][:2]
        p["edges"][0]["status"] = "added"
        p["edges"][1]["status"] = "removed"
        p["sources"]["old"] = {"app.py": "old\nfirst\nbody\n"}
        q = GraphQuery(p)
        for version in ("new", "old"):
            self.assertFalse(q.run("find_call_path", {"source": "a", "target": "c", "version": version})["data"]["found"])
        source = q.run("read_source", {"symbol": "b", "version": "old"})["data"]
        self.assertFalse(source["definition_range_known"])
        self.assertIsNone(q.run("get_symbol", {"symbol": "b", "version": "old"})["data"]["symbol"]["lineno"])
        self.assertTrue(source["text"].startswith("old"))

    def test_source_limits_pagination_and_missing_targets(self):
        first = self.query.run("read_source", {"symbol": "a", "max_chars": 3, "scope": "file"})["data"]
        self.assertEqual(first["text"], "alp")
        rest = self.query.run("read_source", {"symbol": "a", "start_line": first["next_start_line"], "start_column": first["next_column"], "max_chars": 10, "scope": "file"})["data"]
        self.assertTrue(rest["text"].startswith("ha\nbeta"))
        self.assertLessEqual(len(rest["text"]), 10)
        self.assertFalse(self.query.run("read_source", {"symbol": "ghost:x"})["data"]["available"])
        with self.assertRaises(QueryError):
            self.query.run("read_source", {"symbol": "a", "start_line": 100})
        with self.assertRaises(QueryError):
            self.query.run("read_source", {"symbol": "a", "file": "../../secret"})

    def test_invalid_arguments_and_payload_do_not_pass(self):
        for args in ({"hops": True}, {"hops": 100}, {"confidence": "certain"}, {"max_nodes": 0}):
            with self.assertRaises(QueryError):
                self.query.run("trace_neighbors", dict(symbol="a", **args))
        with self.assertRaises(QueryError):
            GraphQuery({"nodes": [{"kind": "function"}], "edges": []})

    def test_oversized_call_arguments_return_a_recoverable_error(self):
        p = copy.deepcopy(self.payload)
        p["edges"][0]["args"] = ["x" * 250001]
        q = GraphQuery(p)
        with self.assertRaisesRegex(QueryError, "Narrow the query"):
            q.run("get_symbol", {"symbol": "a"})
        self.assertEqual(q.run("read_source", {"symbol": "a", "scope": "file"})["data"]["text"], "alpha\nbeta\ngamma\ndelta")

    def test_json_html_snapshot_cli_and_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_path, html_path = Path(tmp) / "graph.json", Path(tmp) / "graph.html"
            json_path.write_text(json.dumps(self.payload), encoding="utf-8")
            html_path.write_text(render_html(self.payload), encoding="utf-8")
            q = GraphQuery.open(json_path, True)
            self.assertEqual(q.project["snapshot_id"], GraphQuery.open(html_path, True).project["snapshot_id"])
            stream = io.StringIO()
            with redirect_stdout(stream):
                code = main(["query", str(html_path), "--snapshot", "--action", "path", "--source", "a", "--target", "c"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(stream.getvalue())["data"], q.run("find_call_path", {"source": "a", "target": "c"})["data"])
            old_id = q.project["snapshot_id"]
            p = copy.deepcopy(self.payload);p["errors"] = ["test warning"]
            json_path.write_text(json.dumps(p), encoding="utf-8")
            self.assertEqual(q.run("refresh_project")["data"]["error_count"], 1)
            self.assertNotEqual(old_id, q.project["snapshot_id"])

    def test_live_project_query(self):
        q = GraphQuery.open(Path(__file__).parent.parent / "examples" / "axis_demo.py")
        self.assertGreater(q.run("project_summary")["data"]["calls"], 0)
        found = q.run("find_symbols", {"text": "::start", "kind": "function"})["data"]["symbols"]
        self.assertEqual(len(found), 1)
        self.assertIn("def start", q.run("read_source", {"symbol": found[0]["id"]})["data"]["text"])


class TestMCP(unittest.TestCase):
    def test_stdio_subprocess_lifecycle_and_query_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "graph.json"
            path.write_text(json.dumps(fixture()), encoding="utf-8")
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "acceptance", "version": "1"}, "capabilities": {}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "find_call_path", "arguments": {"source": "a", "target": "c"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_symbol", "arguments": {"symbol": "typo"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "not_a_tool"}},
            ]
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).parent.parent / "src"))
            result = subprocess.run([sys.executable, "-m", "makotrace.cli", "mcp", str(path), "--snapshot"],
                                    input="\n".join(json.dumps(r) for r in requests) + "\n", capture_output=True, text=True, encoding="utf-8", env=env, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            replies = {r["id"]: r for r in map(json.loads, result.stdout.splitlines())}
            self.assertEqual(set(replies), {1, 2, 3, 4, 5})
            tool_names = {tool["name"] for tool in replies[2]["result"]["tools"]}
            self.assertEqual(len(tool_names), 9)
            self.assertIn("inspect_field", tool_names)
            self.assertIn("impact", tool_names)
            self.assertEqual(replies[3]["result"]["structuredContent"]["data"], GraphQuery(fixture()).run("find_call_path", {"source": "a", "target": "c"})["data"])
            self.assertTrue(replies[4]["result"]["isError"])
            self.assertEqual(replies[5]["error"]["code"], -32602)

    def test_protocol_errors_notifications_and_modern_version_boundary(self):
        server = MCPServer(GraphQuery(fixture()))
        self.assertEqual(server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["error"]["code"], -32002)
        modern = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}})
        self.assertEqual(modern["error"]["code"], -32022)
        self.assertIn("2025-11-25", modern["error"]["data"]["supported"])
        self.assertIsNone(server.handle({"jsonrpc": "2.0", "method": "notifications/cancelled"}))
        self.assertEqual(server.handle([])["error"]["code"], -32600)
        stream = io.StringIO()
        serve(GraphQuery(fixture()), io.StringIO('bad JSON\n{"jsonrpc":"2.0","id":7,"method":"ping"}\n'), stream)
        replies = list(map(json.loads, stream.getvalue().splitlines()))
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1]["result"], {})


class TestFuzzySearch(unittest.TestCase):
    """模糊查找：子序列命中排精确之后、逐项标注、缺省行为不变。"""

    def setUp(self):
        self.payload = fixture()
        self.payload["nodes"].append({"id": "summarizeNote", "label": "summarizeNote",
                                      "kind": "function", "file": "app.py", "lineno": 9, "end_lineno": 9})
        self.query = GraphQuery(self.payload)

    def test_default_off_keeps_substring_only(self):
        data = self.query.run("find_symbols", {"text": "sum"})["data"]
        self.assertEqual([s["id"] for s in data["symbols"]], ["summarizeNote"])
        self.assertFalse(data["fuzzy"])

    def test_fuzzy_appends_subsequence_after_exact(self):
        # "mm" 是 summarizeNote 的子串（su-mma）；"sm" 只满足子序列 → 模糊补位
        exact = self.query.run("find_symbols", {"text": "mm", "fuzzy": True})["data"]
        self.assertEqual([s["id"] for s in exact["symbols"]], ["summarizeNote"])
        self.assertEqual(exact["symbols"][0]["match"], "substring")
        fuzzy = self.query.run("find_symbols", {"text": "sm", "fuzzy": True})["data"]
        self.assertEqual([s["id"] for s in fuzzy["symbols"]], ["summarizeNote"])
        self.assertEqual(fuzzy["symbols"][0]["match"], "fuzzy")
        self.assertGreaterEqual(fuzzy["total"], fuzzy["total_substring"])

    def test_fuzzy_requires_ordered_subsequence(self):
        # "em"：夹具中 e 之后没有 m（无序子序列）→ 无命中
        data = self.query.run("find_symbols", {"text": "em", "fuzzy": True})["data"]
        self.assertEqual(data["symbols"], [])

    def test_no_text_with_fuzzy_returns_all_as_substring(self):
        data = self.query.run("find_symbols", {"fuzzy": True})["data"]
        self.assertEqual(data["total"], data["total_substring"])

    def search_nodes(self, nodes, text, **kwargs):
        payload = fixture()
        payload["nodes"] = [dict(kind="function", lineno=1, end_lineno=1, **node) for node in nodes]
        payload["edges"] = []
        return GraphQuery(payload).run("find_symbols", dict(text=text, fuzzy=True, **kwargs))["data"]

    def test_fuzzy_cannot_join_function_and_path(self):
        result = self.search_nodes([{"id": "views.py::start", "label": "start", "file": "views.py"}], "save")
        self.assertEqual(result["symbols"], [])

    def test_fuzzy_symbol_match_precedes_path_only_match(self):
        result = self.search_nodes([
            {"id": "save.py::run", "label": "run", "file": "save.py"},
            {"id": "z.py::sxxxxvxxxxe", "label": "sxxxxvxxxxe", "file": "z.py"},
        ], "sve")
        self.assertEqual([node["label"] for node in result["symbols"]], ["sxxxxvxxxxe", "run"])

    def test_fuzzy_symbol_ranking_ignores_directory_length(self):
        name = "advanceTime"
        result = self.search_nodes([
            {"id": "a.py::advanceTime.callback", "label": "advanceTime.callback", "file": "a.py"},
            {"id": "very/long/directory/name/z.py::" + name, "label": name, "file": "very/long/directory/name/z.py"},
        ], "adtm")
        self.assertEqual(result["symbols"][0]["label"], name)

    def test_substring_precedes_fuzzy_and_pagination_has_no_duplicates(self):
        nodes = [
            {"id": "a.py::save", "label": "save", "file": "a.py"},
            {"id": "z.py::sve", "label": "sve", "file": "z.py"},
            {"id": "b.py::solve", "label": "solve", "file": "b.py"},
        ]
        first = self.search_nodes(nodes, "sve", limit=1)
        self.assertEqual(first["symbols"][0]["label"], "sve")
        self.assertEqual(first["symbols"][0]["match"], "substring")
        second = self.search_nodes(nodes, "sve", limit=2, offset=first["next_offset"])
        self.assertEqual(first["total"], 3)
        self.assertEqual(first["total_substring"], 1)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(len({node["id"] for node in first["symbols"] + second["symbols"]}), 3)

    def test_fuzzy_ties_and_case_have_stable_order(self):
        nodes = [{"id": name + ".py::save", "label": "save", "file": name + ".py"} for name in ("z", "a")]
        result = self.search_nodes(nodes, "SVE")
        self.assertEqual([node["id"] for node in result["symbols"]], ["a.py::save", "z.py::save"])

    def test_fuzzy_keeps_file_and_kind_filters(self):
        payload = fixture()
        payload["nodes"] += [
            {"id": file + "::save", "label": "save", "kind": kind, "file": file, "lineno": 1, "end_lineno": 1}
            for file, kind in (("a.py", "function"), ("b.py", "function"), ("c.py", "var"))]
        query = GraphQuery(payload)
        result = query.run("find_symbols", {"text": "sve", "fuzzy": True, "file": "a.py"})["data"]
        self.assertEqual([node["id"] for node in result["symbols"]], ["a.py::save"])
        self.assertEqual(query.run("find_symbols", {"text": "sve", "fuzzy": True})["data"]["total"], 2)
        self.assertEqual(query.run("find_symbols", {"text": "sve", "fuzzy": True, "kind": "all"})["data"]["total"], 3)

    def test_mcp_fuzzy_search_uses_same_rank_and_marker(self):
        requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                        "protocolVersion": "2025-11-25", "clientInfo": {"name": "test", "version": "1"}, "capabilities": {}}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                        "name": "find_symbols", "arguments": {"text": "smrie", "fuzzy": True}}}]
        output = io.StringIO()
        serve(self.query, io.StringIO("\n".join(json.dumps(row) for row in requests) + "\n"), output)
        result = json.loads(output.getvalue().splitlines()[-1])["result"]
        self.assertFalse(result.get("isError", False))
        data = json.loads(result["content"][0]["text"])["data"]
        self.assertEqual(data["symbols"][0]["id"], "summarizeNote")
        self.assertEqual(data["symbols"][0]["match"], "fuzzy")

    def test_cli_fuzzy_flag_and_marker(self):
        import contextlib
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("def summarizeNote():\n    return 1\n", encoding="utf-8")
            with redirect_stdout(out):
                code = main(["query", str(root), "--action", "search",
                             "--text", "smrie", "--fuzzy"])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())["data"]
        ids = [s["id"] for s in data["symbols"]]
        self.assertTrue(any(i.endswith("::summarizeNote") for i in ids))
        marked = [s for s in data["symbols"] if s["id"].endswith("::summarizeNote")][0]
        self.assertEqual(marked["match"], "fuzzy")

    def test_cli_fuzzy_explicit_flag_on_other_actions_errors(self):
        # 与 --hops 传给 summary 同一约定：schema 严格制，不支持即报 JSON 错误
        import contextlib
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("def a():\n    return 1\n", encoding="utf-8")
            with redirect_stdout(out):
                main(["query", str(root), "--action", "summary", "--fuzzy"])
        err = json.loads(out.getvalue()).get("error")
        self.assertIsNotNone(err)
        self.assertIn("not supported", err["message"])
        # 未传 flag 时不受影响
        out2 = io.StringIO()
        with redirect_stdout(out2):
            main(["query", str(root), "--action", "summary"])
        self.assertIsNone(json.loads(out2.getvalue()).get("error"))
