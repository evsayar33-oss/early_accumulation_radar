import itertools
import unittest
from research_v4 import v18_adaptive as a, v18_strategy_coverage as c, v18_strategy_forward as f
from radar.ledger import digest

DAY=a.DAY
def row(i,symbol,flag,hit,market="CRYPTO",seen=None,kind="HISTORICAL_DISCOVERY"):
    anchor=DAY*(i+1)
    seen=anchor if seen is None else seen
    return {"id":str(i)+":"+symbol,"symbol":symbol,"market":market,"venue":"okx",
            "kind":kind,"anchor":anchor,"seen":seen,"liquidity":"MID","prior_move_pct":1.,
            "features":{"volume_high":flag},"outcome":{"label":"UP" if hit else "NONE",
            "gross_pct":15. if hit else 0.,"status":"COMPLETE_MARK_ONLY",
            "entry":seen+1,"end":seen+3600000,"bars_sha":str(i)+":"+symbol}}

class StrategyScope(unittest.TestCase):
    def test_exact_catalog_no_symbol_and_no_duplicate_market_test(self):
        rows=[row(0,"AAA",False,True),row(1,"BBB",False,True),
              row(2,"CCC",True,False),row(3,"DDD",True,False)]
        attempts={}
        def record(lane,r,scoped,data):
            return {"rule_id":a.rule_id(r),"rule":r,"lane":lane,"dataset":data,"stats":a.evaluate(scoped,r)}
        # An already tested adaptive rule is the very same strategy ID.
        r=c.plan("CRYPTO",["volume_high"],1,0)
        attempts[a.rule_id(r)]=record("explore",r,rows,c.fingerprint(rows))
        rec,new=c.scan("CRYPTO",rows,{},10,{},attempts,rows_for_rule=a.rows_for_rule,rule_id=a.rule_id,record_attempt=record)
        self.assertEqual(rec["population_symbols"],4)
        self.assertNotIn(a.rule_id(r),{x["rule_id"] for x in new})
        self.assertEqual(set(r),{"market","direction","terms","operator"})
        self.assertTrue(all("symbol" not in x["rule"] for x in new))
        s=c.restore([{"observed_ms":10,"strategy_scan":[rec],"asset_scan":[{"ignored":True}]}])
        self.assertEqual(set(s),{"CRYPTO"})
        rec2,new2=c.scan("CRYPTO",rows,s,20,{},attempts,rows_for_rule=a.rows_for_rule,rule_id=a.rule_id,record_attempt=record)
        self.assertTrue(all(not x["retry"] for x in rec2["receipts"]))
        self.assertFalse({x["rule_id"] for x in new}&{x["rule_id"] for x in new2})
        self.assertEqual(c.plan("CRYPTO",["volume_high","quiet"],1,0),r)

    def test_deep_catalog_registers_all_observed_subset_sizes(self):
        keys=[f"k{i}" for i in range(9)]
        n=len(keys)
        self.assertEqual(sum(c.count(n,k) for k in range(1,n+1)),4*(3**n-1-n))
        self.assertEqual({c.subset(n,3,r) for r in range(c.count(n,3)//32)},set(itertools.combinations(range(n),3)))
        self.assertEqual(len(c.plan("US",keys,9,c.count(n,9)-1)["terms"]),9)
        self.assertIn((7,0),list(c.new_ranks(c.empty(),keys)))

    def test_thin_forward_requires_early_detection_on_multiple_assets(self):
        r=a.rule("CRYPTO","UP",[("volume_high",False)])
        rows=[row(0,"AAA",False,True),row(1,"BBB",False,True),row(2,"CCC",True,False),row(3,"DDD",True,False)]
        stats=a.evaluate(rows,r)
        self.assertEqual(stats["reason"],"INSUFFICIENT_EVIDENCE")
        self.assertTrue(f.qualifies(stats))
        self.assertFalse(f.qualifies(a.evaluate([{**x,"symbol":"AAA"} for x in rows],r)))
        self.assertFalse(f.qualifies(a.evaluate([{**x,"prior_move_pct":8.} for x in rows],r)))
        attempt={"rule_id":a.rule_id(r),"rule":r,"stats":stats,"dataset":c.fingerprint(rows),"cohort":"test"}
        t=10*DAY
        new,done,active=f.run([], [attempt], {}, {}, {},t,evaluate=a.evaluate,rows_for_rule=a.rows_for_rule,
                              validate=lambda *args,**kwargs: self.fail("no early independent validation"),n_trials=1)
        self.assertEqual(len(new),1);self.assertEqual(len(active),1);self.assertFalse(done)
        before=row(4,"OLD",False,True,seen=t,kind="FIRST_SEEN")
        after1=row(5,"AAA",False,True,seen=t+1,kind="FIRST_SEEN")
        after2={**row(6,"BBB",False,True,seen=t+2,kind="FIRST_SEEN"),"venue":"binance"}
        historic=row(7,"HIST",False,True,seen=t+3)
        other=row(8,"FOREIGN",False,True,market="US",seen=t+4,kind="FIRST_SEEN")
        inputs=[before,after1,after2,historic,other]
        obs={x["id"]:x for x in inputs};out={x["id"]:x["outcome"] for x in inputs}
        received=[{"strategy_forward_new":new}]
        fresh,done,active2=f.run(received,[attempt],{},obs,out,t+2*DAY,evaluate=a.evaluate,rows_for_rule=a.rows_for_rule,
                                validate=lambda *args,**kwargs:self.fail("no early validation"),n_trials=1)
        self.assertFalse(fresh);self.assertFalse(done)
        self.assertEqual(active2[0]["stats"]["transfer"]["population_symbols"],2)
        self.assertEqual(active2[0]["eligible_population"],2)
        self.assertFalse(active2[0]["paper_approved"])

    def test_crypto_majority_includes_missed_symbols_and_deduplicates_venues(self):
        r=a.rule("CRYPTO","UP",[("volume_high",True)])
        rows=[]
        for i in range(6):
            symbol=f"S{i}"
            rows.extend([row(i*2,symbol,i<3,True),row(i*2+1,symbol,False,False)])
        result=a.evaluate(rows,r)["transfer"]["market_breadth"]
        self.assertEqual(result["evaluable_symbols"],6)
        self.assertEqual(result["positive_symbols"],3)
        self.assertEqual(result["status"],"MARKET_MAJORITY_NOT_DEMONSTRATED")
        rows[6]["features"]["volume_high"]=True
        extra={**rows[0],"id":"duplicate-venue","venue":"other"}
        result=a.evaluate(rows+[extra],r)["transfer"]["market_breadth"]
        self.assertEqual(result["positive_symbols"],4)
        self.assertEqual(result["status"],"MARKET_MAJORITY_POSITIVE")
        self.assertTrue(f.breadth_passes(a.evaluate(rows,r)))

    def test_breadth_insufficient_is_not_a_positive_or_failure(self):
        r=a.rule("CRYPTO","UP",[("volume_high",True)])
        rows=[row(0,"AAA",True,True),row(1,"AAA",False,False)]
        stats=a.evaluate(rows,r)
        self.assertEqual(stats["transfer"]["market_breadth"]["status"],"INSUFFICIENT_MARKET_BREADTH")
        self.assertFalse(f.breadth_passes(stats))
        attempt={"rule_id":a.rule_id(r),"rule":r,"stats":stats,"dataset":c.fingerprint(rows)}
        new,done,active=f.run([], [attempt], {}, {}, {},10*DAY,evaluate=a.evaluate,rows_for_rule=a.rows_for_rule,
                              validate=lambda *args,**kwargs: self.fail("no early validation"),n_trials=1)
        self.assertEqual(new[0]["market_breadth_policy"],f.MARKET_BREADTH_POLICY)
        self.assertFalse(new[0]["historically_qualified"])
        self.assertEqual(len(active),1)
        self.assertFalse(done)

    def test_negative_memory_prevents_exact_historical_retest_but_preserves_forward(self):
        from research_v4.v18_negative_memory import retired
        rows=[row(0,"AAA",False,True),row(1,"BBB",True,False)]
        r=c.plan("CRYPTO",["volume_high"],1,0)
        rid=a.rule_id(r)
        negative={"rule_id":rid,"rule":r,"dataset":"earlier-dataset",
                  "stats":{"reason":"FALSE_ALARMS","valid":250,"rows":250}}
        self.assertTrue(retired(negative))
        self.assertFalse(retired({**negative,"stats":{"reason":"INSUFFICIENT_EVIDENCE","valid":250}}))
        self.assertFalse(retired({**negative,"stats":{"reason":"FALSE_ALARMS","valid":0}}))
        attempts={rid:negative}
        def record(lane,rule,scoped,data):
            self.assertNotEqual(a.rule_id(rule),rid)
            return {"rule_id":a.rule_id(rule),"rule":rule,"lane":lane,"dataset":data,"stats":a.evaluate(scoped,rule)}
        rec,new=c.scan("CRYPTO",rows,{},10,{},attempts,rows_for_rule=a.rows_for_rule,rule_id=a.rule_id,record_attempt=record)
        receipt=next(x for x in rec["receipts"] if x["id"]==rid)
        self.assertEqual(receipt["status"],"RETIRED_NEGATIVE")
        self.assertFalse(receipt["fresh_test"])
        self.assertEqual(receipt["dataset"],"earlier-dataset")
        self.assertNotIn(rid,{x["rule_id"] for x in new})
        template={**negative,"dataset":"template","stats":{}}
        new,done,active=f.run([], [negative,template], {}, {}, {},10*DAY,evaluate=a.evaluate,rows_for_rule=a.rows_for_rule,
                              validate=lambda *args,**kwargs: self.fail("no early validation"),n_trials=1)
        self.assertEqual(len(new),1)
        self.assertEqual(new[0]["discovery_dataset"],"earlier-dataset")
        self.assertFalse(done)
        self.assertEqual(len(active),1)
        # Already registered trials retain their original contract.
        again,done,active=f.run([{"strategy_forward_new":new}], [negative], {}, {}, {},11*DAY,
                                evaluate=a.evaluate,rows_for_rule=a.rows_for_rule,
                                validate=lambda *args,**kwargs: self.fail("no early validation"),n_trials=1)
        self.assertFalse(again)
        self.assertFalse(done)
        self.assertEqual(len(active),1)

    def test_negative_history_does_not_close_thin_forward_or_block_renewal(self):
        r=a.rule("CRYPTO","UP",[("volume_high",True)])
        negative={"rule_id":a.rule_id(r),"rule":r,"dataset":"measured",
                  "stats":{"reason":"FALSE_ALARMS","valid":250,"rows":250}}
        start=10*DAY
        kwargs=dict(evaluate=a.evaluate,rows_for_rule=a.rows_for_rule,
                    validate=lambda *args,**kwargs: self.fail("insufficient evidence is not a verdict"),n_trials=1)
        new,_,_=f.run([], [negative], {}, {},{},start,**kwargs)
        old=[{"strategy_forward_new":new}]
        fresh,done,active=f.run(old,[negative],{}, {},{},start+DAY,**kwargs)
        self.assertFalse(fresh)
        self.assertFalse(done)
        self.assertEqual(len(active),1)
        expiry=start+(f.MAX_DAYS+f.GRACE_DAYS)*DAY
        _,done,_=f.run(old,[negative],{}, {},{},expiry,**kwargs)
        self.assertEqual(done[0]["status"],"INSUFFICIENT_FORWARD_EVIDENCE")
        again,_,_=f.run(old+[{"strategy_forward_decisions":done}],[negative],{}, {},{},expiry+1,**kwargs)
        self.assertEqual(again[0]["previous_epoch"],new[0]["id"])
        terminal={**done[0],"status":"STRATEGY_FORWARD_NOT_REPLICATED"}
        self.assertEqual(f.run(old+[{"strategy_forward_decisions":[terminal]}],[negative],{}, {},{},expiry+1,**kwargs),([],[],[]))

    def test_window_reuse_preserves_population_and_stats(self):
        start=10*DAY
        rules=[a.rule("CRYPTO","UP",[("volume_high",v)]) for v in (True,False)]
        offered=[{"rule_id":a.rule_id(r),"rule":r,"dataset":"planned","stats":{}} for r in rules]
        x=row(20,"AAA",True,True,seen=start+1,kind="FIRST_SEEN")
        obs={x["id"]:x};out={x["id"]:x["outcome"]}
        kwargs=dict(evaluate=a.evaluate,rows_for_rule=a.rows_for_rule,
                    validate=lambda *args,**kwargs: self.fail("no early validation"),n_trials=1)
        new,done,active=f.run([],offered,{},obs,out,start,**kwargs)
        self.assertEqual(len(new),2)
        self.assertFalse(done)
        self.assertEqual([z["eligible_population"] for z in active],[1,1])
        for z,r in zip(active,rules):
            self.assertEqual(z["stats"],a.evaluate([x],r))

    def test_forward_memo_exact_active_parity_and_mature_recompute(self):
        from research_v4.v18_forward_memo import ForwardMemo
        start=10*DAY
        r=a.rule("CRYPTO","UP",[("volume_high",True)])
        offered=[{"rule_id":a.rule_id(r),"rule":r,"dataset":"planned","stats":{}}]
        kwargs=dict(evaluate=a.evaluate,rows_for_rule=a.rows_for_rule,
                    validate=lambda *args,**kwargs: self.fail("no sufficient evidence"),n_trials=1)
        new,_,_=f.run([],offered,{}, {},{},start,**kwargs)
        old=[{"strategy_forward_new":new}]
        x=row(20,"AAA",True,True,seen=start+1,kind="FIRST_SEEN")
        obs={x["id"]:x};out={x["id"]:x["outcome"]}
        expected=f.run(old,[],{},obs,out,start+2,**kwargs)
        calls=[]
        def counted(rows,rule):
            calls.append(rule);return a.evaluate(rows,rule)
        memo=ForwardMemo('a'*40)
        options={**kwargs,"evaluate":counted,"memo":memo}
        self.assertEqual(f.run(old,[],{},obs,out,start+2,**options),expected)
        self.assertEqual(f.run(old,[],{},obs,out,start+2,**options),expected)
        self.assertEqual(len(calls),1)
        self.assertEqual(memo.hits,1)
        later=start+f.MIN_DAYS*DAY
        self.assertEqual(f.run(old,[],{},obs,out,later,**options),f.run(old,[],{},obs,out,later,**kwargs))
        self.assertEqual(len(calls),2)
