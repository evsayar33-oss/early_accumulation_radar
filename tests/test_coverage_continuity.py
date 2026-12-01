import unittest
from research_v4 import v18_strategy_coverage as c,v18_strategy_forward as f
from radar.ledger import digest
class Continuity(unittest.TestCase):
    def test_undefined_catalog_is_debt(self):
        rec,new=c.scan("CRYPTO",[],{},1,{"missing":{"family":"flow"}},{},rows_for_rule=lambda *a:[],rule_id=digest,record_attempt=lambda *a:self.fail("fabricated attempt"))
        self.assertEqual(rec["new_features"],["missing"])
        self.assertGreater(rec["blocked_ranks"],0)
        self.assertEqual(new,[])
    def test_thin_rule_rolls_to_new_untouched_epoch(self):
        rule={"market":"CRYPTO","direction":"UP","operator":"all","terms":[["a",True]]}
        a={"rule_id":digest(rule),"rule":rule,"dataset":"empty","stats":{}}
        kwargs=dict(evaluate=lambda *a:{"valid":0,"reason":"INSUFFICIENT_EVIDENCE"}, rows_for_rule=lambda *a:[],
                    validate=lambda *a,**k:self.fail("unavailable evidence passed"),n_trials=1)
        first,_,_=f.run([], [a], {}, {}, {}, 1, **kwargs)
        self.assertEqual(len(first),1)
        b={"strategy_forward_new":first,"strategy_forward_decisions":[]}
        _,done,_=f.run([b],[],{}, {},{},1+(f.MAX_DAYS+f.GRACE_DAYS)*f.DAY,**kwargs)
        self.assertEqual(done[0]["status"],"INSUFFICIENT_FORWARD_EVIDENCE")
        old=[b,{"strategy_forward_decisions":done}]
        new,_,_=f.run(old,[],{}, {},{},2+(f.MAX_DAYS+f.GRACE_DAYS)*f.DAY,**kwargs)
        self.assertEqual(new[0]["previous_epoch"],first[0]["id"])
        self.assertNotEqual(new[0]["id"],first[0]["id"])
        f.restore(old+[{"strategy_forward_new":new}])
