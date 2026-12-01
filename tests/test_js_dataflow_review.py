import unittest
from types import SimpleNamespace
from makotrace.js_dataflow import _Collector
from tests.test_js_dataflow import build, dedges, requires_js


@requires_js
class TestJSDataflowReview(unittest.TestCase):
    def test_spread_prevents_false_mapping_of_later_arguments(self):
        r=build({'a.js':'function f(a,b,c){return c}\nfunction main(first,xs,last){return f(first,...xs,last)}'})
        params=dedges(r,'param')
        self.assertEqual([(e.source,e.target) for e in params], [('a.js::main$param:first','a.js::f$param:a')])
        self.assertEqual(r.edges[0].param_map[0], {'param':'a','arg':'first'})
        self.assertFalse(any(p.get('param') in ('b','c') for p in r.edges[0].param_map))

    def test_arrow_expression_is_a_return_with_real_evidence(self):
        r=build({'a.js':'const twice = x => x * 2;\nfunction main(x){const out=twice(x);return out}'})
        ret=dedges(r,'return','a.js::twice')
        self.assertEqual(ret[0].expr, 'return x * 2')
        self.assertTrue(dedges(r,'read','a.js::twice$param:x'))

    def test_callback_shadow_does_not_read_parent_parameter(self):
        r=build({'a.js':'function main(x,xs){const out=xs.map(x=>{return x+1});return out}'})
        self.assertFalse([e for e in dedges(r,'read') if e.source=='a.js::main$param:x' and e.target=='a.js::main'])
        self.assertTrue([e for e in dedges(r,'read') if 'callback' in e.source and e.source.endswith('$param:x')])

    def test_parameter_reassignment_and_augmented_read_share_identity(self):
        r=build({'a.js':'function f(x){x=1;x+=2;return x}'})
        self.assertTrue(all(e.target=='a.js::f$param:x' for e in dedges(r,'write')))
        self.assertGreaterEqual(len(dedges(r,'read','a.js::f$param:x')),2)
        self.assertFalse(any('$attr:x.value' in n.id or '$var:x' in n.id for n in r.data_nodes))

    def test_receiver_expression_has_actual_variable_name(self):
        r=build({'a.js':'function f(){return 1}\nfunction main(){const answer=f();return answer}'})
        self.assertEqual(dedges(r,'recv')[0].expr, 'f(...) → answer')

    def test_conditional_return_never_invents_placeholder_variables(self):
        r=build({'a.js':'function f(flag){return flag ? 17 : 29}'})
        ret=dedges(r,'return')[0]
        self.assertEqual(ret.expr,'return flag ? 17 : 29')
        self.assertIn('简化表达式', ret.note)

    def test_known_possible_target_is_not_upgraded_by_receiver(self):
        unit=SimpleNamespace(imports={})
        c=_Collector('a.js::main','a.js',None,1,unit,lambda *_:('a.js::f','function','possible','f','',False),{},set(),set())
        c._recv(None,'a.js::main$var:out','out',1)
        self.assertEqual(c.edges[0].confidence,'possible')
