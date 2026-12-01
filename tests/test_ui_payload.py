"""Offline explorer source snapshots share the graph/JSON data contract."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from makotrace.calls import build_call_graph
from makotrace.cli import main
from makotrace.graph import build_payload
from makotrace.model import CallGraphResult, FunctionInfo
from makotrace.render import render_html
from tests.test_gitdiff import make_repo
from makotrace.js_adapter import HAS_JS_PARSER


class TestExplorerPayload(unittest.TestCase):
    @unittest.skipUnless(HAS_JS_PARSER, 'requires JS backend')
    def test_vue_guards_use_original_source_lines_without_repeated_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'app.vue').write_text(
                '<template>test</template>\n\n<script>\n'
                'function run(x) {\n  if (x) { a(); b(); }\n}\n</script>', encoding='utf-8')
            result = build_call_graph(root)
            self.assertEqual(result.errors, [])
            self.assertEqual([e.guards[0]['lineno'] for e in result.edges], [5, 5])
            self.assertEqual([e.lineno for e in result.edges], [5, 5])

    def test_directory_and_single_file_source_with_original_line_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = '# 中文\n\ndef run(x):\n    return x + 1\n'
            (root / 'app.py').write_text(source, encoding='utf-8')
            for path in (root, root / 'app.py'):
                payload = build_payload(build_call_graph(path))
                self.assertEqual(payload['sources']['new'], {'app.py': source})
                self.assertEqual(payload['nodes'][0]['lineno'], 3)
                self.assertEqual(payload['nodes'][0]['end_lineno'], 4)

    def test_diff_embeds_both_versions_including_deleted_functions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old, new = root / 'old', root / 'new'
            old.mkdir()
            new.mkdir()
            (old / 'app.py').write_text('def gone():\n    return 1\n', encoding='utf-8')
            (new / 'app.py').write_text('def added():\n    return 2\n', encoding='utf-8')
            payload = build_payload(build_call_graph(new), build_call_graph(old))
            self.assertIn('gone', payload['sources']['old']['app.py'])
            self.assertIn('added', payload['sources']['new']['app.py'])
            removed = next(n for n in payload['nodes'] if n['status'] == 'removed')
            self.assertEqual(removed['end_lineno'], 2)

    def test_unavailable_source_does_not_break_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'app.py'
            path.write_text('def run():\n    pass\n', encoding='utf-8')
            result = build_call_graph(path)
        payload = build_payload(result)
        self.assertEqual(payload['sources']['new'], {})
        self.assertEqual(len(payload['nodes']), 1)

    def test_source_paths_cannot_escape_analysis_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'root'
            root.mkdir()
            (root.parent / 'outside.py').write_text('PRIVATE', encoding='utf-8')
            node = FunctionInfo('../outside.py::f', 'f', '../outside.py', None,
                                [], 1, 1, {}, '')
            payload = build_payload(CallGraphResult(root=str(root), nodes=[node]))
            self.assertEqual(payload['sources']['new'], {})

    def test_script_closing_source_cannot_escape_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'app.py').write_text('def run():\n    return "</script><script>alert(1)</script>"\n', encoding='utf-8')
            payload = build_payload(build_call_graph(root))
            page = render_html(payload)
            self.assertNotIn('</script><script>alert(1)</script>', page)
            self.assertIn('<\\/script>', page)
            self.assertNotIn('<script src=', page)
            self.assertNotIn('<link rel="stylesheet"', page)

    def test_git_diff_keeps_source_after_revision_tempdir_is_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp))
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(['graph', str(root / 'src'), '--diff-git', 'HEAD~1', '--json'])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertIn('def gone', payload['sources']['old']['app.py'])
            self.assertIn('def h', payload['sources']['new']['app.py'])
            self.assertIn('@ HEAD~1', payload['meta']['old_root'])


if __name__ == '__main__':
    unittest.main()
