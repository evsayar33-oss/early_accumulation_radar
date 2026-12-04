"""Offline behavior checks for the freshness recovery workflow."""
import io
import json
import os
import textwrap
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from radar.ledger import canonical, digest


class RecoveryTests(unittest.TestCase):
    def run_watchdog(self, age_minutes, active=False, weak=False, corrupt=False):
        workflow = (Path(__file__).resolve().parents[1] /
                    ".github/workflows/evidence_watchdog.yml").read_text()
        self.assertIn("Independent V2 evidence and freshness audit", workflow)
        script = workflow.split("python - <<'PY'\n", 1)[1].split("\n          PY", 1)[0]
        code = compile(textwrap.dedent(script), "watchdog", "exec")
        calls = []
        stamp = int(time.time()*1000) - age_minutes*60000

        row = {"scan_utc_ms":stamp, "prev_sha256":"GENESIS",
               "quote_health":[{"asset":a,"status":"INSUFFICIENT_VERIFIED_LIQUIDITY"
                                if weak and a=="SOL" else "WATCH_ONLY"} for a in ("BTC","ETH","SOL")],
               "candle_diagnostics":[{"asset":a,"status":"HYPOTHESIS_ONLY",
                                      "last_closed_bar_ms":stamp-60000} for a in ("BTC","ETH","SOL")],
               "zero_valid_candle_sources":False}
        row["sha256"]=digest(row)
        if corrupt:
            row["sha256"]="invalid"
        def show(cmd, **kwargs):
            if "observations/scan.jsonl" in cmd[-1]:
                if corrupt == 'malformed': return b'{broken'
                return (canonical(row)+"\n").encode()
            return json.dumps({"scan_utc_ms":stamp}).encode()

        class Response(io.BytesIO):
            status = 204

        def request(req, timeout):
            calls.append((req.get_method(), req.full_url))
            return Response(json.dumps({"total_count": int(active)}).encode())

        output = io.StringIO()
        with patch.dict(os.environ, {"GH_REPOSITORY":"test/repo","GH_TOKEN":"test"}), \
             patch("subprocess.run"), \
             patch("subprocess.check_output", side_effect=show), \
             patch("urllib.request.urlopen", side_effect=request), redirect_stdout(output):
            exec(code, {})
        return calls, output.getvalue()

    def test_stale_dispatch_does_not_claim_fresh(self):
        calls, log = self.run_watchdog(180)
        self.assertEqual(len([c for c in calls if c[0] == "POST"]), 3)
        self.assertIn("RECOVERY_PENDING", log)
        self.assertNotIn("EVIDENCE_FRESHNESS_OK", log)

    def test_active_producer_is_not_dispatched_again(self):
        calls, log = self.run_watchdog(180, active=True)
        self.assertTrue(calls)
        self.assertFalse(any(c[0] == "POST" for c in calls))
        self.assertIn("RECOVERY_ALREADY_ACTIVE", log)

    def test_fresh_no_remote_dispatch(self):
        calls, log = self.run_watchdog(20)
        self.assertFalse(calls)
        self.assertIn("EVIDENCE_FRESHNESS_OK", log)

    def test_fresh_weak_quotes_not_healthy_or_immediately_retried(self):
        calls, log = self.run_watchdog(5, weak=True)
        self.assertFalse(calls)
        self.assertIn("EVIDENCE_QUALITY_DEGRADED", log)
        self.assertNotIn("EVIDENCE_FRESHNESS_OK", log)

    def test_weak_quotes_retry_once_next_sample_due(self):
        calls, log = self.run_watchdog(31, weak=True)
        posts = [url for method,url in calls if method=="POST"]
        self.assertEqual(len(posts),1)
        self.assertIn("/research_v2.yml/dispatches", posts[0])
        self.assertIn("RECOVERY_PENDING", log)

    def test_bad_chain_fails_without_rewriting(self):
        with self.assertRaisesRegex(SystemExit,"EVIDENCE_INTEGRITY_FAILED"):
            self.run_watchdog(5, corrupt=True)

    def test_malformed_v2_evidence_is_not_dispatched(self):
        with self.assertRaisesRegex(SystemExit,"EVIDENCE_INTEGRITY_FAILED"):
            self.run_watchdog(5, corrupt="malformed")
