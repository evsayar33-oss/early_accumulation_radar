import tempfile
from types import ModuleType
from unittest.mock import patch
import unittest
from pathlib import Path

from research_v4 import v18_adaptive as adaptive, v18_flow_synthesis as flow, v18_numeric as numeric, v18_strategy_forward as forward


class TestFlowSynthesis(unittest.TestCase):
    def specs(self):
        return {market: {
            f"n_vwap_{spec['operator']}": spec for spec in numeric.catalog("15m" if market == "CRYPTO" else "1d")
            if spec["family"] == "rolling_vwap_distance" and spec["window"] == 20
            and abs(spec["threshold"]) == .02} for market in adaptive.MARKETS}

    def test_signed_context_distinguishes_zero_unknown_and_future(self):
        ms = 100
        macro = {"status": "DATED_CONTEXT", "seen": ms, "flags": {"macro_IBIT_inflow": False},
                 "provenance": {symbol: {"flow_net_usd_m": amount} for symbol, amount in
                                {"IBIT": -20, "IWM": 0, "SGOV": float("nan")}.items()}}
        flags = adaptive.firstseen_flags({}, macro, "CRYPTO", ms)
        self.assertIs(flags["macro_IBIT_inflow"], False)
        self.assertIs(flags["flow_v1_IBIT_negative"], True)
        self.assertIs(flags["flow_v1_IWM_observed"], True)
        self.assertIs(flags["flow_v1_IWM_negative"], False)
        self.assertIs(flags["flow_v1_IWM_positive"], False)
        self.assertNotIn("flow_v1_SGOV_observed", flags)
        self.assertEqual(adaptive.firstseen_flags({}, macro, "CRYPTO", ms-1), {})
        self.assertEqual(flow.flags(macro, ms+8*86400000), {})

    def test_three_arms_have_same_observed_firstseen_population(self):
        plans = flow.plans("CRYPTO", self.specs()["CRYPTO"], "exact_cohort",
                           make_rule=adaptive.rule, rule_id=adaptive.rule_id)
        arms = {p["arm"]: p["rule"] for p in plans
                if p["setup"] == "compression_vwap20" and p["rule"]["direction"] == "UP"}
        amounts = (2, -2, 0, None)
        rows = []
        for i, qty in enumerate(amounts):
            flags = {"compression_release_up": True, "n_vwap_above": True}
            flags.update(flow.flags({"status": "DATED_CONTEXT", "seen": 0,
                                    "provenance": {"IBIT": {"flow_net_usd_m": qty}}}, 0))
            rows.append({"kind": "FIRST_SEEN", "features": flags, "anchor": i * 86400000,
                         "symbol": str(i), "liquidity": "H", "outcome": {"label": "UP", "gross_pct": 12}})
        rows.append({**rows[0], "kind": "HISTORICAL_DISCOVERY"})  # even if contaminated
        stats = {arm: adaptive.evaluate(rows, r) for arm, r in arms.items()}
        self.assertEqual({arm: s["valid"] for arm, s in stats.items()},
                         {"observed": 3, "positive": 3, "negative": 3})
        self.assertEqual({arm: s["tp"] for arm, s in stats.items()},
                         {"observed": 3, "positive": 1, "negative": 1})

    def test_flow_multiplicity_does_not_change_legacy_gate(self):
        flow_rule = next(flow.plans("CRYPTO", self.specs()["CRYPTO"], "exact_cohort",
                                   make_rule=adaptive.rule, rule_id=adaptive.rule_id))
        legacy = adaptive.rule("CRYPTO", "UP", [("volume_high", True)])
        legacy = {"rule_id": adaptive.rule_id(legacy), "rule": legacy, "dataset": "existing", "stats": {}}
        offered = [legacy, {**flow_rule, "additional_trials": 54}]
        registrations, _, _ = forward.run([], offered, {}, {}, {}, 42*86400000,
                                           evaluate=adaptive.evaluate, rows_for_rule=adaptive.rows_for_rule,
                                           validate=lambda *a, **k: self.fail("unmeasured study reached gate"),
                                           n_trials=200)
        self.assertEqual({r["rule_id"]:r["n_trials"] for r in registrations},
                         {legacy["rule_id"]: 200, flow_rule["rule_id"]: 254})

    def test_run_registers_once_without_calling_it_measured(self):
        specs = self.specs()
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "v18.jsonl"
            def run(offset):
                return adaptive.run(state, {}, {}, 42*86400000+offset, {}, {"status": "MISSING"}, specs)
            external = ModuleType("research_v4.v18_validation")
            external.validate = lambda *a, **k: self.fail("unmeasured study reached the gate")
            with patch.dict("sys.modules", {"research_v4.v18_validation": external}):
                first, second = run(0), run(1)
        for report in (first, second):
            result = report["flow_synthesis"]
            self.assertEqual(result["plan_count"], 54)
            self.assertEqual(len(result["measurements"]), 54)
            self.assertTrue(all(x["stats"]["valid"] == 0 and not x["trade_authorized"]
                                for x in result["measurements"]))
            self.assertEqual(report["new_tests"], 0)
        self.assertEqual(first["flow_synthesis"]["new_registration_count"], 54)
        self.assertEqual(second["flow_synthesis"]["new_registration_count"], 0)


