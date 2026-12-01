import copy
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest

from makotrace.annotations import attach_annotations
from makotrace.calls import build_call_graph
from makotrace.cli import main
from makotrace.graph import build_payload
from makotrace.overview import build_overview, project_overview, format_overview
from makotrace.render import render_overview_html
from makotrace.scanner import scan_source
from makotrace.js_parser import HAS_JS_PARSER


def fixture(names, links=()):
    nodes = [{"id": "app.py::"+name, "label": name, "kind": "function", "file": "app.py", "lineno": i+1,
              "end_lineno": i+1, "doc": None} for i, name in enumerate(names)]
    edges = [{"id": "e"+str(i), "source": "app.py::"+a, "target": "app.py::"+b,
              "confidence": "resolved", "conditional": False, "guards": [], "lineno": i+1}
             for i, (a, b) in enumerate(links)]
    return {"nodes": nodes, "edges": edges, "ghosts": [], "sources": {"new": {}}, "meta": {"mode": "single"}, "errors": []}


class OverviewTests(unittest.TestCase):
    def test_budget_includes_root_and_folds_on_wide_graph(self):
        payload = fixture(["f"+str(i) for i in range(90)])
        model = build_overview(payload)
        for limit in (1, 2, 3, 6, 10, 20, 100):
            view = project_overview(model, limit)
            self.assertLessEqual(len(view["nodes"]), limit)
            self.assertEqual(view["nodes"][0]["parent"], None)
            if limit > 1:
                self.assertTrue(any(n["kind"] == "fold" or n.get("hidden") or n.get("more") for n in view["nodes"]) or len(view["nodes"]) == 92)

    def test_linear_chain_compresses_and_members_expand(self):
        names = ["loadData"] + ["step"+str(i) for i in range(30)]
        model = build_overview(fixture(names, zip(names, names[1:])))
        self.assertEqual(len(model["groups"]), 1)
        key = model["roots"][0]
        self.assertEqual(len(model["groups"][key]["members"]), 31)
        view = project_overview(model, 4, focus="members:"+key)
        self.assertEqual(len(view["nodes"]), 4)
        folded = view["nodes"][-1]
        next_page = project_overview(model, 4, focus=folded["expand"])
        self.assertNotEqual(next_page["nodes"][1].get("symbol"), view["nodes"][1].get("symbol"))
        self.assertLessEqual(len(next_page["nodes"]), 4)

    def test_folded_roots_are_all_reachable_without_duplicates(self):
        model = build_overview(fixture(["save"+str(i) for i in range(25)]))
        focus, represented = "project", []
        while focus:
            view = project_overview(model, 3, focus=focus)
            represented += [n["group"] for n in view["nodes"][1:] if "group" in n]
            focus = next((n["expand"] for n in view["nodes"] if n["kind"] == "fold"), None) or next((n["more"] for n in view["nodes"] if n.get("more")), None)
        self.assertEqual(len(represented), len(set(represented)))
        self.assertEqual(set(represented), set(model["roots"]))

    def test_cycles_and_self_calls_are_finite_groups(self):
        model = build_overview(fixture(["a", "b", "c"], [("a", "b"), ("b", "a"), ("c", "c")]))
        self.assertEqual(len(model["groups"]), 2)
        self.assertTrue(all(g["kind"] == "cycle" for g in model["groups"].values()))
        self.assertLessEqual(len(project_overview(model)["nodes"]), 10)

    def test_shared_targets_are_not_merged_or_counted_twice(self):
        model = build_overview(fixture(["a", "b", "c", "d"], [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]))
        self.assertEqual(len(model["groups"]), 4)
        view = project_overview(model, 30)
        self.assertEqual(sum(n["kind"] == "reference" for n in view["nodes"]), 1)
        self.assertEqual(sum(len(g["members"]) for g in model["groups"].values()), 4)

    def test_conditional_boundary_does_not_merge(self):
        payload = fixture(["a", "b"], [("a", "b")])
        payload["edges"][0].update(conditional=True, guards=[{"expr": "age >= 18"}])
        model = build_overview(payload)
        self.assertEqual(len(model["groups"]), 2)
        child = next(n for n in project_overview(model)["nodes"] if n.get("condition"))
        self.assertEqual(child["guards"], ["age >= 18"])

    def test_partial_conditions_and_long_guards_are_explicit(self):
        payload = fixture(["a", "b"], [("a", "b"), ("a", "b")])
        payload["edges"][0].update(conditional=True, guards=[{"expr": "x"*150}, {"expr": "y"}, {"expr": "z"}])
        node = next(n for n in project_overview(build_overview(payload))["nodes"] if n.get("condition"))
        self.assertEqual(node["condition"], "部分调用有条件")
        self.assertTrue(node["guards_truncated"])
        self.assertEqual(len(node["guards"][0]), 120)

    def test_cycle_internal_conditions_are_retained(self):
        payload = fixture(["a", "b"], [("a", "b"), ("b", "a")])
        payload["edges"][0].update(conditional=True, guards=[{"expr": "ready"}])
        model = build_overview(payload)
        key = model["roots"][0]
        self.assertEqual(model["groups"][key]["internal_conditions"][0]["guards"][0]["expr"], "ready")
        self.assertEqual(project_overview(model)["nodes"][1]["internal_conditions"], 1)

    def test_uncertain_calls_are_not_promoted_to_resolved_arcs(self):
        payload = fixture(["a", "b"], [("a", "b")])
        payload["edges"][0]["confidence"] = "possible"
        model = build_overview(payload)
        self.assertEqual(len(model["roots"]), 2)
        self.assertEqual(model["summary"]["uncertain_calls"], 1)
        self.assertTrue(any(n["kind"] == "uncertain" for n in project_overview(model)["nodes"]))

    def test_removed_nodes_and_calls_stay_out_of_current_overview(self):
        payload = fixture(["old", "new"], [("old", "new")])
        payload["nodes"][0]["status"] = "removed"
        payload["edges"][0]["status"] = "removed"
        model = build_overview(payload)
        self.assertEqual(set(model["members"]), {"app.py::new"})
        self.assertEqual(model["summary"]["calls"], 0)

    def test_distinct_same_names_keep_distinct_identity(self):
        payload = fixture(["save"])
        payload["nodes"].append(dict(payload["nodes"][0], id="other.py::save", file="other.py"))
        model = build_overview(payload)
        self.assertEqual(len(model["groups"]), 2)

    def test_independent_roots_are_organized_by_source_file(self):
        model = build_overview(fixture(["load_users", "save_users", "find_users"]))
        self.assertEqual(len(model["sections"]), 1)
        self.assertEqual(len(model["entries"]), 1)
        self.assertEqual(model["summary"]["functions"], 3)
        view = project_overview(model)
        self.assertEqual(view["nodes"][1]["kind"], "section")
        self.assertEqual(len(project_overview(model, focus=view["nodes"][1]["expand"])["nodes"]), 4)

    def test_unknown_names_get_neutral_chinese_description(self):
        model = build_overview(fixture(["flibbertigibbetXYZ"]))
        label = project_overview(model)["nodes"][1]["text"]
        self.assertNotIn("flibbertigibbet", label)
        self.assertEqual(label, "执行辅助处理")

    def test_empty_graph_is_a_single_node(self):
        view = project_overview(build_overview(fixture([])))
        self.assertEqual(len(view["nodes"]), 1)
        self.assertNotIn("expand", view["nodes"][0])

    def test_projection_is_deterministic_and_does_not_mutate_source(self):
        payload = fixture(["a", "b", "c"], [("a", "b"), ("a", "c")])
        before = copy.deepcopy(payload)
        model = build_overview(payload)
        reverse = dict(payload, nodes=list(reversed(payload["nodes"])), edges=list(reversed(payload["edges"])))
        self.assertEqual(project_overview(model), project_overview(build_overview(reverse)))
        self.assertEqual(payload, before)

    def test_long_chain_does_not_require_recursion(self):
        names = ["step"+str(i) for i in range(1500)]
        model = build_overview(fixture(names, zip(names, names[1:])))
        self.assertEqual(len(model["groups"]), 1)

    def test_ai_defaults_to_chinese_and_does_not_embed_sources_or_members(self):
        payload = fixture(["load_users"])
        payload["sources"]["new"]["app.py"] = "SECRET_SOURCE_SENTINEL"
        model = build_overview(payload)
        view = project_overview(model)
        self.assertEqual(view["language"], "zh")
        self.assertIn("读取用户", format_overview(view))
        encoded = json.dumps(view)
        self.assertNotIn("SECRET_SOURCE_SENTINEL", encoded)
        self.assertNotIn('"members"', encoded)
        self.assertIn("Load users", format_overview(project_overview(model, language="en")))

    def test_text_prints_children_beside_actual_parent(self):
        payload = fixture(["a", "b", "c", "orphan"], [("a", "b"), ("a", "c")])
        for node in payload["nodes"]:
            node["labels"] = {"zh": node["label"]}
        lines = format_overview(project_overview(build_overview(payload), 20)).splitlines()
        self.assertLess(next(i for i,s in enumerate(lines) if "- b" in s), next(i for i,s in enumerate(lines) if "- orphan" in s))

    def test_invalid_limits_focus_and_language(self):
        model = build_overview(fixture(["a"]))
        for limit in (0, -1, 101, True, 2.5):
            with self.assertRaises(ValueError):
                project_overview(model, limit)
        for focus in ("missing", "more:project:-1", "more:missing:1", "members:missing"):
            with self.assertRaises(ValueError):
                project_overview(model, focus=focus)
        with self.assertRaises(ValueError):
            project_overview(model, language="unknown")

    def test_two_node_budget_pages_make_progress(self):
        model = build_overview(fixture(["save"+str(i) for i in range(12)]))
        focus = next(iter(model["sections"]))
        represented, visited = [], set()
        while focus:
            self.assertNotIn(focus, visited)
            visited.add(focus)
            view = project_overview(model, 2, focus=focus)
            self.assertEqual(len(view["nodes"]), 2)
            represented.append(view["nodes"][1]["group"])
            focus = view["nodes"][0].get("more")
        self.assertEqual(len(represented), len(set(represented)))
        self.assertEqual(set(represented), set(model["roots"]))

    def test_ai_text_exposes_small_budget_sibling_navigation(self):
        model = build_overview(fixture(["a", "b", "c"]))
        view = project_overview(model, 2, focus=next(iter(model["sections"])))
        self.assertIn("more="+view["nodes"][0]["more"], format_overview(view))

    def test_place_description_uses_natural_chinese_word_order(self):
        from makotrace.overview_labels import describe
        self.assertEqual(describe({"id": "app.py::chatInCourtyard", "label": "chatInCourtyard"})[0], "在庭院交谈")

    def test_html_embeds_data_safely(self):
        payload = fixture(["a"])
        payload["nodes"][0]["labels"] = {"zh": '</script><img src=x onerror=alert(1)>'}
        html = render_overview_html(build_overview(payload), title="<script>title</script>")
        self.assertNotIn("</script><img", html)
        self.assertIn("&lt;script&gt;title&lt;/script&gt;", html)
        self.assertIn("overviewTree", html)


