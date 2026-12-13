import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from research_v4 import v18_sources as s
from research_v4 import v18_adaptive as a
from research_v4.v18_notify import message,digest_message

EXT=all(importlib.util.find_spec(n) for n in ("pandas","numpy","eaverse","research","scipy"))
T=1800000000000//s.BAR_MS*s.BAR_MS

def bars(n,start=T):
    return [{"start":start+i*s.BAR_MS,"end":start+(i+1)*s.BAR_MS,
             "open":100.0+i*.01,"high":101.0+i*.01,"low":99.0+i*.01,
             "close":100.25+i*.01,"volume":1000.0+i} for i in range(n)]

class Sources(unittest.TestCase):
    def test_event_uncertainty_does_not_invent_zero_or_independent_evidence(self):
        e=a.descriptive_event_uncertainty(0,0,0,0)
        self.assertIsNone(e["precision"])
        self.assertIsNone(e["recall"])
        self.assertIsNone(e["fpr"])
        self.assertFalse(e["dependence_adjusted"])
        self.assertFalse(e["selection_adjusted"])
        small=a.descriptive_event_uncertainty(8,2,2,8)
        large=a.descriptive_event_uncertainty(800,200,200,800)
        self.assertEqual(small["precision_n"],10)
        self.assertLess(small["precision"][0],.8)
        self.assertGreater(small["precision"][1],.8)
        self.assertGreater(small["precision"][1]-small["precision"][0],
                           large["precision"][1]-large["precision"][0])
        self.assertEqual(a.descriptive_event_uncertainty(4,0,0,6)["precision"][1],1.0)


    def test_completed_only_validated(self):
        data={"code":"0","data":[[str(T),"100","102","99","101","2","4","400","1"],
                 [str(T+s.BAR_MS),"101","105","100","102","3","5","500","0"]]}
        r=s.parse_bars(data,"okx",T+2*s.BAR_MS)
        self.assertEqual(len(r),1)
        self.assertEqual(r[0]["volume"],4)
        data["data"][0][3]="110"
        with self.assertRaisesRegex(ValueError,"INVALID_CANDLE"):
            s.parse_bars(data,"okx",T+2*s.BAR_MS)
    def test_underlying_identity_is_not_symbol_name(self):
        assets={x:{"okx":{"q":200000},"bitget":{"q":200000}} for x in ("AAAUSDT","AAPLUSDT","MYSTERYUSDT","CLASHUSDT")}
        info={"okx":{"data":[{"instId":"AAA-USDT-SWAP","instCategory":"1"},{"instId":"AAPL-USDT-SWAP","instCategory":"3"},{"instId":"CLASH-USDT-SWAP","instCategory":"1"}]},
              "bitget":{"data":[{"symbol":"AAAUSDT","isRwa":"NO"},{"symbol":"AAPLUSDT","isRwa":"YES"},{"symbol":"CLASHUSDT","isRwa":"YES"}]}}
        result, excluded=s.classified_assets(assets,info)
        self.assertEqual(set(result),{"AAAUSDT"})
        self.assertEqual(set(excluded),{"AAPLUSDT","MYSTERYUSDT","CLASHUSDT"})
        self.assertTrue(a.qualified({"market":"BIST"}))
        self.assertFalse(a.qualified({"market":"CRYPTO"}))
        self.assertTrue(a.qualified({"market":"CRYPTO","cohort":s.COHORT}))
    def test_rotating_small_universe(self):
        assets={f"COIN{i}USDT":{"okx":{"q":200000}} for i in range(7)}
        assets["BTCUSDT"]={"okx":{"q":10000000}}
        first,c=s.select_assets(assets,0,3);second,c=s.select_assets(assets,c,3)
        self.assertEqual(len(set(first+second)),6)
        self.assertNotIn("BTCUSDT",first+second)
    def test_native_outcome_not_dependent_on_snapshot_schedule(self):
        b=bars(32)
        result=a.outcome(b,"CRYPTO",T+5,now=b[-1]["end"])
        self.assertEqual(result["entry"],T+s.BAR_MS)
        self.assertEqual(len(result["bars"]),16)
        self.assertEqual(result["status"],"COMPLETE_MARK_ONLY")
        self.assertIsNone(a.outcome(b[:4],"CRYPTO",T+5,now=b[3]["end"]))
        g=b[:6]+b[7:]
        self.assertEqual(a.outcome(g,"CRYPTO",T+5)["status"],"CENSORED_GAP_OR_SCALE_CHANGE")
    def test_macro_only_known_timestamp(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"macro.json"
            p.write_text(json.dumps({"seen_at":"2026-01-02T00:00:00+00:00",
                "assets":[{"symbol":"IBIT","error":"403","flow_asof":"2026-01-01","horizons":{"1H":{"net_usd_m":100}}}],
                "continuity":{"assets":{"IBIT":{"selected":{"status":"OBSERVED","stale":False,"symbol":"IBIT","provider":"test",
                  "flow_asof":"2026-01-01","horizons":{"1H":{"net_usd_m":-20}}}}}}}))
            ms=int(__import__("datetime").datetime.fromisoformat("2026-01-02T01:00:00+00:00").timestamp()*1000)
            self.assertEqual(s.macro_context(p,ms)["flags"],{"macro_IBIT_inflow":False})
            self.assertEqual(s.macro_context(p,ms-8*3600000)["status"],"STALE_OR_FUTURE")
    def test_explicit_null_macro_fallback_does_not_block_verified_peer(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"macro.json"
            primary={"symbol":"IBIT","error":"403","flow_asof":"2026-01-01",
                     "horizons":{"1H":{"net_usd_m":100}}}
            peer={"symbol":"GLD","flow_asof":"2026-01-01",
                  "horizons":{"1H":{"net_usd_m":42}}}
            asof=int(__import__("datetime").datetime.fromisoformat("2026-01-02T01:00:00+00:00").timestamp()*1000)
            for continuity in ({"assets":{"IBIT":{"selected":None}}}, {"assets":None}, None):
                with self.subTest(continuity=continuity):
                    doc={"seen_at":"2026-01-02T00:00:00+00:00","assets":[primary,peer],
                         "continuity":continuity}
                    p.write_text(json.dumps(doc))
                    received=s.macro_context(p,asof)
                    self.assertEqual(received["flags"],{"macro_GLD_inflow":True})
                    self.assertEqual(set(received["provenance"]),{"GLD"})
                    doc["assets"]=[primary]
                    p.write_text(json.dumps(doc))
                    self.assertEqual(s.macro_context(p,asof)["status"],"NO_VERIFIED_FLOW")
    def test_archive_tampering_and_no_reset(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)/"ledger"
            batch={"schema":a.VERSION,"observed_ms":T,"cursor":0,"observations":[],"settlements":[],"attempts":[],"locks":[],"decisions":[]}
            a.append_batch(state,[],batch)
            rows=a.read_state(state)
            a.append_batch(state,rows,{**batch,"observed_ms":T+1})
            self.assertEqual(len(a.read_state(state)),2)
            p=state/"ledger-000000.jsonl"
            p.write_text(p.read_text().replace('"prev_sha256":"GENESIS"','"prev_sha256":"BROKEN"'))
            with self.assertRaisesRegex(ValueError,"HASH_CHAIN"):
                a.read_state(state)
    def test_recovery_uses_same_venue_after_seen(self):
        from research_v4.v18_v8_recovery import native_range
        data={"code":"0","data":[[str(T+i*s.BAR_MS),"100","102","99","101","2","4","400","1"] for i in range(24)]}
        urls=[]
        def fetch(url):
            urls.append(url);return data
        r=native_range("TESTUSDT","okx",T+1,T+25*s.BAR_MS,fetch)
        self.assertEqual(len(r),16)
        self.assertEqual(r[0]["start"],T+s.BAR_MS)
        self.assertIn("history-candles",urls[0])
    def test_missing_flag_not_negative(self):
        r=a.rule("CRYPTO","UP",[("volume_high",False)])
        self.assertIsNone(a.predicate({},r))
        self.assertTrue(a.predicate({"volume_high":False},r))
    @unittest.skipUnless(importlib.util.find_spec("pandas") and importlib.util.find_spec("numpy"),
                         "requires V18 numeric dependencies")
    def test_ordered_event_features_are_causal(self):
        b=bars(100)
        # A completed compressed precursor followed by a wide upper close.
        for i in range(20,98):
            b[i].update({"high":102+i*.01,"low":98+i*.01,"close":100.5+i*.01})
        for i in range(95,99):
            b[i].update({"high":100.35+i*.01,"low":100.15+i*.01,"close":100.3+i*.01})
        b[99].update({"high":108,"low":99,"close":107.9,"volume":9000})
        flags,errors=a.compute_flags(b,"CRYPTO",{})
        self.assertFalse(errors)
        self.assertTrue(flags["compression_release_up"][-1])
        # Adding later bars cannot change an earlier ordered-event decision.
        later=bars(110);later[:100]=b
        flags2,_=a.compute_flags(later,"CRYPTO",{})
        self.assertEqual(flags["compression_release_up"],flags2["compression_release_up"][:100])
    def test_telegram_silent(self):
        self.assertIsNone(message({"schema":a.VERSION,"new_decisions":[{"status":"FORWARD_FAILED_OR_INSUFFICIENT"}],"new_shadows":[]}))
    def test_weekly_digest_explains_actual_tests(self):
        report={"new_test_summary":[{"lane":"reverse","reason":"FALSE_ALARMS","rows":321,"lift":1.1,
                 "recall":.2,"fpr":.3,"stress_excess":-1,
                 "rule":{"market":"CRYPTO","direction":"UP","terms":[["oi_rise",True],["funding_positive",False]],"operator":"all"}}],
                "total_actual_tests":44,"test_lanes":{"reverse":1},"active_locks":[]}
        msg=digest_message(report)
        self.assertIn("Yeni benzersiz test: 1",msg)
        self.assertIn("CRYPTO UP: oi_rise VE DEĞİL funding_positive",msg)
        self.assertIn("FALSE_ALARMS",msg)
        self.assertIsNone(digest_message({"new_test_summary":[],"active_locks":[]}))

@unittest.skipUnless(EXT,"Dedicated V18 workflow installs and pins real Eaverse/Superlab")
class Research(unittest.TestCase):
    def test_catalog_actual_multiframe_and_causal(self):
        specs=a.catalog("CRYPTO")
        self.assertEqual({v["frame"] for v in specs.values()},{"15m","30m","1h","2h","4h","8h","12h","1d"})
        self.assertGreaterEqual(len(specs),1500)
        numeric=[v for v in specs.values() if v.get("kind")=="numeric"]
        self.assertEqual({v["family"] for v in numeric},{"return_pct","log_return","price_z","volume_z","range_z",
            "robust_price_z","robust_volume_z","sma_distance","ema_distance","rolling_vwap_distance",
            "slope_pct","acceleration","price_percentile","volume_percentile","realized_vol_z","robust_dollar_volume","atr_normalized_gap","return_efficiency","parkinson_ratio"})
        b=bars(300)
        f1,e1=a.compute_flags(b[:200],"CRYPTO",specs)
        f2,e2=a.compute_flags(b,"CRYPTO",specs)
        self.assertFalse(e1);self.assertFalse(e2)
        for k in f1:self.assertEqual(f1[k],f2[k][:200],k)
    def test_progressive_parameters_retained_for_frozen_rules(self):
        base=a.catalog("CRYPTO");week=a.catalog("CRYPTO",100)
        extras=set(week)-set(base)
        self.assertTrue(extras)
        chosen=next(iter(extras))
        later=a.catalog("CRYPTO",120,week,{chosen})
        self.assertIn(chosen,later)
        self.assertNotEqual(set(week),set(later))
    def test_pinned_exact_grid_proposals_do_not_replace_existing_ids(self):
        from eaverse import parameter_grid as grid
        base=a.catalog("US")
        expanded=a.catalog("US",100)
        self.assertTrue(set(base)<=set(expanded))
        generated=[s for s in expanded.values() if s.get("origin")=="eaverse.parameter-grid-v1"]
        self.assertTrue(generated)
        for s in generated:
            self.assertIn(s["rule"],[r["rule"] for r in
                grid.neighbors("bank:"+s["rule"]["name"],s["frame"])])
        self.assertEqual(expanded,a.catalog("US",100))

    def test_persistent_learning_no_repeated_data(self):
        row={"id":"1","market":"CRYPTO","features":{"volume_high":True},"outcome":{"bars_sha":"x","label":"UP"}}
        p=a.proposals("CRYPTO",{}, {},[row],"seed")
        self.assertEqual(len(p),4)
        memory={rid:{"rule":r,"dataset":data,"stats":{"rows":1,"reason":"INSUFFICIENT_EVIDENCE","matched_stress_excess":None}} for _,rid,r,data in p}
        self.assertEqual(a.proposals("CRYPTO",{},memory,[row],"seed"),[])
    def test_positive_parent_variants_keep_lineage_and_independent_lanes(self):
        keys=["volume_high","quiet","compression","breakout"]
        row={"id":"one","market":"CRYPTO","features":{k:True for k in keys},
             "outcome":{"bars_sha":"x","label":"UP"}}
        parent=a.rule("CRYPTO","UP",[("volume_high",True),("quiet",True)])
        pid=a.rule_id(parent)
        memory={pid:{"rule":parent,"dataset":"old","stats":{"rows":1,"reason":"DISCOVERY_PROMISING","matched_stress_excess":.2}}}
        links={};result=a.proposals("CRYPTO",{},memory,[row],"fixed",budget=36,lineage=links)
        self.assertTrue(links)
        self.assertTrue(all(v["parent_id"]==pid and v["selection"]=="discovery_promising" for v in links.values()))
        self.assertTrue(any(lane=="explore" for lane,_,_,_ in result))
        self.assertTrue(any(lane=="synthesis" for lane,_,_,_ in result))
        self.assertTrue(any(v["mutation"] in ("drop","operator","invert_term") for v in links.values()))
        self.assertEqual(len(result),len({rid for _,rid,_,_ in result}))
        memory[pid]["stats"]["reason"]="INSUFFICIENT_EVIDENCE"
        links={};a.proposals("CRYPTO",{},memory,[row],"fixed",budget=36,lineage=links)
        self.assertFalse(links)

    def test_direct_synthesis_without_prior_winners(self):
        keys=["volume_high","quiet","compression","breakout","n_1","e_2"]
        row={"id":"first","market":"CRYPTO","features":{k:True for k in keys},
             "feature_catalog_keys":["n_1","e_2"],"outcome":{"bars_sha":"x","label":"UP"}}
        specs={"n_1":{"family":"return_pct","frame":"15m"},"e_2":{"frame":"4h","rule":["rsi",14]}}
        result=a.proposals("CRYPTO",specs,{},[row],"fixed",budget=36)
        pairs=[r for lane,_,r,_ in result if lane=="synthesis"]
        self.assertTrue(pairs)
        self.assertTrue(all(len(r["terms"])==2 for r in pairs))
        self.assertGreater(len({tuple(k for k,_ in r["terms"]) for r in pairs}),1)
        self.assertLessEqual(len(result),36)
        self.assertEqual(len(result),len({rid for _,rid,_,_ in result}))
        self.assertEqual(result,a.proposals("CRYPTO",specs,{},[row],"fixed",budget=36))

    def test_same_technical_family_has_direct_synthesis(self):
        features={"e_rsi_14":True,"e_rsi_21":True,"e_ema":True}
        row={"id":"one","market":"CRYPTO","features":features,
             "feature_catalog_keys":list(features),"outcome":{"bars_sha":"x","label":"UP"}}
        specs={"e_rsi_14":{"rule":{"name":"rsi","period":14}},
               "e_rsi_21":{"rule":{"name":"rsi","period":21}},
               "e_ema":{"rule":{"name":"ema","period":21}}}
        result=a.proposals("CRYPTO",specs,{},[row],"same-family",budget=60)
        pairs={tuple(k for k,_ in r["terms"]) for lane,_,r,_ in result if lane=="synthesis"}
        self.assertIn(("e_rsi_14","e_rsi_21"),pairs)
        self.assertTrue(any("e_ema" in p for p in pairs))

    def test_numeric_catalog_registration_respected(self):
        rule=a.rule("CRYPTO","UP",[("n_1",True)])
        self.assertEqual(a.rows_for_rule([{"features":{},"feature_catalog_keys":[]}],rule),[])
        row={"features":{},"feature_catalog_keys":["n_1"]}
        self.assertEqual(a.rows_for_rule([row],rule),[row])

    def test_mixed_underlying_ledger_quarantine_preserves_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)/"state"
            old_rule=a.rule("CRYPTO","UP",[("volume_high",True)])
            obs={"market":"CRYPTO","id":"old","kind":"HISTORICAL_DISCOVERY"}
            attempt={"rule":old_rule,"rule_id":a.rule_id(old_rule)}
            batch={"schema":a.VERSION,"observed_ms":T,"cursor":32,"observations":[obs],"settlements":[],"attempts":[attempt],"locks":[],"decisions":[]}
            saved=a.append_batch(state,[],batch)
            report=a.run(state,{},{},T+1,{}, {"status":"MISSING"}, {m:{} for m in a.MARKETS})
            self.assertEqual(report["quarantined_legacy_mixed_underlying"],{"observations":1,"rules":1,"locks":0})
            self.assertEqual(report["unique_rules"],0)
            self.assertEqual(report["total_actual_tests"],1)
            self.assertEqual(a.read_state(state)[0]["sha256"],saved["sha256"])
    def test_real_engine_state_survives_second_round(self):
        with tempfile.TemporaryDirectory() as d:
            key=("CRYPTO","TESTUSDT","okx")
            b=bars(300)
            t=b[-1]["end"]+100
            state=Path(d)/"state"
            panel={key:{"bars":b,"corroboration":"AGREEMENT","cohort":s.COHORT}}
            specs={m:a.catalog(m) for m in a.MARKETS}
            first=a.run(state,panel,{key:b},t,{},{"status":"MISSING"},specs)
            self.assertGreater(first["historical_observations"],0)
            self.assertEqual(first["first_seen_observations"],1)
            self.assertGreater(first["new_tests"],0)
            self.assertEqual(first["strategy_exact_coverage"]["scope"],"MARKET_WIDE_RULE_NOT_SYMBOL")
            self.assertEqual(first["legacy_asset_research"]["new_asset_registrations"],0)
            self.assertNotIn("asset_forward",first)
            b2=bars(324)
            t2=b2[-1]["end"]+100
            second=a.run(state,{key:{"bars":b2,"corroboration":"AGREEMENT","cohort":s.COHORT}},{key:b2},t2,{},{"status":"MISSING"},specs)
            self.assertEqual(second["settlement_statuses"]["COMPLETE_MARK_ONLY"],1)
            self.assertFalse(second["trade_authorized"])
            self.assertEqual(second["official_gate"],"NOT_RUN")
            ledger=a.read_state(state)
            self.assertEqual(len(ledger),2)
            self.assertTrue(all("strategy_scan" in r for r in ledger))
            self.assertTrue(all("asset_scan" not in r and "asset_forward_new" not in r for r in ledger))

if __name__=="__main__":unittest.main()

class EventTimingV1(unittest.TestCase):
    def test_observed_threshold_first_hit_and_legacy_missing(self):
        from research_v4.v18_adaptive import event_timing,HORIZON
        n=HORIZON["CRYPTO"]
        bars=[{"start":i*100,"end":(i+1)*100,"open":100,"close":100,"high":113 if i==2 else 101,"low":99} for i in range(n)]
        row={"outcome":{"bars":bars,"entry_open":100}}
        tested=event_timing([(row,True,True,0,0),({"outcome":{}},True,True,0,0)],"CRYPTO","UP")
        self.assertEqual(tested["exact_hits"],1)
        self.assertEqual(tested["unavailable_hits"],1)
        self.assertEqual(tested["mean_bars_to_threshold"],3)
        self.assertEqual(tested["first_quarter_hits"],1)
