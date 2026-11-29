import unittest
from research_v4 import v18_asset_forward as f, v18_asset_coverage as c
from radar.ledger import digest

class AssetForward(unittest.TestCase):
    def test_positive_thin_evidence_frozen_exact_venue(self):
        rows=[{"id":str(i),"anchor":i,"symbol":"ABC","venue":"yahoo","features":{"a":bool(i%2)},
               "outcome":{"entry":i*5,"end":i*5+4,"bars_sha":str(i),"gross_pct":2.}} for i in range(6)]
        scan=c.scan("US",rows,{},100,.1)
        self.assertTrue(scan["forward_proposals"])
        self.assertTrue(all(x["status"]=="BLOCKED_EVIDENCE" for x in scan["receipts"]))
        new,decisions,active=f.run([], [scan], {}, {},100,{"US":.1})
        self.assertEqual(len(new),len(active));self.assertFalse(decisions)
        rule=new[0]["rule"];stored=[{"asset_forward_new":new}]
        row={"id":"right","kind":"FIRST_SEEN","market":"US","symbol":"ABC","venue":"yahoo","seen":101,"features":dict(rule["terms"])}
        o={"status":"COMPLETE_MARK_ONLY","entry":102,"end":103,"gross_pct":2}
        obs={"right":row,"old":{**row,"seen":99},"other":{**row,"venue":"another"},"historic":{**row,"kind":"HISTORICAL_DISCOVERY"}}
        new2,_,active2=f.run(stored,[scan],obs,{k:o for k in obs},200,{"US":.1})
        self.assertFalse(new2)
        self.assertTrue(all(x["stats"]["windows"]==1 for x in active2))
        self.assertFalse(any(x["trade_authorized"] for x in active2))
    def test_registry_has_no_six_term_ceiling(self):
        keys={f"f{i}":True for i in range(10)}
        rows=[{"id":"x","anchor":1,"symbol":"ABC","features":keys,"outcome":{"entry":1,"end":2,"bars_sha":"x","gross_pct":1}}]
        scan=c.scan("US",rows,{},1,.1)
        self.assertIn("7",scan["frontier"]);self.assertIn("8",scan["frontier"])
        self.assertEqual(int(scan["registered_all_subset_sizes"]),sum(c.count(10,k) for k in range(1,11)))
        states=c.restore([{"observed_ms":1,"asset_scan":[scan]}])
        self.assertEqual(states["US","ABC"]["frontier"]["7"],1)
