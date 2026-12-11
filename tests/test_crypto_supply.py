import unittest
from research_v4.crypto_supply import empty,run,feature_values,catalog,active,settle
from research_v4.crypto_supply_sources import market_rows,dex_pairs,goplus_values,solana_values,blockscout_values,protocol_values
from datetime import datetime,timezone

T=1800000000.
A="0x"+"1"*40;B="0x"+"2"*40;PAIR="0x"+"3"*40

def row(id,features,seen,price=1,source="COINGECKO"):
    return {"id":id,"asset":id,"source":source,"price":price,"seen":seen,"provider_time":seen,
            "liquidity":10000,"features":features,"identity":"PROVIDER_CRYPTO_ASSET_NOT_BENEFICIAL_OWNER"}

class CryptoSupply(unittest.TestCase):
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
if __name__=="__main__":unittest.main()
