from collections import Counter
import copy
import unittest
from radar.ledger import digest
from research_v4 import v18_adaptive as a, v18_strategy_coverage as c, v18_strategy_forward as f
from research_v4.v18_replay_summary import ReplaySummary


class Once:
    def __init__(self,rows):self.rows=rows;self.calls=0
    def __iter__(self):
        self.calls+=1
        if self.calls!=1:raise AssertionError('history iterated twice')
        return iter(self.rows)


def record(rule_id,stamp,previous=None):
    row={'id':digest([f.VERSION,rule_id,previous]) if previous else digest([f.VERSION,rule_id]),
         'rule_id':rule_id,'rule':{'market':'CRYPTO','terms':[['x',True]]},
         'registered_ms':stamp,'end':stamp+5}
    if previous:row['previous_epoch']=previous
    return row


def batch(stamp,**kw):
    return {'schema':a.VERSION,'observed_ms':stamp,'cursor':stamp,'observations':[],
            'settlements':[],'attempts':[],'locks':[],'decisions':[],'shadows':[],**kw}


def scan(new,rank,receipts):
    return {'version':c.VERSION,'market':'CRYPTO','new_features':new,
            'frontier':{**c.empty()['frontier'],'1':rank},'receipts':receipts}


class SummaryTests(unittest.TestCase):
    def test_exact_parity_one_pass(self):
        day=a.DAY
        r=record('r',1);next_r=record('r',day+2,r['id'])
        pending={'size':1,'rank':0,'status':'BLOCKED_EVIDENCE','population':'p','dataset':'d'}
        rows=[batch(1,strategy_scan=[scan(['x'],1,[pending])],strategy_forward_new=[r],
                   v8_recovery=[{'id':'expired','status':'SOURCE_FAILED'},{'id':'done','status':'COMPLETE_MARK_ONLY'}]),
              batch(day+1,strategy_forward_decisions=[{'id':r['id'],'rule_id':'r','status':'INSUFFICIENT_FORWARD_EVIDENCE'}],
                   strategy_scan=[scan(['y'],2,[{**pending,'status':'EVALUATED'}])],
                   v8_recovery=[{'id':'retry','status':'SOURCE_FAILED'},{'id':'done','status':'SOURCE_FAILED'}],
                   source={'CRYPTO':{'cohort':a.source.COHORT}},asset_scan=[1]),
              batch(day+2,strategy_forward_new=[next_r],asset_forward_new=[1,2],
                   attempts=[{'rule_id':'x'}],v8_recovery=[{'id':'retry','status':'SOURCE_FAILED'}])]
        original=copy.deepcopy(rows);history=Once(rows)
        state,summary=a.materialize_research(history)
        self.assertEqual(history.calls,1)
        self.assertEqual(state,a.restore(rows))
        self.assertEqual(summary.coverage,c.restore(rows))
        self.assertEqual(summary.forward,f.restore(rows))
        self.assertEqual(f.active_keys((),restored=summary.forward),f.active_keys(rows))
        self.assertEqual(f.active_rule_ids((),restored=summary.forward),f.active_rule_ids(rows))
        self.assertEqual(c.planned_keys((),states=summary.coverage),c.planned_keys(rows))
        self.assertEqual(summary.attempts,1);self.assertEqual(summary.asset_scans,1)
        self.assertEqual(summary.asset_registrations,2);self.assertTrue(summary.cohort_seen)
        for t in (0,day+1,2*day+1,2*day+2,3*day):
            expected={r['id'] for b in rows for r in b.get('v8_recovery',[])
                      if r['status']=='COMPLETE_MARK_ONLY' or t-b['observed_ms']<day}
            self.assertEqual(summary.known_v8(t,day),expected)
        new=[{'status':'NEW'}]
        self.assertEqual(summary.v8_totals(new),dict(Counter(r['status'] for b in rows for r in b.get('v8_recovery',[]))|Counter()) | {'NEW':1})
        self.assertEqual(rows,original)

    def test_invalid_prior_not_silently_accepted(self):
        r=record('r',1)
        for rows in ([batch(1,strategy_forward_new=[r]),batch(2,strategy_forward_new=[r])],
                     [batch(1,strategy_scan=[scan(['x'],1,[])]),batch(2,strategy_scan=[scan(['x'],2,[])])]):
            with self.assertRaises(ValueError):a.materialize_research(Once(rows))

    def test_empty(self):
        state,summary=a.materialize_research(Once([]))
        self.assertEqual(state,a.restore([]));self.assertEqual(summary.batches,0)
        self.assertEqual(summary.forward,({},{}));self.assertEqual(summary.known_v8(1,a.DAY),set())


if __name__=='__main__':unittest.main()
