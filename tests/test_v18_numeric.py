import importlib.util
import unittest

EXT=all(importlib.util.find_spec(n) for n in ("numpy","pandas"))

@unittest.skipUnless(EXT,"requires V18 numeric dependencies")
class NumericTransforms(unittest.TestCase):
    def frame(self,n=180):
        import pandas as pd
        return pd.DataFrame([{"open":100+i*.1,"high":101+i*.1,"low":99+i*.1,
            "close":100.2+i*.1,"volume":1000+i*3} for i in range(n)])

    def test_full_family_grid_and_cost_proxy_label(self):
        from research_v4.v18_numeric import catalog
        specs=catalog("15m")
        families={x["family"] for x in specs}
        self.assertEqual(len(families),15)
        self.assertTrue(any(x["family"]=="rolling_vwap_distance" and
            x["rolling_vwap_is_observable_cost_proxy"] and not x["average_cost_claim"] for x in specs))

    def test_future_rows_never_change_past_transforms(self):
        from research_v4.v18_numeric import catalog,signal
        short=self.frame(120);long=self.frame(180)
        for spec in catalog("15m"):
            a,ok_a=signal(short,spec,{})
            b,ok_b=signal(long,spec,{})
            self.assertEqual(a.tolist(),b.iloc[:120].tolist(),spec)
            self.assertEqual(ok_a.tolist(),ok_b[:120].tolist(),spec)

    def test_missing_history_is_unknown_not_false_evidence(self):
        from research_v4.v18_numeric import signal
        spec={"kind":"numeric","family":"robust_price_z","window":50,
              "operator":"above","threshold":1.5}
        selected,valid=signal(self.frame(20),spec,{})
        self.assertFalse(valid.any())
        self.assertFalse(selected.any())

    def test_percent_change_zscore_and_vwap_are_distinct(self):
        from research_v4.v18_numeric import values
        f=self.frame();cache={}
        specs=[{"family":"return_pct","window":8},
               {"family":"price_z","window":20},
               {"family":"rolling_vwap_distance","window":20}]
        series=[values(f,s,cache) for s in specs]
        self.assertEqual(len(cache),3)
        self.assertFalse(series[0].equals(series[1]))
        self.assertFalse(series[1].equals(series[2]))

if __name__=="__main__":unittest.main()