class AnnotationTests(unittest.TestCase):
    def payload(self, source, suffix=".py"):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/("app"+suffix)
            path.write_text(source, encoding="utf-8")
            return build_payload(build_call_graph(path))

    def test_preceding_and_body_comments_become_labels(self):
        payload = self.payload('# mako: zh: 读取用户资料\n# mako: en: Load user profiles\ndef load_users():\n    # mako: 本地读取\n    return []\n')
        node = payload["nodes"][0]
        self.assertEqual(node["labels"], {"zh": "读取用户资料", "en": "Load user profiles"})
        self.assertEqual(len(node["annotations"]), 3)
        self.assertEqual(project_overview(build_overview(payload))["nodes"][1]["text"], "读取用户资料")
        attach_annotations(payload)
        self.assertEqual(len(node["annotations"]), 3)

    def test_strings_are_not_comments_and_ignore_does_not_remove_functions(self):
        payload = self.payload('def a():\n    text = "# mako: fake"\n    return text\n\n# mako: ignore\ndef b():\n    return 2\n')
        nodes = {n["label"]: n for n in payload["nodes"]}
        self.assertNotIn("annotations", nodes["a"])
        self.assertEqual(nodes["b"]["labels"]["en"], "ignore")
        self.assertEqual(len(nodes), 2)

    def test_nested_comment_binds_to_inner_definition(self):
        payload = self.payload('def outer():\n    # mako: 内部计算\n    def inner():\n        return 1\n    return inner()\n')
        nodes = {n["label"]: n for n in payload["nodes"]}
        self.assertNotIn("annotations", nodes["outer"])
        self.assertEqual(nodes["outer.inner"]["labels"]["zh"], "内部计算")

    def test_annotation_only_change_keeps_fingerprint(self):
        before = 'def a():\n    # mako: 旧说明\n    return 1\n'
        after = before.replace("旧说明", "新说明")
        self.assertEqual(scan_source(before)[0].fingerprint, scan_source(after)[0].fingerprint)

    def test_python_if_branch_is_recovered_from_source_for_overview(self):
        payload = self.payload('def main(ready):\n    if ready:\n        save()\n\ndef save():\n    return 1\n')
        before = copy.deepcopy(payload)
        view = project_overview(build_overview(payload))
        conditional = [n for n in view["nodes"] if n.get("condition")]
        self.assertEqual(conditional[0]["guards"], ["ready"])
        self.assertEqual(payload, before)

    def test_python_loop_and_nested_function_guard_ownership(self):
        payload = self.payload('def main(items):\n    def inner():\n        save()\n    for item in items:\n        save()\n\ndef save():\n    return 1\n')
        from makotrace.overview_conditions import python_guards
        guards = python_guards(payload)
        self.assertEqual(guards["app.py::main", 5][0]["kind"], "for")
        self.assertNotIn(("app.py::main.inner", 3), guards)

    def test_else_branch_is_kept_as_negative_evidence(self):
        payload = self.payload('def main(ready):\n    if ready:\n        return 1\n    else:\n        save()\n\ndef save():\n    return 1\n')
        model = build_overview(payload)
        group = model["groups"][model["group_of"]["app.py::main"]]
        self.assertEqual(group["children"][0]["guards"], ["not (ready)"])
        from makotrace.overview_conditions import python_guards
        self.assertEqual(python_guards(payload)["app.py::main", 5][0]["branch"], "negative")

    @unittest.skipUnless(HAS_JS_PARSER, "optional JS parser")
    def test_js_comments_and_vue_script_labels_exclude_string_literals(self):
        source = '<template><div>// mako: 假说明</div></template>\n<script>\n// mako: 保存用户\nfunction saveUsers(){ return "// mako: fake"; }\n/* mako: en: Read settings */\nfunction readSettings(){ return {}; }\n</script>'
        payload = self.payload(source, ".vue")
        nodes = {n["label"]: n for n in payload["nodes"]}
        self.assertEqual(nodes["saveUsers"]["labels"]["zh"], "保存用户")
        self.assertEqual(nodes["readSettings"]["labels"]["en"], "Read settings")
        self.assertEqual(len(nodes["saveUsers"]["annotations"]), 1)


