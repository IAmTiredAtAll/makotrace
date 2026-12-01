"""Regression cases reported by DS against the installed 0.3.1 interface."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout

from makotrace.cli import main
from makotrace.query import GraphQuery, QueryError
from tests.test_query import fixture


class QueryUsability(unittest.TestCase):
    def cli(self, action, *args):
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / 'graph.json'
            snapshot.write_text(json.dumps(fixture()), encoding='utf-8')
            stream = io.StringIO()
            with redirect_stdout(stream):
                code = main(['query', str(snapshot), '--snapshot', '--action', action] + list(args))
            return code, json.loads(stream.getvalue())

    def test_cli_neighbor_limit_caps_both_nodes_and_edges(self):
        code, result = self.cli('neighbors', '--symbol', 'a', '--limit', '2', '--hops', '3', '--confidence', 'all')
        self.assertEqual(code, 0)
        self.assertLessEqual(len(result['data']['nodes']), 2)
        self.assertLessEqual(len(result['data']['edges']), 2)
        self.assertEqual(result['data']['limits']['max_nodes'], 2)
        self.assertTrue(result['data']['truncated'])

    def test_cli_path_limit_is_visit_budget_not_path_length(self):
        code, result = self.cli('path', '--source', 'a', '--target', 'c', '--limit', '1')
        self.assertEqual(code, 0)
        self.assertEqual(result['data']['max_visited'], 1)
        self.assertFalse(result['data']['found'])
        self.assertTrue(result['data']['truncated'])
        code, result = self.cli('path', '--source', 'a', '--target', 'c', '--limit', '5')
        self.assertEqual(code, 0)
        self.assertTrue(result['data']['found'])
        self.assertEqual(result['data']['hops'], 1)

    def test_cli_limit_conflicts_and_bounds_are_explicit(self):
        for args in [('--limit', '0'), ('--limit', '201'), ('--limit', '2', '--max-nodes', '3')]:
            code, result = self.cli('neighbors', '--symbol', 'a', *args)
            self.assertEqual(code, 2)
            self.assertIn('error', result)
        code, result = self.cli('path', '--source', 'a', '--target', 'c', '--limit', '3', '--max-visited', '4')
        self.assertEqual(code, 2)
        self.assertIn('not both', result['error']['message'])

    def test_search_defaults_to_real_definitions_and_other_kinds_are_explicit(self):
        payload = fixture()
        payload['nodes'][0].update(id='app.py::save', label='save')
        payload['ghosts'][0].update(id='ghost:saveSlots.value.findIndex', label='saveSlots.value.findIndex')
        payload['data_nodes'] = [{'id':'app.py::a$var:save', 'kind':'var', 'file':'app.py', 'label':'save'}]
        q = GraphQuery(payload)
        default = q.run('find_symbols', {'text':'save'})['data']
        self.assertEqual([n['id'] for n in default['symbols']], ['app.py::save'])
        self.assertEqual(default['kind_filter'], 'definitions')
        self.assertEqual(q.run('find_symbols', {'text':'save', 'kind':'all'})['data']['total'], 3)
        self.assertEqual(q.run('find_symbols', {'text':'save', 'kind':'ghost'})['data']['total'], 1)
        self.assertEqual(q.run('find_symbols', {'text':'save', 'kind':'var'})['data']['total'], 1)

    def test_source_default_has_no_neighboring_definitions_and_completion_is_honest(self):
        q = GraphQuery(fixture())
        source = q.run('read_source', {'symbol':'b'})['data']
        self.assertEqual(source['text'], 'beta')
        self.assertEqual(source['scope'], 'definition')
        self.assertEqual((source['start_line'], source['end_line']), (2, 2))
        self.assertFalse(source['truncated'])
        self.assertIsNone(source['next_start_line'])
        with self.assertRaisesRegex(QueryError, 'scope=file'):
            q.run('read_source', {'symbol':'b', 'start_line':3})
        context = q.run('read_source', {'symbol':'b', 'scope':'file', 'start_line':3})['data']
        self.assertEqual(context['text'], 'gamma\ndelta')

    def test_definition_pagination_stops_at_end_and_preserves_long_lines(self):
        payload = fixture()
        payload['nodes'][0].update(lineno=2, end_lineno=3)
        q = GraphQuery(payload)
        first = q.run('read_source', {'symbol':'a', 'max_chars':2})['data']
        self.assertEqual(first['text'], 'be')
        second = q.run('read_source', {'symbol':'a', 'start_line':first['next_start_line'], 'start_column':first['next_column']})['data']
        self.assertEqual(second['text'], 'ta\ngamma')
        self.assertFalse(second['truncated'])
        self.assertIsNone(second['next_start_line'])

    def test_missing_definition_coordinates_fall_back_without_claiming_a_function_range(self):
        payload = fixture()
        payload['nodes'][0]['end_lineno'] = None
        result = GraphQuery(payload).run('read_source', {'symbol':'a', 'max_lines':2})['data']
        self.assertEqual(result['scope'], 'file')
        self.assertFalse(result['definition_range_known'])
        self.assertIn('coordinates unavailable', result['note'])
        self.assertEqual(result['text'], 'alpha\nbeta')

    def test_cli_source_file_scope_is_explicit(self):
        code, result = self.cli('source', '--symbol', 'a')
        self.assertEqual(code, 0)
        self.assertEqual(result['data']['text'], 'alpha')
        code, result = self.cli('source', '--symbol', 'a', '--scope', 'file', '--max-lines', '2')
        self.assertEqual(code, 0)
        self.assertEqual(result['data']['text'], 'alpha\nbeta')


if __name__ == '__main__':
    unittest.main()
