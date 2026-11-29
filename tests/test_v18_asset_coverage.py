import itertools
import unittest
from research_v4 import v18_asset_coverage as a

class AssetCoverage(unittest.TestCase):
    def test_colex_rank_never_remaps_when_catalog_grows(self):
        for k in a.SIZES:
            n=8
            old=[a.subset(n,k,i) for i in range(__import__('math').comb(n,k))]
            self.assertEqual(set(old),set(itertools.combinations(range(n),k)))
            self.assertEqual(old,[a.subset(n+3,k,i) for i in range(len(old))])
        features=["a","b","c","d"]
        for k in (1,2,3,4):
            specs=[a.plan("US","ABC",features,k,i) for i in range(a.count(len(features),k))]
            from radar.ledger import digest
            self.assertEqual(len({digest(s) for s in specs}),len(specs))

    def test_blocked_receipts_are_not_evaluations_and_recover_on_new_inputs(self):
        def row(i):
            return {"id":str(i),"anchor":i,"symbol":"ABC","features":{"a":True,"b":False,"c":True},
                    "outcome":{"entry":i*5,"end":i*5+4,"bars_sha":str(i),"gross_pct":2.}}
        rows=[row(i) for i in range(5)]
        first=a.scan("US",rows,{},10,.2)
        self.assertTrue(first["receipts"])
        self.assertTrue(all(r["status"]=="BLOCKED_EVIDENCE" for r in first["receipts"]))
        states=a.restore([{"observed_ms":10,"asset_scan":[first]}])
        same=a.scan("US",rows,states,20,.2)
        self.assertFalse(any(r["retry"] for r in same["receipts"]))
        next_rows=rows+[row(i) for i in range(5,50)]
        next_scan=a.scan("US",next_rows,states,30,.2)
        self.assertTrue(any(r["retry"] and r["status"]=="EVALUATED_DESCRIPTIVE" for r in next_scan["receipts"]))
        self.assertFalse(next_scan["paper_approved"])
        self.assertEqual(next_scan["frontier"]["1"],first["frontier"]["1"]+2)

    def test_unknown_is_not_neutral_and_symbols_never_mix(self):
        rows=[{"id":"x","anchor":1,"symbol":"ABC","features":{"a":True},
               "outcome":{"entry":1,"end":2,"bars_sha":"s","gross_pct":2.}}]
        status,s=a.evaluate(rows,{"terms":[["missing",True]],"direction":"UP","operator":"all"},.2)
        self.assertEqual(status,"BLOCKED_EVIDENCE")
        self.assertEqual(s["valid"],0)

    def test_overlapping_windows_cannot_manufacture_evidence(self):
        rows=[{"id":str(i),"features":{"a":True},
               "outcome":{"entry":i,"end":i+10,"gross_pct":2.}} for i in range(50)]
        status,s=a.evaluate(rows,{"terms":[["a",True]],"direction":"UP","operator":"all"},.2)
        self.assertEqual(status,"BLOCKED_EVIDENCE")
        self.assertEqual(s["valid"],5)

    def test_changed_features_can_resolve_debt_without_new_outcomes(self):
        rows=[{"id":str(i),"anchor":i,"symbol":"ABC","features":{"a":True},
               "outcome":{"entry":i*5,"end":i*5+4,"bars_sha":str(i),"gross_pct":2.}} for i in range(30)]
        for x in rows[5:]:x["features"]={}
        first=a.scan("US",rows,{},10,.2)
        states=a.restore([{"observed_ms":10,"asset_scan":[first]}])
        for x in rows[5:]:x["features"]={"a":True}
        second=a.scan("US",rows,states,20,.2)
        self.assertTrue(any(r["retry"] and r["status"]=="EVALUATED_DESCRIPTIVE" for r in second["receipts"]))
