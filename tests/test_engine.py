import unittest
from radar.providers import Quote,FeedError,url_for,_parse,fetch_quote
from radar.engine import analyze
from radar.scan import scan

NOW=1780000000000
def q(v,b=100,ask=101,qty=20):
    return Quote(v,"BTC",b,ask,qty,qty,NOW,NOW,v)
class TestEngine(unittest.TestCase):
    def test_crossed(self):
        with self.assertRaises(FeedError):q("okx",100,99)
    def test_stale(self):
        with self.assertRaises(FeedError):Quote("okx","BTC",100,101,10,10,NOW-130000,NOW,"okx")
    def test_missing(self):
        self.assertFalse(analyze("BTC",[q("okx")])["trade_allowed"])
    def test_watch_only(self):
        x=analyze("BTC",[q("okx",100,100.1),q("binance",100,100.1)])
        self.assertEqual(x["status"],"WATCH_ONLY")
        self.assertFalse(x["trade_allowed"])
    def test_dislocation(self):
        x=analyze("BTC",[q("okx",100,100.1),q("binance",105,105.1)])
        self.assertEqual(x["status"],"CROSS_VENUE_DISLOCATION")
    def test_no_data(self):
        self.assertEqual(analyze("BTC",[])["status"],"NO_DATA")
    def test_urls(self):
        for v in ("binance","okx","bybit","bitget","gate","kraken","coinbase"):
            self.assertTrue(url_for(v,"BTC").startswith("https://"))
    def test_parse_binance(self):
        x=_parse("binance","BTC",{"bidPrice":"100","askPrice":"101","bidQty":"10","askQty":"20"},NOW)
        self.assertEqual(x.top_bid_usd,1000)
    def test_parse_okx(self):
        obj={"data":[{"instId":"BTC-USDT","bidPx":"100","askPx":"101","bidSz":"20","askSz":"20","ts":str(NOW)}]}
        self.assertEqual(_parse("okx","BTC",obj,NOW).venue,"okx")
    def test_binance_official_marketdata_host(self):
        self.assertIn("data-api.binance.vision",url_for("binance","BTC"))
        hits=[]
        def fake(url):
            hits.append(url)
            return {"bidPrice":"100","askPrice":"100.1","bidQty":"20","askQty":"20"}
        q=fetch_quote("binance","BTC",get=fake,clock=lambda:NOW)
        self.assertEqual(q.venue,"binance")
        self.assertIn("data-api.binance.vision",q.source)
        self.assertEqual(len(hits),1)
    def test_binance_secondary_host_if_public_unavailable(self):
        hits=[]
        def fake(url):
            hits.append(url)
            if "binance.vision" in url:raise FeedError("public host unavailable")
            return {"bidPrice":"100","askPrice":"100.1","bidQty":"20","askQty":"20"}
        q=fetch_quote("binance","BTC",get=fake,clock=lambda:NOW)
        self.assertIn("api.binance.com",q.source)
        self.assertEqual(len(hits),2)
    def test_kucoin_native_spot_exact_symbol_and_timestamp(self):
        obj={"code":"200000","data":{"tradeType":"SPOT","ts":NOW*1_000_000,
             "list":[{"symbol":"SOL-USDT","bestBidPrice":"100","bestAskPrice":"100.1",
                      "bestBidSize":"20","bestAskSize":"20"}]}}
        q=fetch_quote("kucoin","SOL",get=lambda u:obj,clock=lambda:NOW)
        self.assertEqual((q.venue,q.symbol,q.quote_currency,q.observed_ms),("kucoin","SOL","USDT",NOW))
        self.assertEqual(q.top_bid_usd,2000)
        self.assertIn("tradeType=SPOT&symbol=SOL-USDT",q.source)
        obj["data"]["list"][0]["symbol"]="ETH-USDT"
        with self.assertRaises(FeedError): _parse("kucoin","SOL",obj,NOW)
        obj["data"]["list"][0]["symbol"]="SOL-USDT"
        obj["data"]["tradeType"]="FUTURES"
        with self.assertRaises(FeedError): _parse("kucoin","SOL",obj,NOW)
        obj["data"]["tradeType"]="SPOT"
        obj["data"]["ts"]=(NOW-121000)*1_000_000
        with self.assertRaises(FeedError): _parse("kucoin","SOL",obj,NOW)
        obj["data"]["ts"]=NOW
        with self.assertRaises(FeedError): _parse("kucoin","SOL",obj,NOW)
    def test_htx_native_spot_requires_exact_channel_and_fresh_book(self):
        obj = {"status": "ok", "ch": "market.btcusdt.depth.step0",
               "tick": {"ts": NOW, "bids": [[43000, .2]], "asks": [[43001, .04]]}}
        q = fetch_quote("htx", "BTC", get=lambda url: obj, clock=lambda: NOW)
        self.assertEqual((q.venue, q.quote_currency, q.observed_ms), ("htx", "USDT", NOW))
        self.assertEqual((q.bid_qty, q.ask_qty), (.2, .04))
        self.assertIn("symbol=btcusdt", q.source)
        with self.assertRaises(FeedError):
            _parse("htx", "ETH", obj, NOW)
        with self.assertRaises(FeedError):
            _parse("htx", "BTC", obj, NOW + 120001)

    def test_extra_venues_v2_only(self):
        from radar.providers import VENUES
        from radar.research import v2_quotes
        from unittest.mock import patch
        self.assertNotIn("kucoin",VENUES)
        self.assertNotIn("htx",VENUES)
        with patch("radar.research.scan") as collect:
            v2_quotes(("SOL",))
            collect.assert_called_once_with(assets=("SOL",),venues=VENUES+("kucoin","htx"))
    def test_no_fake_fallback(self):
        def worker(v,a):raise FeedError("blocked")
        report=scan(assets=("BTC",),venues=("binance","okx"),worker=worker)
        self.assertEqual(report["assets"][0]["status"],"NO_DATA")
        self.assertEqual(len(report["failed_sources"]),2)
        self.assertEqual(report["snapshots"],[])
if __name__=="__main__":unittest.main()
