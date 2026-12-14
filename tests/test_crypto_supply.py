import unittest
from research_v4.crypto_supply import empty,run,feature_values,catalog,active,settle
from research_v4.crypto_supply_sources import market_rows,dex_pairs,goplus_values,solana_values,blockscout_values,protocol_values,coinpaprika_contract_id,coinpaprika_platform_ids,https_redirect_target,collect
from research_v4.crypto_supply_events import event_values,market_values
from datetime import datetime,timezone

T=1800000000.
A="0x"+"1"*40;B="0x"+"2"*40;PAIR="0x"+"3"*40

def row(id,features,seen,price=1,source="COINGECKO"):
    return {"id":id,"asset":id,"source":source,"price":price,"seen":seen,"provider_time":seen,
            "liquidity":10000,"features":features,"identity":"PROVIDER_CRYPTO_ASSET_NOT_BENEFICIAL_OWNER"}

class CryptoSupply(unittest.TestCase):
    def test_coinpaprika_events_are_exact_and_time_bounded(self):
        rows=[
            {"name":"Governance vote and token unlock","date":datetime.fromtimestamp(T+2*86400,timezone.utc).isoformat(),"link":"https://example.org/vote"},
            {"name":"Old exploit","date":datetime.fromtimestamp(T-40*86400,timezone.utc).isoformat(),"link":"javascript:bad"},
            {"name":"Upcoming launch","date":"bad-date","link":"https://example.org"},
        ]
        f,ev=event_values(rows,T)
        self.assertEqual(f["coinpaprika_event_count_30d"],1)
        self.assertEqual(f["coinpaprika_event_upcoming_7d"],1)
        self.assertEqual(f["coinpaprika_event_governance_30d"],1)
        self.assertEqual(f["coinpaprika_event_tokenomics_30d"],1)
        self.assertEqual(len(ev),1)
        with self.assertRaises(ValueError):event_values({},T)
    def test_coinpaprika_market_structure_uses_fresh_nonoutlier_venues(self):
        stamp=datetime.fromtimestamp(T,timezone.utc).isoformat()
        rows=[
            {"exchange_id":"a","category":"Spot","outlier":False,"last_updated":stamp,"quotes":{"USD":{"volume_24h":75}}},
            {"exchange_id":"b","category":"Spot","outlier":False,"last_updated":stamp,"quotes":{"USD":{"volume_24h":25}}},
            {"exchange_id":"c","category":"Spot","outlier":True,"last_updated":stamp,"quotes":{"USD":{"volume_24h":900}}},
        ]
        f=market_values(rows,T)
        self.assertEqual(f["coinpaprika_market_count"],2)
        self.assertEqual(f["coinpaprika_exchange_count"],2)
        self.assertAlmostEqual(f["coinpaprika_top_exchange_share"],.75)
        self.assertAlmostEqual(f["coinpaprika_exchange_hhi"],.625)
        with self.assertRaises(ValueError):market_values({},T)
    def test_exact_contract_resolution_never_uses_symbol(self):
        self.assertEqual(coinpaprika_contract_id({"id":"abc-asset","symbol":"DUP"}),"abc-asset")
        self.assertIn("bnb-binance-coin",coinpaprika_platform_ids(["bnb-binance-coin","eth-ethereum"]))
        with self.assertRaises(ValueError):coinpaprika_contract_id({"symbol":"DUP"})
        with self.assertRaises(ValueError):coinpaprika_platform_ids(["bad/id"])
        self.assertEqual(https_redirect_target("https://api.coinpaprika.com/a","http://api.coinpaprika.com/b"),"https://api.coinpaprika.com/b")
        with self.assertRaises(ValueError):https_redirect_target("https://api.coinpaprika.com/a","https://attacker.example/b")
    def test_collect_enriches_coinpaprika_id_without_cross_symbol_join(self):
        stamp=datetime.fromtimestamp(T,timezone.utc).isoformat()
        def fake(url):
            if url.endswith("/contracts"):return ["eth-ethereum"]
            if url.endswith("/tickers"):
                return [{"id":"btc-bitcoin","symbol":"BTC","name":"Bitcoin","last_updated":stamp,
                         "total_supply":100,"circulating_supply":90,"quotes":{"USD":{"price":1,"volume_24h":1000,"market_cap":90}}}]
            if url.endswith("/events"):
                return [{"name":"Token unlock","date":datetime.fromtimestamp(T+2*86400,timezone.utc).isoformat(),"link":"https://example.org"}]
            if url.endswith("/markets"):
                return [{"exchange_id":"venue-a","category":"Spot","outlier":False,"last_updated":stamp,"quotes":{"USD":{"volume_24h":100}}}]
            if "/coins/markets?" in url or url.endswith("/protocols") or "stablecoinchains" in url:return []
            if "/overview/fees?" in url:return {"protocols":[]}
            if "/latest/v1" in url:return []
            raise AssertionError("Unexpected request: "+url)
        rows,health=collect({"cycle":1,"pending":{}},get=fake,clock=lambda:T)
        row=rows["coinpaprika:btc-bitcoin"]
        self.assertEqual(row["features"]["coinpaprika_event_tokenomics_30d"],1)
        self.assertEqual(row["features"]["coinpaprika_exchange_count"],1)
        self.assertEqual(row["event_provenance"],"COINPAPRIKA_EXACT_COIN_ID")
        self.assertEqual(health["COINPAPRIKA_ENRICHMENT"]["event_observations"],1)
    def test_collect_resolves_dex_contract_only_after_discovery(self):
        stamp=datetime.fromtimestamp(T,timezone.utc).isoformat();token="0x"+"4"*40
        pair="0x"+"5"*40
        def fake(url):
            if url.endswith("/contracts"):return ["eth-ethereum"]
            if url.endswith("/tickers"):
                return [{"id":"btc-bitcoin","symbol":"BTC","name":"Bitcoin","last_updated":stamp,
                         "total_supply":100,"circulating_supply":90,"quotes":{"USD":{"price":1,"volume_24h":1000,"market_cap":90}}}]
            if "/contracts/eth-ethereum/" in url:return {"id":"exact-token"}
            if url.endswith("/events"):return []
            if url.endswith("/markets"):return []
            if url=="https://eth.blockscout.com/api/v2/tokens/"+token:return {"address_hash":token,"total_supply":"100"}
            if url=="https://eth.blockscout.com/api/v2/tokens/"+token+"/holders":return {"items":[{"address":{"hash":"0x"+"6"*40},"value":"40"}]}
            if "/token-profiles/latest/v1" in url:return [{"chainId":"ethereum","tokenAddress":token}]
            if "/latest/v1" in url:return []
            if "/tokens/v1/ethereum/" in url:
                return [{"chainId":"ethereum","baseToken":{"address":token,"symbol":"COPY","name":"Copy"},
                         "pairAddress":pair,"priceUsd":"1","liquidity":{"usd":2000,"base":2000,"quote":2000},
                         "fdv":10000,"marketCap":5000}]
            if "/coins/markets?" in url or url.endswith("/protocols") or "stablecoinchains" in url:return []
            if "/overview/fees?" in url:return {"protocols":[]}
            if "/current/" in url:return {"coins":{}}
            raise AssertionError("Unexpected request: "+url)
        rows,health=collect({"cycle":1,"pending":{}},get=fake,clock=lambda:T)
        self.assertIn("COINPAPRIKA_CONTRACT_ethereum_"+token,health)
        self.assertEqual(health["COINPAPRIKA_CONTRACT_ethereum_"+token]["status"],"READY")
        self.assertIn("COINPAPRIKA_EVENTS_exact-token",health)
        self.assertEqual(health["COINPAPRIKA_MARKETS_exact-token"]["status"],"READY")
        self.assertAlmostEqual(rows["dex:ethereum:"+token+":"+pair]["features"]["blockscout_top10_reported_accounts"],.4)
        self.assertEqual(health["BLOCKSCOUT_ethereum"]["status"],"READY")
        self.assertEqual(health["COINPAPRIKA_ENRICHMENT"]["new_contract_resolutions"],1)
    def test_missing_and_exact_clock(self):
        x=row("a",{"total_supply":200,"circulating_supply":50},T)
        old={"seen":T-7200,"features":{"total_supply":100}}
        self.assertEqual(feature_values(x,old),{"total_supply_up":1})
        self.assertEqual(feature_values(x,{"seen":T+1,"features":{"total_supply":100}}),{})
        r=market_rows([{"id":"abc","symbol":"abc","name":"ABC","current_price":1,
           "last_updated":datetime.fromtimestamp(T,timezone.utc).isoformat(),"total_supply":100}], "COINGECKO",T)
        self.assertNotIn("noncirculating_fraction",next(iter(r.values()))["features"])
    def test_exact_contract_and_pair(self):
        p={"chainId":"ethereum","baseToken":{"address":A,"symbol":"X","name":"X"},"pairAddress":PAIR,"priceUsd":"1","liquidity":{"usd":10000},"fdv":100,"marketCap":30}
        r=dex_pairs([p], "ethereum",{A},T)
        self.assertEqual(len(r),1);self.assertAlmostEqual(next(iter(r.values()))["features"]["fdv_gap_proxy"],.7)
        self.assertEqual(dex_pairs([p],"ethereum",{B},T),{})
    def test_holders_no_double_count(self):
        g=goplus_values({"code":1,"result":{A:{"holders":[{"address":A,"percent":"0.4"},{"address":A,"percent":"0.4"},{"address":B,"percent":"0.2"}],"is_mintable":"1"}}},A)
        self.assertAlmostEqual(g["top10_reported_accounts"],.6)
        self.assertEqual(g["is_mintable"],1);self.assertNotIn("is_honeypot",g)
        with self.assertRaises(ValueError):blockscout_values({"address_hash":B,"total_supply":"100"},{"items":[]},A)
    def test_solana_account_and_lock(self):
        a="A"*32
        r=solana_values({"code":1,"result":{a:{"mintable":{"status":"1"},"holders":[{"token_account":"a","percent":".2","is_locked":"1","locked_detail":[{"end_time":T+1000}]}]}}},a,T)
        self.assertEqual(r["reported_lock_expiry_7d"],1);self.assertEqual(r["mintable"],1)
        self.assertEqual(r["largest_reported_account"],.2)
    def test_no_ambiguous_protocol(self):
        self.assertEqual(protocol_values([{"gecko_id":"a","tvl":2},{"gecko_id":"a","tvl":4}]),{})
    def test_prospective_anchor_and_censor(self):
        s=empty()
        rows={"a":row("a",{"noncirculating_fraction":.8},T),"b":row("b",{},T)}
        report,rec=run(s,rows,{},T+5)
        self.assertEqual(report["new_registrations"],1)
        p=next(iter(s["pending"].values()))
        self.assertIsNone(p["anchor_seen"])
        self.assertFalse(settle(s,rows,T+20))
        a=T+7200
        r={"a":row("a",{},a,1.1),"b":row("b",{},a)}
        self.assertEqual(settle(s,r,a)[0]["status"],"ANCHOR_OBSERVED")
        t=a+4*3600
        result=settle(s,{"a":row("a",{},t,1.3),"b":row("b",{},t,1.01)},t)
        self.assertEqual(result[0]["status"],"MEASURED_MARK_ONLY")
        self.assertEqual(result[0]["control_count"],1)
        self.assertAlmostEqual(result[0]["gross_return"],1.3/1.1-1)
        self.assertTrue(s["stats"])
        self.assertEqual(settle(s,{},t),[])
    def test_event_evidence_is_kept_with_registration(self):
        s=empty();x=row("coinpaprika:example",{"coinpaprika_event_listing_30d":1},T,source="COINPAPRIKA")
        x["asset"]="example";x["event_evidence"]=[{"name":"Exchange listing","date":"2030-01-01","family":"listing","observed_at":T}]
        report,receipt=run(s,{x["id"]:x},{},T+1)
        self.assertGreaterEqual(report["new_registrations"],1)
        self.assertEqual(next(iter(s["pending"].values()))["event_evidence"][0]["family"],"listing")
    def test_rotation_all_pairs(self):
        single,pairs=catalog()
        seen={c for i in range(1,len(pairs)//48+3) for c in active(i)}
        self.assertEqual(seen,set(single+pairs))
    def test_no_source_is_not_zero(self):
        s=empty();r,_=run(s,{},{"foo":{"status":"UNAVAILABLE"}},T)
        self.assertEqual(r["status"],"NO_REAL_SOURCE_DATA");self.assertEqual(r["new_outcomes"],0)
    def test_fee_exact_protocol_identity(self):
        from research_v4.crypto_supply_sources import protocol_keys,fee_values
        index=protocol_keys([{"id":"10","slug":"abc","gecko_id":"token-a","tvl":10},{"id":"20","slug":"def","gecko_id":"token-b","tvl":20}])
        self.assertEqual(fee_values({"protocols":[{"defillamaId":"10","slug":"abc","total24h":17}]},index),{"token-a":17})
        self.assertEqual(fee_values({"protocols":[{"defillamaId":"10","slug":"def","total24h":17}]},index),{})
        self.assertEqual(fee_values({"protocols":[{"defillamaId":"10","total24h":17},{"defillamaId":"10","total24h":18}]},index),{})

class SupplyCheckpointTests(unittest.TestCase):
    def test_delta_reader_preserves_old_parts_when_writer_chunk_size_changes(self):
        import tempfile,json
        from pathlib import Path
        from unittest.mock import patch
        from research_v4 import crypto_supply_checkpoint as c
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=root/"store";store.mkdir()
            source=root/"state.json";dest=root/"restored.json"
            (store/"latest.json").write_text("{}")
            (store/"synthesis_context.json").write_text("{}")
            old={"rows":{f"k{i}":{"value":i,"text":"repeat"*50} for i in range(500)}}
            source.write_bytes(c.canonical(old)+b"\n")
            with patch.object(c,"require_capacity"),patch.object(c,"SPLIT_AT",8),patch.object(c,"ANCHOR_AT",9):
                c.pack(source,store)
                first=json.loads((store/"checkpoint.json").read_text())
                self.assertEqual(first["layout"],c.DELTA_LAYOUT)
                self.assertGreater(first["parts"][0]["file"]["bytes"],512)
                with patch.object(c,"SHARD_BYTES",512):
                    self.assertEqual(c.restore(store,dest),"SHA256_VERIFIED")
                    self.assertEqual(source.read_bytes(),dest.read_bytes())
                    old["rows"]["k0"]["value"]=12345
                    source.write_bytes(c.canonical(old)+b"\n")
                    c.pack(source,store)
                    self.assertEqual(c.restore(store,dest),"SHA256_VERIFIED")
                    self.assertEqual(source.read_bytes(),dest.read_bytes())

    def test_early_compression_keeps_exact_supply_evidence(self):
        import tempfile,json
        from pathlib import Path
        from unittest.mock import patch
        from research_v4 import crypto_supply_checkpoint as c
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=root/"store";store.mkdir()
            source=root/"state.json";dest=root/"restored.json"
            raw=c.canonical({"stats":{"observations":[{"n":i,"feature":"supply"} for i in range(50000)]}})+b"\n"
            self.assertGreater(len(raw),c.EARLY_DELTA_AT)
            self.assertLess(len(raw),c.SPLIT_AT)
            source.write_bytes(raw)
            (store/"latest.json").write_text("{}")
            (store/"synthesis_context.json").write_text("{}")
            with patch.object(c,"require_capacity"):
                c.pack(source,store)
                manifest=json.loads((store/"checkpoint.json").read_text())
                self.assertEqual(manifest["layout"],c.DELTA_LAYOUT)
                self.assertLess(sum(p["file"]["bytes"] for p in manifest["parts"]),len(raw)*.75)
                self.assertEqual(c.restore(store,dest),"SHA256_VERIFIED")
                self.assertEqual(dest.read_bytes(),raw)
                self.assertEqual(manifest["context"],c.descriptor(store/"synthesis_context.json"))

    def test_lossless_checkpoint_context_and_corruption(self):
        import tempfile,json,hashlib
        from pathlib import Path
        from unittest.mock import patch
        from research_v4 import crypto_supply_checkpoint as c
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=root/"store";store.mkdir()
            receipt={"observed_at":10000,"parent":None}
            receipt["hash"]=hashlib.sha256(c.canonical(receipt)).hexdigest()[:24]
            state={"schema":c.SUPPLY_SCHEMA,"last_batch_hash":receipt["hash"],"snapshots":{
                "fresh":{"seen":9999,"features":{"x":True}},"old":{"seen":1},"future":{"seen":10001}},
                "pending":{"do-not-delete":{"rule":"x"}},"stats":{"negative":[1]*1000,"positive":[2]*1000}}
            raw=c.canonical(state)+b"\n";source=root/"state.json";source.write_bytes(raw)
            (store/"latest.json").write_text("{}")
            (store/"receipt.json").write_bytes(c.canonical(receipt))
            context=c.project_context(state,10000,c.digest(source))
            self.assertEqual(set(context["snapshots"]),{"fresh"})
            (store/"synthesis_context.json").write_bytes(c.canonical(context))
            c.verify_receipt(receipt,state["last_batch_hash"])
            with patch.object(c,"require_capacity"),patch.object(c,"SPLIT_AT",8),patch.object(c,"ANCHOR_AT",9),patch.object(c,"SECTION_MIN",32),patch.object(c,"SHARD_BYTES",512):
                c.pack(source,store,"receipt.json")
                dest=root/"restored.json"
                self.assertEqual(c.restore(store,dest),"SHA256_VERIFIED")
                self.assertEqual(dest.read_bytes(),raw)
                self.assertFalse((store/"state.json").exists())
                manifest=json.loads((store/"checkpoint.json").read_text())
                self.assertEqual(manifest["layout"],c.DELTA_LAYOUT)
                (store/"synthesis_context.json").write_text("{}")
                with self.assertRaises(ValueError):c.restore(store,dest)

    def test_legacy_git_context_and_verified_projection(self):
        import tempfile,subprocess,hashlib
        from pathlib import Path
        from unittest.mock import patch
        from research_v4 import crypto_supply_checkpoint as c
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            store=root/c.ROOT;store.mkdir(parents=True)
            receipt={"observed_at":10000,"parent":None}
            receipt["hash"]=hashlib.sha256(c.canonical(receipt)).hexdigest()[:24]
            state={"schema":c.SUPPLY_SCHEMA,"last_batch_hash":receipt["hash"],
                   "snapshots":{"x":{"seen":9999}},"stats":{"never_sent_to_reader":[1,2,3]}}
            source=root/"state.json";source.write_bytes(c.canonical(state))
            (store/"state.json").write_bytes(source.read_bytes())
            (store/"receipt.json").write_bytes(c.canonical(receipt))
            (store/"latest.json").write_text("{}")
            # Exercise both paths using exact Git blobs, without network.
            def git(*args):
                return subprocess.check_output(["git","-C",str(root),*args],stderr=subprocess.DEVNULL)
            git("init","-q");git("add",c.ROOT);git("-c","user.name=test","-c","user.email=test@example.com","commit","-qm","legacy")
            ref=git("rev-parse","HEAD").decode().strip()
            def read(ref,path,limit=c.MAX_BYTES):
                raw=git("show",f"{ref}:{c.ROOT}{path}")
                if not 0<len(raw)<=limit:raise ValueError("size")
                return raw
            def exists(ref,path):
                return subprocess.run(["git","-C",str(root),"cat-file","-e",f"{ref}:{c.ROOT}{path}"],capture_output=True).returncode==0
            dest=root/"projection.json"
            with patch.object(c,"git_read",side_effect=read),patch.object(c,"git_exists",side_effect=exists),patch.object(c,"require_capacity"):
                c.context_git(ref,dest)
                legacy=dest.read_bytes()
                (store/"synthesis_context.json").write_bytes(legacy)
                c.pack(source,store,"receipt.json")
                git("add",c.ROOT);git("-c","user.name=test","-c","user.email=test@example.com","commit","-qm","packed")
                ref=git("rev-parse","HEAD").decode().strip()
                c.context_git(ref,dest)
                self.assertEqual(dest.read_bytes(),legacy)
                self.assertNotIn(b"never_sent_to_reader",legacy)

if __name__=="__main__":unittest.main()
