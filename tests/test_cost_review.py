import unittest
from research_v4.cost_review import classify


class CostReviewTest(unittest.TestCase):
    def test_base_lead_survives_stress_but_not_delayed_or_concentration_failure(self):
        rows=[[{"net":.1,"delayed":.05,"double_cost":-.02}]]*3
        self.assertEqual(classify(rows,adequate=True),
                         ("BASE_COST_RESEARCH_LEAD_NOT_VERIFIED","COST_SENSITIVE"))
        self.assertEqual(classify(rows,adequate=True,concentration_ok=False)[0],
                         "FAILED_BASE_OR_NONCOST_ROBUSTNESS")
        rows[0]=[{"net":.1,"delayed":0,"double_cost":.02}]
        self.assertEqual(classify(rows,adequate=True)[0],"FAILED_BASE_OR_NONCOST_ROBUSTNESS")

    def test_insufficient_evidence_is_not_failure(self):
        self.assertEqual(classify([[],[],[]],adequate=False),("INSUFFICIENT_EVENTS","INSUFFICIENT_EVIDENCE"))
