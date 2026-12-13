import unittest
from research_v4 import v18_crypto_supply_synthesis as synthesis, v18_adaptive as adaptive


class CryptoMotorSynthesisTests(unittest.TestCase):
    def test_ticker_join_requires_one_asset_per_provider(self):
        asof = 1_800_000_000_000
        cycle = asof // synthesis.MAX_AGE_MS
        chosen = synthesis.select_conditions(cycle)
        features = {}
        for source, conditions in chosen.items():
            features.update({
                key: (1e9 if key.startswith(("protocol_", "pool_")) else 1.0)
                for cond in conditions for key, _ in cond
            })
        state = {"snapshots": {
            "cg:one": {"source": "COINGECKO", "symbol": "AAA", "asset": "one",
                       "seen": asof-1000, "derived_features": features},
            "cg:other": {"source": "COINGECKO", "symbol": "AAA", "asset": "other",
                         "seen": asof-1000, "derived_features": features},
            "cp:only": {"source": "COINPAPRIKA", "symbol": "BBB", "asset": "only",
                        "seen": asof-1000, "derived_features": features},
            "dex:future": {"source": "DEXSCREENER", "symbol": "CCC", "asset": "future",
                           "seen": asof+1, "derived_features": features},
        }}
        contexts, report = synthesis.contexts(state, asof)
        self.assertNotIn("AAA", contexts)
        self.assertNotIn("CCC", contexts)
        self.assertIn("BBB", contexts)
        self.assertEqual(report["ambiguous_ticker_source_pairs"], 1)
        self.assertEqual(synthesis.base_ticker("BBBUSDT"), "BBB")


    def test_real_source_seconds_clock_and_future_guard(self):
        asof=1_800_000_000_000
        conditions=synthesis.select_conditions(asof//synthesis.MAX_AGE_MS)["COINGECKO"]
        features={k:threshold for cond in conditions for k,threshold in cond}
        state={"schema":synthesis.SUPPLY_VERSION,"time_unit":"s","projection_asof":asof/1000-1,
               "snapshots":{"fresh":{"source":"COINGECKO","symbol":"AAA","asset":"one",
                                      "seen":asof/1000-1.25,"features":features},
                            "future":{"source":"COINGECKO","symbol":"BBB","asset":"two",
                                      "seen":asof/1000+.0001,"features":features}}}
        ctx,report=synthesis.contexts(state,asof)
        self.assertIn("AAA",ctx)
        self.assertNotIn("BBB",ctx)
        self.assertTrue(all(v==asof-1250 for v in ctx["AAA"]["times"].values()))
        state["projection_asof"]=asof/1000+1
        self.assertFalse(synthesis.contexts(state,asof)[0])

    def test_unavailable_rotation_keeps_catalog_and_selects_observable_conditions(self):
        asof=1_800_000_000_000
        state={"schema":synthesis.SUPPLY_VERSION,"time_unit":"s","snapshots":{
          "x":{"source":"COINGECKO","symbol":"AAA","asset":"one","seen":asof/1000-1,
               "features":{"noncirculating_fraction":.7}}}}
        ctx,report=synthesis.contexts(state,asof)
        self.assertIn("AAA",ctx)
        self.assertGreater(report["observable_conditions_by_source"]["COINGECKO"],0)
        self.assertGreater(report["unobservable_conditions_by_source"]["COINGECKO"],0)
        self.assertLessEqual(len(report["selected_conditions"]["COINGECKO"]),synthesis.CONDITIONS_PER_SOURCE)
        plans=list(synthesis.plans({},set(ctx["AAA"]["features"]), "holdout",
                       make_rule=adaptive.rule,rule_id=adaptive.rule_id,cycle=report["cycle"],
                       selected=report["selected_conditions"]))
        self.assertTrue(plans)
        self.assertEqual(report["condition_catalog"],len(synthesis.all_conditions()))

    def test_supply_age_distinguishes_stale_and_missing_without_admitting_future(self):
        asof = 1_800_000_000_000
        stale_ms = synthesis.MAX_AGE_MS + 1
        commit = "a" * 40
        row = {"source":"COINGECKO", "symbol":"AAA", "asset":"one",
               "features":{"noncirculating_fraction":.7}}
        state = {"verified_source_commit":commit, "snapshots":{
            "old":dict(row, seen=asof-stale_ms), "future":dict(row, seen=asof+1)}}
        ctx, report = synthesis.contexts(state, asof)
        self.assertEqual(ctx,{})
        self.assertEqual(report["status"],"STALE_SUPPLY_CONTEXT")
        self.assertEqual(report["source_commit"],commit)
        self.assertEqual(report["latest_snapshot_age_ms"],stale_ms)
        self.assertEqual((report["fresh_snapshots"],report["stale_snapshots"],
                          report["future_snapshots"]),(0,1,1))
        state["snapshots"]["old"]["seen"] += 1
        ctx, report = synthesis.contexts(state, asof)
        self.assertIn("AAA",ctx)
        self.assertEqual(report["status"],"FRESH_SUPPLY_CONTEXT")
        self.assertEqual(synthesis.contexts({},asof)[1]["status"],"MISSING_SUPPLY_CONTEXT")
        state["projection_asof"] = asof+1
        ctx, report = synthesis.contexts(state, asof)
        self.assertEqual(ctx,{})
        self.assertEqual(report["status"],"INVALID_OR_FUTURE_SUPPLY_PROJECTION")

    def test_supply_composites_use_first_seen_records_only(self):
        feature = synthesis.feature_key("COINGECKO", (("noncirculating_fraction", .5),))
        rule = adaptive.rule("CRYPTO", "UP", [(feature, True)])
        rows = [{"kind": "HISTORICAL_DISCOVERY", "features": {feature: True}},
                {"kind": "FIRST_SEEN", "features": {feature: True}}]
        self.assertEqual(adaptive.rows_for_rule(rows, rule), [rows[1]])

    def test_cross_motor_catalog_is_rotated_and_forms_bounded_plans(self):
        asof = 1_800_000_000_000
        cycle = asof // synthesis.MAX_AGE_MS
        selected = synthesis.select_conditions(cycle)
        features = {synthesis.feature_key(source, cond)
                    for source, conditions in selected.items() for cond in conditions}
        rules = list(synthesis.plans({}, features, "holdout",
                         make_rule=lambda market, direction, terms: {
                             "market": market, "direction": direction, "terms": terms},
                         rule_id=lambda rule: str(rule), cycle=cycle))
        self.assertEqual(len(rules), 24)
        self.assertTrue(all(r["proxy"] == "CRYPTO_SUPPLY" for r in rules))
        self.assertTrue(all(len(r["rule"]["terms"]) <= 4 for r in rules))
        self.assertEqual(len({r["rule_id"] for r in rules}), len(rules))


if __name__ == "__main__":
    unittest.main()
