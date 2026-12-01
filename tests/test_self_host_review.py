"""Independent counterexamples found while reviewing the DS implementation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from makotrace.calls import build_call_graph


class TestSelfHostReview(unittest.TestCase):
    def graph(self, sources):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for name, text in sources.items():
            path = root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        return root, build_call_graph(root)

    def test_package_definitions_do_not_become_same_named_modules(self):
        for definition in ['class api:\n    @staticmethod\n    def run(): return 11\n',
                           'def api(): return 11\n', 'api = object()\n',
                           'from .other import api\n']:
            with self.subTest(definition=definition):
                _, graph = self.graph({'pkg/__init__.py':definition,
                    'pkg/api.py':'def run(): return 22\n',
                    'pkg/a.py':'from . import api\ndef main(): return api.run()\n'})
                edge = next(e for e in graph.edges if e.caller_id=='pkg/a.py::main')
                self.assertEqual(edge.confidence,'unresolved')
                self.assertIsNone(edge.callee_id)
                self.assertFalse(edge.external)

    def test_from_named_package_respects_existing_binding(self):
        _, graph = self.graph({'pkg/sub/__init__.py':'def deep(): return 11\n',
            'pkg/sub/deep.py':'def leaf(): return 22\n',
            'pkg/a.py':'from .sub import deep\ndef main(): return deep.leaf()\n'})
        edge = next(e for e in graph.edges if e.caller_id=='pkg/a.py::main')
        self.assertEqual(edge.confidence,'unresolved')
        self.assertIsNone(edge.callee_id)

    def test_real_module_and_direct_package_function_still_resolve(self):
        _, graph = self.graph({'pkg/__init__.py':'def entry(): return 11\n',
            'pkg/api.py':'def run(): return 22\n',
            'pkg/a.py':'from . import api, entry\ndef main():\n    entry()\n    return api.run()\n'})
        edges = {e.target_raw:e for e in graph.edges if e.caller_id=='pkg/a.py::main'}
        self.assertEqual(edges['entry'].callee_id,'pkg/__init__.py::entry')
        self.assertEqual(edges['api.run'].callee_id,'pkg/api.py::run')
        self.assertTrue(all(e.confidence=='resolved' for e in edges.values()))

    def test_scanned_package_root_init_binding_is_available(self):
        _, graph = self.graph({'__init__.py':'def entry(): return 11\n',
            'a.py':'from . import entry\ndef main(): return entry()\n'})
        edge = next(e for e in graph.edges if e.caller_id=='a.py::main')
        self.assertEqual(edge.callee_id,'__init__.py::entry')
        self.assertEqual(edge.confidence,'resolved')

    def test_argparse_chinese_errors_are_utf8_before_parse_completes(self):
        env = dict(os.environ, PYTHONIOENCODING='gbk', PYTHONUTF8='0',
            PYTHONPATH=str(Path(__file__).resolve().parents[1]/'src'))
        for args in [('scan','.','--未知参数'),
                     ('query','.','--action','未知动作')]:
            with self.subTest(args=args):
                result=subprocess.run([sys.executable,'-m','makotrace.cli']+list(args),
                    capture_output=True,env=env,timeout=20)
                self.assertEqual(result.returncode,2)
                self.assertIn('未知',result.stderr.decode('utf-8'))


if __name__=='__main__':
    unittest.main()
