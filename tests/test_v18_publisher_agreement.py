import unittest
from datetime import datetime,timezone
from research_v4 import v18_publisher_agreement as p, v18_adaptive as a
SEEN=int(datetime(2026,12,14,12,tzinfo=timezone.utc).timestamp()*1000)
def candidate(provider,value,day="2026-12-11"):
    return {"symbol":"IBIT","provider":provider,"flow_asof":day,"status":"OBSERVED",
            "stale":False,"provenance":{"units":"USD"},"daily_flow_usd":value}
def doc(*rows):
    return {"continuity":{"assets":{"IBIT":{"candidates":list(rows)}}}}
class PublisherAgreementTests(unittest.TestCase):
    def test_exact_paired_context_only_crypto_firstseen(self):
        pair=p.context(doc(candidate(p.AGG,10),candidate(p.ISSUER,11)),SEEN)
        macro={"seen":SEEN,"source_commit":"a"*40,"publisher_agreement":pair}
        flags=a.firstseen_flags({},macro,"CRYPTO",SEEN)
        self.assertTrue(flags["publisher_v1_IBIT_agree_inflow"])
        self.assertFalse(flags["publisher_v1_IBIT_conflict"])
        self.assertFalse(pair["IBIT"]["independent_upstream_proven"])
        self.assertEqual(a.firstseen_flags({},macro,"US",SEEN),{})
        self.assertEqual(p.flags({**macro,"source_commit":None},SEEN),{})
        self.assertEqual(p.flags(macro,SEEN+8*p.DAY),{})
        rule=a.rule("CRYPTO","UP",[("publisher_v1_IBIT_agree_inflow",True)])
        row={"kind":"FIRST_SEEN","features":flags}
        self.assertEqual(a.rows_for_rule([row,{**row,"kind":"HISTORICAL_DISCOVERY"}],rule),[row])
    def test_conflict_zero_unknown_and_duplicate(self):
        x=candidate(p.AGG,-40);y=candidate(p.ISSUER,116)
        pair=p.context(doc(x,y),SEEN)
        flags=p.flags({"seen":SEEN,"source_commit":"b"*40,"publisher_agreement":pair},SEEN)
        self.assertTrue(flags["publisher_v1_IBIT_conflict"])
        self.assertFalse(flags["publisher_v1_IBIT_agree_outflow"])
        self.assertFalse(p.context(doc(x,y,y),SEEN))
        self.assertFalse(p.context(doc(x,{**y,"flow_asof":"2026-12-10"}),SEEN))
        self.assertFalse(p.context(doc(x),SEEN))
        zero=p.context(doc(candidate(p.AGG,0),candidate(p.ISSUER,0)),SEEN)
        z=p.flags({"seen":SEEN,"source_commit":"a"*40,"publisher_agreement":zero},SEEN)
        self.assertTrue(z["publisher_v1_IBIT_observed"])
        self.assertFalse(z["publisher_v1_IBIT_conflict"])
    def test_null_or_malformed_optional_context_never_blocks_legacy(self):
        for d in ({"continuity":None},{"continuity":{"assets":None}},
                  {"continuity":{"assets":{"IBIT":None}}},
                  {"continuity":{"assets":{"IBIT":{"candidates":None}}}}):
            self.assertEqual(p.context(d,SEEN),{})
        self.assertEqual(p.flags({"seen":SEEN,"source_commit":"a"*40,"publisher_agreement":None},SEEN),{})
    def test_marketwide_catalogue_unique_and_legacy_ids_unchanged(self):
        plans=list(p.plans("cohort",make_rule=a.rule,rule_id=a.rule_id))
        self.assertEqual(len(plans),32)
        self.assertEqual(len({x["rule_id"] for x in plans}),32)
        self.assertTrue(all(x["rule"]["market"]=="CRYPTO" and "symbol" not in x["rule"] for x in plans))