class OverviewCLITests(unittest.TestCase):
    def run_cli(self, *flags):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"app.py"
            path.write_text('# mako: 读取用户\ndef load_users():\n    return []\n', encoding="utf-8")
            with redirect_stdout(out), redirect_stderr(err):
                result = main(["graph", str(path)] + list(flags))
        return result, out.getvalue(), err.getvalue()

    def test_ai_chinese_default_optional_english_and_json(self):
        code, text, _ = self.run_cli("--overview", "--ai")
        self.assertEqual(code, 0)
        self.assertIn("读取用户", text)
        code, text, _ = self.run_cli("--overview", "3", "--ai", "--language", "en")
        self.assertEqual(code, 0)
        self.assertIn("Load users", text)
        code, text, _ = self.run_cli("--overview", "2", "--only-json")
        self.assertEqual(code, 0)
        self.assertLessEqual(len(json.loads(text)["nodes"]), 2)

    def test_invalid_combinations_return_errors(self):
        for flags in (("--ai",), ("--overview", "--only-logic", "--only-json"), ("--overview", "0", "--only-json")):
            self.assertEqual(self.run_cli(*flags)[0], 2)

    def test_snapshot_and_group_expansion(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"graph.json"
            payload = fixture(["a", "b", "c"], [("a", "b"), ("b", "c")])
            path.write_text(json.dumps(payload), encoding="utf-8")
            with redirect_stdout(out):
                code = main(["graph", str(path), "--snapshot", "--overview", "3", "--symbol", "app.py::b", "--only-json"])
            self.assertEqual(code, 0)
            view = json.loads(out.getvalue())
            self.assertEqual(view["nodes"][0]["count"], 3)
            expansion = next(n["expand"] for n in view["nodes"] if n["kind"] == "members")
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["graph", str(path), "--snapshot", "--overview", "3", "--expand", expansion, "--only-json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["focus"], expansion)


if __name__ == "__main__":
    unittest.main()
