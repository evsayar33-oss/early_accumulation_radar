import json
from pathlib import Path
import tempfile
import unittest
from research_v4 import v18_forward_memo as m


class ForwardMemoTests(unittest.TestCase):
    def test_exact_persistent_hit_and_revised_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);cache=root/'memo';report=root/'latest';version='a'*40
            calls=[]
            def evaluate(rows,rule):
                calls.append((rows,rule));return {'valid':len(rows),'reason':'INSUFFICIENT_EVIDENCE','transfer':{}}
            rows=[{'id':'one','features':{'x':True},'outcome':{'label':'UP'}}];rule={'terms':[['x',True]]}
            first=m.ForwardMemo(version);fp=first.window_digest(rows,{})
            expected=first.evaluate(rows,rule,fp,evaluate);proof=first.write(cache)
            report.write_text(json.dumps({'forward_calculation_cache':proof}))
            second=m.ForwardMemo.load(version,report,cache)
            self.assertEqual(second.evaluate(rows,rule,second.window_digest(rows,{}),evaluate),expected)
            self.assertEqual(len(calls),1);self.assertEqual(second.hits,1)
            revised=[{**rows[0],'outcome':{'label':'DOWN'}}]
            second.evaluate(revised,rule,second.window_digest(revised,{}),evaluate)
            self.assertEqual(len(calls),2)
            self.assertEqual(m.ForwardMemo.load('b'*40,report,cache).previous,{})
            cache.write_bytes(cache.read_bytes()+b'x')
            self.assertEqual(m.ForwardMemo.load(version,report,cache).previous,{})
    def test_order_and_rule_are_part_of_identity(self):
        cache=m.ForwardMemo('a'*40);rows=[{'id':'1'},{'id':'2'}]
        self.assertNotEqual(cache.window_digest(rows,{}),cache.window_digest(rows[::-1],{}))
        calls=[]
        def evaluate(rows,rule):calls.append(rule);return {'valid':2,'reason':'X','transfer':{}}
        for rule in ({'a':1},{'a':2}):cache.evaluate(rows,rule,cache.window_digest(rows,{}),evaluate)
        self.assertEqual(len(calls),2)
    def test_empty_and_bounded_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'memo';memo=m.ForwardMemo('a'*40)
            self.assertIsNone(memo.write(path)['receipt']);self.assertFalse(path.exists())
            for i in range(m.MAX_ENTRIES+3):
                memo.evaluate([],{'i':i},'x',lambda *args:{'valid':0,'reason':'X','transfer':{}})
            r=memo.write(path)
            self.assertLessEqual(r['receipt']['entries'],m.MAX_ENTRIES)
            self.assertLessEqual(path.stat().st_size,m.MAX_PACKED)
            self.assertEqual(r['not_cached_budget'],3)

if __name__=='__main__':unittest.main()
