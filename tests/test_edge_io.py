import copy
import json
from pathlib import Path
import tempfile
import unittest

from makotrace.calls import build_call_graph
from makotrace.edge_io import attach_edge_io
from makotrace.graph import build_payload
from makotrace.query import GraphQuery


def graph(files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, source in files.items():
            (root/name).write_text(source, encoding='utf-8')
        return build_call_graph(root)


class TestEdgeIO(unittest.TestCase):
    def test_python_uncertain_method_data_edges_keep_call_confidence(self):
        r=graph({'app.py':'class C:\n    def run(self,value):\n        return value\ndef main(x):\n    c=C()\n    y=c.run(x)\n    return y\n'})
        call=next(e for e in r.edges if e.target_raw=='c.run')
        self.assertEqual(call.confidence,'possible')
        related=[e for e in r.data_edges if (e.kind=='recv' and e.source=='app.py::C.run') or (e.kind=='param' and e.target=='app.py::C.run$param:value')]
        self.assertEqual(len(related),2)
        self.assertTrue(all(e.confidence=='possible' for e in related))

    def test_cross_file_inputs_returns_receivers_and_machine_query(self):
        result = graph({'app.py': 'from worker import twice\ndef main(payload):\n    answer = twice(payload)\n    return answer\n',
                        'worker.py': 'def twice(value):\n    return value * 2\n'})
        payload = build_payload(result)
        edge = payload['edges'][0]
        self.assertEqual(edge['io']['arguments'], ['payload'])
        self.assertEqual(edge['param_map'], [{'arg': 'payload', 'param': 'value'}])
        self.assertEqual(edge['io']['returns'][0]['expr'], 'value * 2')
        self.assertEqual(edge['io']['receivers'], [{'id':'app.py::main$var:answer','name':'answer'}])
        queried = GraphQuery(json.loads(json.dumps(payload))).run('get_symbol', {'symbol':'app.py::main'})['data']
        self.assertEqual(queried['outgoing'][0]['io'], edge['io'])

    def test_unknown_external_return_is_not_invented_but_receiver_is_retained(self):
        payload = build_payload(graph({'app.py':'import remote\ndef main(item):\n    answer = remote.fetch(item)\n    return answer\n'}))
        edge = payload['edges'][0]
        self.assertEqual(edge['confidence'], 'unresolved')
        self.assertTrue(edge['external'])
        self.assertEqual(edge['io']['return_status'], 'unknown')
        self.assertEqual(edge['io']['returns'], [])
        self.assertEqual(edge['io']['receivers'][0]['name'], 'answer')

    def test_multiple_calls_to_same_target_on_one_line_do_not_cross_pair_receivers(self):
        payload = build_payload(graph({'app.py':'def f(x):\n    return x\ndef main(x,y):\n    a=f(x); b=f(y)\n'}))
        self.assertEqual(len(payload['edges']), 2)
        for edge in payload['edges']:
            self.assertTrue(edge['io']['receiver_ambiguous'])
            self.assertEqual(edge['io']['receivers'], [])
        self.assertEqual([e['io']['arguments'] for e in payload['edges']], [['x'],['y']])

    def test_diff_keeps_new_and_removed_return_evidence_separate(self):
        old = graph({'app.py':"def f(x):\n    return 'old'\ndef main():\n    a=f(1)\ndef gone():\n    b=f(3)\n"})
        new = graph({'app.py':"def f(x):\n    return 'new'\ndef main():\n    a=f(2)\n"})
        payload = build_payload(new, old)
        current = next(e for e in payload['edges'] if e['source']=='app.py::main')
        removed = next(e for e in payload['edges'] if e['source']=='app.py::gone')
        self.assertEqual(current['io']['returns'][0]['expr'], "'new'")
        self.assertEqual(current['io']['arguments'], ['2'])
        self.assertEqual(removed['status'], 'removed')
        self.assertEqual(removed['io']['returns'][0]['expr'], "'old'")
        self.assertEqual(removed['io']['receivers'][0]['name'], 'b')

    def test_missing_evidence_and_spread_arguments_remain_literal(self):
        payload = build_payload(graph({'app.py':'def f(*args, **kwargs):\n    pass\ndef main(xs, values):\n    f(*xs)\n    f(**values)\n    f()\n'}))
        self.assertEqual([e['io']['arguments'] for e in payload['edges']], [['*xs'],['**values'],[]])
        self.assertTrue(all(e['io']['return_status']=='unknown' for e in payload['edges']))
        self.assertTrue(all(not e['io']['receivers'] for e in payload['edges']))

    def test_summary_limit_is_explicit_and_does_not_pull_nested_returns(self):
        returns = ''.join('    if x == %d:\n        return %d\n' % (i,i) for i in range(10))
        payload = build_payload(graph({'app.py':'def f(x):\n    def nested():\n        return "private"\n'+returns+'def main(x):\n    return f(x)\n'}))
        edge = next(e for e in payload['edges'] if e['source']=='app.py::main')
        self.assertEqual(edge['io']['returns_total'], 10)
        self.assertEqual(len(edge['io']['returns']), 8)
        self.assertTrue(edge['io']['returns_truncated'])
        self.assertNotIn('private', str(edge['io']['returns']))

    def test_saved_payload_migration_is_idempotent_and_preserves_graph(self):
        payload = build_payload(graph({'app.py':'def f(x):\n    return x\ndef main(x):\n    a=f(x)\n'}))
        for edge in payload['edges']:
            edge.pop('io')
        original = copy.deepcopy(payload)
        attach_edge_io(payload)
        first = copy.deepcopy(payload)
        attach_edge_io(payload)
        self.assertEqual(first, payload)
        for edge in payload['edges']:
            edge.pop('io')
        self.assertEqual(original, payload)
