import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from research_v4.v13_baseline_shadow import advance, variants

T=datetime(2026,12,13,16,tzinfo=timezone.utc)
ID=("INPUT",12)
SRC={"native":"frozen"}


class BaselineShadow(unittest.TestCase):
    def test_matched_net_uses_frozen_cost_and_does_not_mutate(self):
        rows=[{"id":"a","net_pct":.35,"stressed_pct":.15},
              {"id":"b","net_pct":.6,"stressed_pct":.4}]
        evaluator=lambda v,**_: [x["stressed_pct"] for x in v]
        a,b=variants(rows,{"a":.4,"b":.8},evaluator,"stressed_pct")
        self.assertEqual(a,[.35,.6])
        self.assertAlmostEqual(b[0],-.05)
        self.assertAlmostEqual(b[1],-.2)
        self.assertEqual(rows[0]["stressed_pct"],.15)

    def test_base_positive_stress_fails_still_locks_and_uses_future_only(self):
        calls=[]
        evidence=[]
        def eval_(start=None,end=None):
            calls.append((start,end))
            return {"pass":True},{"pass":False},lambda x:x["pass"]
        def append(path,new,clock):evidence.extend(new)
        with patch("research_v4.v13_baseline_shadow.read_verify",side_effect=lambda _:list(evidence)),              patch("research_v4.v13_baseline_shadow.append_sealed",side_effect=append):
            r=advance(None,T,30,3,SRC,{ID:eval_},set(),method_sha="p")
            self.assertEqual(r["new_registrations"],1)
            self.assertEqual(r["completed_total"],0)
            self.assertEqual(calls,[(None,None)])
            self.assertEqual(evidence[0]["start_utc"],"2026-12-14T00:00:00+00:00")
            self.assertFalse(evidence[0]["discovery_2x_diagnostic"]["pass"])
            r=advance(None,T+timedelta(days=34),30,3,SRC,{ID:eval_},set(),method_sha="p")
            self.assertEqual(r["new_registrations"],0)
            self.assertEqual(r["completed_total"],1)
            self.assertEqual(calls[-1],("2026-12-14T00:00:00+00:00","2027-01-13T00:00:00+00:00"))
            self.assertEqual(evidence[-1]["status"],"BASE_1X_FORWARD_REPLICATED_RESEARCH_ONLY")
            self.assertFalse(evidence[-1]["trade_authorized"])

    def test_do_not_duplicate_native_lock_or_use_stale_source(self):
        positive=lambda *a:({"pass":True},{"pass":False},lambda x:x["pass"])
        with patch("research_v4.v13_baseline_shadow.read_verify",return_value=[]), \
             patch("research_v4.v13_baseline_shadow.append_sealed") as write:
            r=advance(None,T,30,3,SRC,{ID:positive},{ID},method_sha="p")
            self.assertEqual(r["new_registrations"],0)
            r=advance(None,T,30,3,SRC,{ID:positive},set(),method_sha="p",allow_new=False)
            self.assertEqual(r["new_registrations"],0)
            write.assert_not_called()


if __name__=="__main__":
    unittest.main()
