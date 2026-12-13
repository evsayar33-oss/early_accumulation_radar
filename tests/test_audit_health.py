import unittest,tempfile,subprocess,sys,json
from pathlib import Path
from radar.ledger import append,read_verify,iter_verify
from unittest.mock import patch
from radar.audit import audit
from radar.telegram_health import validate, _call
from urllib.error import URLError, HTTPError
from io import BytesIO
from radar.providers import Quote
from radar.engine import analyze
from radar.tape import parse as parse_tape

T=1794849423713
def sample(ts=T):
    return {"schema":"EAR.research.v2","scan_utc_ms":ts,
      "quotes":{"assets":[{"asset":a,"status":"WATCH_ONLY","trade_allowed":False} for a in ("BTC","ETH","SOL")],
                "failed_sources":[]},"sampled_tape":[],
      "candle_diagnostics":[{"asset":a,"status":"HYPOTHESIS_ONLY","last_closed_bar_ms":ts-60000} for a in ("BTC","ETH","SOL")],
      "errors":[],"zero_valid_candle_sources":False}
class Integrity(unittest.TestCase):
    def test_streaming_append_and_audit_keep_exact_gap_history(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"state.jsonl"
            with patch.object(Path,"read_text",side_effect=AssertionError("whole-file read")):
                for i in range(13):
                    append(sample(T+i*60*60000),p)
                result=audit(p,now_ms=T+12*60*60000+1000)
                self.assertEqual(len(list(iter_verify(p))),13)
            self.assertEqual(result["entries"],13)
            self.assertEqual(result["prior_gap_count"],12)
            self.assertEqual(len(result["prior_gaps"]),10)
            self.assertEqual(result["prior_gaps"][0]["from_ms"],T+2*60*60000)
            self.assertEqual(result["prior_gaps"][-1]["to_ms"],T+12*60*60000)
            self.assertTrue(result["ok"])
            self.assertFalse(result["trade_allowed"])

    def test_streaming_append_refuses_corrupt_tail_without_writing(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"state.jsonl"
            append(sample(),p);append(sample(T+60000),p)
            with p.open("a",encoding="utf8") as stream:
                stream.write("{}\n")
            before=p.read_bytes()
            with self.assertRaises(ValueError):
                append(sample(T+120000),p)
            with self.assertRaises(ValueError):
                audit(p,now_ms=T+120000)
            self.assertEqual(p.read_bytes(),before)

    def test_two_entries_full_chain_and_gap(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"state.jsonl"
            append(sample(),p);append(sample(T+100*60000),p)
            result=audit(p,now_ms=T+101*60000)
            self.assertTrue(result["ok"]);self.assertTrue(result["chain_valid"])
            self.assertEqual(result["entries"],2);self.assertEqual(result["prior_gap_count"],1)
            self.assertFalse(result["trade_allowed"])
    def test_weak_quote_is_degraded_but_candles_are_good(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"state.jsonl";row=sample()
            row["quotes"]["assets"][1]["status"]="INSUFFICIENT_VERIFIED_LIQUIDITY"
            append(row,p)
            result=audit(p,now_ms=T+2000)
            self.assertFalse(result["ok"])
            self.assertTrue(result["candle_observation_ok"])
            self.assertFalse(result["quote_quality_ok"])
            self.assertEqual(result["unhealthy_quote_assets"],["ETH"])
            self.assertFalse(result["trade_allowed"])
    def test_cli_allows_only_quote_degradation_not_staleness(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"state.jsonl";output=Path(d)/"health.json"
            row=sample();row["quotes"]["assets"][1]["status"]="INSUFFICIENT_VERIFIED_LIQUIDITY"
            append(row,p)
            # Historical timestamp is stale relative to today: CLI must refuse to mask it.
            cmd=[sys.executable,"-m","radar.audit","--ledger",str(p),
                 "--allow-quote-degraded","--output",str(output)]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,2)
            self.assertFalse(json.loads(output.read_text())["candle_observation_ok"])
    def test_corrupt_historical_chain_fails(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"state.jsonl";append(sample(),p)
            p.write_text(p.read_text().replace("WATCH_ONLY","ALTERED"))
            with self.assertRaises(ValueError):audit(p,now_ms=T+2000)
    def test_expired_fails(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"state.jsonl";append(sample(),p)
            self.assertFalse(audit(p,now_ms=T+125*60000)["ok"])
    def test_usd_excluded_from_usdt_crossvenue(self):
        def q(v,c):
            return Quote(v,"BTC",100,100.1,100,100,T,T,v,"SPOT",c)
        self.assertEqual(analyze("BTC",[q("coinbase","USD"),q("kraken","USD")])["status"],"INSUFFICIENT_VERIFIED_LIQUIDITY")
        self.assertEqual(analyze("BTC",[q("binance","USDT"),q("okx","USDT")])["status"],"WATCH_ONLY")
    def test_gate_spot_tape(self):
        records=[{"id":"12","create_time_ms":str(T-100),"price":"100","amount":"2",
                  "side":"buy","currency_pair":"BTC_USDT"}]
        result=parse_tape("gate","BTC",records,T)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].notional,200)
    def test_optional_telegram_not_configured(self):
        self.assertEqual(validate("",""),"NOT_CONFIGURED")
        with self.assertRaises(ValueError):validate("secret","")
    def test_telegram_probe_and_delivery_receipt(self):
        calls=[]
        def mock(token,method,params):
            calls.append(method)
            return {"is_bot":True} if method=="getMe" else {"id":"123"} if method=="getChat" else {"message_id":42}
        self.assertEqual(validate("secret","123",True,call=mock),"TEST_MESSAGE_ACCEPTED_BY_TELEGRAM")
        self.assertEqual(calls,["getMe","getChat","sendMessage"])
    def test_transient_read_retry_without_token_logging(self):
        calls=[];delays=[]
        def opener(request,timeout):
            calls.append(request)
            if len(calls)<3:raise URLError("secret")
            response=BytesIO(b'{"ok":true,"result":{"is_bot":true}}')
            response.status=200
            return response
        self.assertEqual(_call("secret","getMe",{},opener=opener,sleep=delays.append),{"is_bot":True})
        self.assertEqual(delays,[1,2])
        self.assertEqual(len(calls),3)

    def test_no_retry_after_ambiguous_send(self):
        calls=[]
        def opener(request,timeout):
            calls.append(request)
            raise TimeoutError("secret")
        with self.assertRaisesRegex(RuntimeError,"^TELEGRAM_NETWORK_UNREACHABLE$"):
            _call("secret","sendMessage",{},opener=opener,sleep=lambda _: self.fail("duplicate send"))
        self.assertEqual(len(calls),1)

    def test_permanent_auth_error_does_not_retry(self):
        def opener(request,timeout):
            raise HTTPError(request.full_url,403,"Forbidden",{},None)
        with self.assertRaisesRegex(RuntimeError,"^TELEGRAM_HTTP_403$"):
            _call("secret","getChat",{},opener=opener,sleep=lambda _: self.fail("retry forbidden"))

    def test_rate_limit_respects_retry_after(self):
        calls=[];delays=[]
        def opener(request,timeout):
            calls.append(request)
            if len(calls)==1:raise HTTPError(request.full_url,429,"Too Many Requests",{"Retry-After":"5"},None)
            response=BytesIO(b'{"ok":true,"result":{"id":"123"}}')
            response.status=200
            return response
        self.assertEqual(_call("secret","getChat",{},opener=opener,sleep=delays.append),{"id":"123"})
        self.assertEqual(delays,[5])

    def test_persistent_network_failure_stays_visible(self):
        def opener(request,timeout):
            raise URLError("secret")
        delays=[]
        with self.assertRaisesRegex(RuntimeError,"^TELEGRAM_NETWORK_UNREACHABLE$"):
            _call("secret","getMe",{},opener=opener,sleep=delays.append)
        self.assertEqual(delays,[1,2])

if __name__=="__main__":unittest.main()