class TestPeerFlowLearning(unittest.TestCase):
    def context(self,values=(-10.,-11.),end="2026-12-11"):
        def candidate(provider,v):
            return {"symbol":"IBIT","provider":provider,"status":"OBSERVED","stale":False,
                    "flow_asof":end,"provenance":{"units":"USD"},"horizons":{"1H":{
                    "pressure_start":"2026-12-04","pressure_end":end,"directional_sessions":5,
                    "adaptive_version":"adaptive-flow-v2.0","adaptive_source_digest":("a" if provider=="ETFIQ_HISTORY" else "b")*64,
                    "adaptive_features":{"raw":v,"source_end":end}}}}
        return {"continuity":{"assets":{"IBIT":{"candidates":[candidate("ETFIQ_HISTORY",values[0]),candidate("ISHARES_HISTORY",values[1])]}}}}

    def test_exact_week_pair_and_missing_or_future(self):
        from datetime import datetime,timezone
        seen=int(datetime(2026,12,14,tzinfo=timezone.utc).timestamp()*1000)
        doc=self.context()
        p=flow.peer_context(doc,seen)
        self.assertFalse(p["independent_upstream_proven"])
        macro={"status":"DATED_CONTEXT","seen":seen,"flags":{},"peer_flow":p}
        flags=adaptive.firstseen_flags({},macro,"CRYPTO",seen)
        self.assertTrue(flags["flow_peer_v1_IBIT_negative"])
        self.assertFalse(flags["flow_peer_v1_IBIT_conflict"])
        self.assertFalse(any(k.startswith("flow_peer_") for k in adaptive.firstseen_flags({},macro,"BIST",seen)))
        self.assertEqual(flow.peer_flags(macro,seen-1),{})
        doc["continuity"]["assets"]["IBIT"]["candidates"][1]["horizons"]["1H"]["pressure_start"]="2026-12-03"
        self.assertIsNone(flow.peer_context(doc,seen))
        self.assertIsNone(flow.peer_context(self.context(end="2026-12-15"),seen))

    def test_only_new_first_seen_pairs_enter_native_forward(self):
        specs=TestFlowSynthesis().specs()["CRYPTO"]
        plans=list(flow.peer_plans(specs,"exact",make_rule=adaptive.rule,rule_id=adaptive.rule_id))
        self.assertEqual(len(plans),24)
        self.assertEqual(len({p["rule_id"] for p in plans}),24)
        r=next(p["rule"] for p in plans if p["setup"]=="compression_release" and p["arm"]=="negative" and p["rule"]["direction"]=="UP")
        feature={"compression_release_up":True,"flow_peer_v1_IBIT_negative":True}
        rows=[{"kind":"FIRST_SEEN","features":feature},{"kind":"HISTORICAL_DISCOVERY","features":feature}]
        self.assertEqual(len(adaptive.rows_for_rule(rows,r)),1)
        registrations,_,_=forward.run([],plans,{}, {},{},42*86400000,
            evaluate=adaptive.evaluate,rows_for_rule=adaptive.rows_for_rule,
            validate=lambda *a,**kw:self.fail("empty future evidence reached gate"),n_trials=100)
        self.assertEqual(len(registrations),24)
        self.assertTrue(all(not x["paper_approved"] and x["start"]>x["registered_ms"] for x in registrations))

    def test_explicit_nulls_in_peer_source_do_not_stop_native_scan(self):
        for value in (None,{"assets":None},{"assets":{"IBIT":None}},{"assets":{"IBIT":{"candidates":None}}}):
            self.assertIsNone(flow.peer_context({"continuity":value},1797249600000))
