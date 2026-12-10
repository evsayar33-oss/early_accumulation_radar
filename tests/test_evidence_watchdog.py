"""Offline behavior checks for evidence assessment and dispatch."""
import io
import json
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from radar import watchdog
from radar.ledger import canonical, digest

NOW = datetime(2026, 12, 4, 17, tzinfo=timezone.utc)
NOW_MS = int(NOW.timestamp() * 1000)
ASSETS = ("BTC", "ETH", "SOL")


def ledger(age, *, weak=False, candles=True, corrupt=False, failed_sources=None):
    stamp = NOW_MS - age * watchdog.MINUTE_MS
    row = {
        "scan_utc_ms": stamp,
        "prev_sha256": "GENESIS",
        "quote_health": [{"asset": a, "status": "INSUFFICIENT_VERIFIED_LIQUIDITY"
                          if weak and a == "SOL" else "WATCH_ONLY"} for a in ASSETS],
        "candle_diagnostics": [{"asset": a, "status": "HYPOTHESIS_ONLY",
                                 "last_closed_bar_ms": stamp - 60_000} for a in ASSETS] if candles else [],
        "zero_valid_candle_sources": not candles,
    }
    if failed_sources is not None:
        row["failed_source_count"] = failed_sources
    row["sha256"] = "invalid" if corrupt else digest(row)
    return (canonical(row) + "\n").encode()


class Assessments(unittest.TestCase):
    def test_workflow_uses_module_and_publishes_health(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    ".github/workflows/evidence_watchdog.yml").read_text()
        self.assertIn("Independent V2 evidence and freshness audit", workflow)
        self.assertIn("python -m radar.watchdog", workflow)
        self.assertIn("out/watchdog_health.json", workflow)

    def test_fresh_weak_quotes_do_not_dispatch_even_after_next_sample_due(self):
        for age in (5, 31, 120):
            result = watchdog.assess("V2", ledger(age, weak=True), NOW_MS)
            self.assertEqual(result["status"], "QUOTE_QUALITY_DEGRADED")
            self.assertFalse(result["recovery_due"])
            self.assertEqual(result["quote_status_by_asset"]["SOL"], "INSUFFICIENT_VERIFIED_LIQUIDITY")

    def test_degraded_quotes_with_source_errors_retry_when_next_sample_is_due(self):
        for age, due in ((29, False), (30, True)):
            result = watchdog.assess("V2", ledger(age, weak=True, failed_sources=6), NOW_MS)
            self.assertEqual(result["status"], "QUOTE_QUALITY_DEGRADED")
            self.assertEqual(result["failed_source_count"], 6)
            self.assertEqual(result["recovery_due"], due)

    def test_rate_of_capture_is_distinct_from_candle_outage(self):
        early = watchdog.assess("V2", ledger(29, candles=False), NOW_MS)
        self.assertEqual(early["status"], "CANDLE_SOURCE_DEGRADED")
        self.assertFalse(early["recovery_due"])
        self.assertTrue(watchdog.assess("V2", ledger(30, candles=False), NOW_MS)["recovery_due"])
        stale = watchdog.assess("V2", ledger(121, weak=True), NOW_MS)
        self.assertEqual(stale["status"], "EVIDENCE_STALE")
        self.assertTrue(stale["recovery_due"])

    def test_corruption_in_each_ledger_and_unreadable_refs_do_not_dispatch(self):
        for content in (ledger(181, corrupt=True), b"{bad", b"[]"):
            with patch.object(watchdog, "read_ledger", return_value=content), patch.object(watchdog, "recover") as send:
                result = watchdog.check_targets("test/repo", "test", "main", NOW_MS)
            self.assertEqual({row["status"] for row in result.values()}, {"EVIDENCE_INTEGRITY_FAILED"})
            send.assert_not_called()
        with patch.object(watchdog, "read_ledger", side_effect=subprocess.TimeoutExpired("git", 1)), \
                patch.object(watchdog, "recover") as send:
            result = watchdog.check_targets("test/repo", "test", "main", NOW_MS)
        self.assertEqual({row["status"] for row in result.values()}, {"EVIDENCE_UNREADABLE"})
        send.assert_not_called()

    def test_only_confirmed_missing_branch_can_bootstrap(self):
        ref = subprocess.CompletedProcess("git", 2)
        with patch.object(watchdog.subprocess, "run",
                          side_effect=[subprocess.CalledProcessError(128, "git"), ref]):
            self.assertIsNone(watchdog.read_ledger("missing", "ledger.jsonl"))
        result = watchdog.assess("V3 PAPER", None, NOW_MS)
        self.assertEqual(result["status"], "BRANCH_MISSING")
        self.assertTrue(result["recovery_due"])


class Dispatch(unittest.TestCase):
    def run_recovery(self, runs):
        calls = []

        class Response(io.BytesIO):
            status = 204

        def request(req, timeout):
            calls.append(req)
            return Response(json.dumps({"workflow_runs": runs}).encode())

        with patch.object(watchdog, "urlopen", side_effect=request):
            result = watchdog.recover("research_v2.yml", "test/repo", "test", "main", NOW_MS)
        return result, calls

    def test_running_job_and_recent_offcycle_dispatch_prevent_duplicates(self):
        for run, reason in [
            ({"status": "pending"}, "ALREADY_ACTIVE"),
            ({"status": "completed", "event": "workflow_dispatch",
              "created_at": (NOW - timedelta(minutes=45)).isoformat()}, "COOLDOWN"),
        ]:
            with self.subTest(reason=reason):
                result, calls = self.run_recovery([run])
                self.assertEqual(result, reason)
                self.assertEqual([x.get_method() for x in calls], ["GET"])

    def test_dispatch_after_cooldown_without_claiming_recovery(self):
        result, calls = self.run_recovery([{"status": "completed", "event": "workflow_dispatch",
                                           "created_at": (NOW - timedelta(minutes=90)).isoformat()}])
        self.assertEqual(result, "DISPATCHED")
        self.assertEqual([x.get_method() for x in calls], ["GET", "POST"])
        self.assertEqual(json.loads(calls[-1].data), {"ref": "main"})

    def test_recovery_attempt_result_preserves_stale_status(self):
        with patch.object(watchdog, "read_ledger", return_value=ledger(180)), \
                patch.object(watchdog, "recover", return_value="DISPATCHED") as send:
            result = watchdog.check_targets("test/repo", "test", "main", NOW_MS)
        self.assertEqual(send.call_count, 3)
        self.assertTrue(all(row["status"] == "EVIDENCE_STALE" and row["recovery"] == "DISPATCHED"
                            for row in result.values()))


class IndependentAuditRecovery(unittest.TestCase):
    def test_only_new_healthy_sample_after_failed_audit(self):
        stamp = int(datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp()*1000)
        result = {'status':'HEALTHY','recovery_due':False,'latest_scan_utc_ms':stamp+1}
        run = {'status':'completed','conclusion':'failure','updated_at':'2026-12-10T00:00:00Z'}
        self.assertTrue(watchdog.audit_retry_eligible(result,run))
        self.assertFalse(watchdog.audit_retry_eligible({**result,'latest_scan_utc_ms':stamp},run))
        self.assertFalse(watchdog.audit_retry_eligible({**result,'status':'EVIDENCE_STALE'},run))
        self.assertFalse(watchdog.audit_retry_eligible(result,{**run,'conclusion':'success'}))
        self.assertFalse(watchdog.audit_retry_eligible(result,{**run,'status':'in_progress'}))
        self.assertFalse(watchdog.audit_retry_eligible(result,{**run,'updated_at':'bad'}))

    def test_only_specific_evidence_step_failure(self):
        job = {'name':'verify','conclusion':'failure','steps':[{'name':'Fetch independent state branch without modifying it','conclusion':'failure'}]}
        self.assertTrue(watchdog.failed_evidence_step([job]))
        self.assertFalse(watchdog.failed_evidence_step([job,job]))
        self.assertFalse(watchdog.failed_evidence_step([{**job,'steps':[{'name':'Test validators offline','conclusion':'failure'}]}]))
        self.assertFalse(watchdog.failed_evidence_step([{**job,'steps':[{'name':'Check Telegram bot/chat availability (no unsolicited message)','conclusion':'failure'}]}]))

    def test_verified_fresh_v2_wakes_read_only_audit_not_producer(self):
        with patch.object(watchdog, 'read_ledger', return_value=ledger(5)), \
                patch.object(watchdog, 'recover_independent_audit', return_value='DISPATCHED') as audit, \
                patch.object(watchdog, 'recover') as producer:
            result = watchdog.check_targets('test/repo', 'test', 'main', NOW_MS)
        self.assertEqual(result['V2']['independent_audit_recovery'], 'DISPATCHED')
        self.assertEqual(result['V2']['status'], 'HEALTHY')
        audit.assert_called_once()
        producer.assert_not_called()

    def test_read_only_dispatch_requires_new_valid_evidence_failure(self):
        result = {'status':'HEALTHY','recovery_due':False,'latest_scan_utc_ms':NOW_MS}
        run = {'id':12,'head_branch':'main','status':'completed','conclusion':'failure',
               'updated_at':(NOW-timedelta(minutes=2)).isoformat()}
        job = {'name':'verify','conclusion':'failure','steps':[{'name':'Fetch independent state branch without modifying it','conclusion':'failure'}]}
        for state, step, expected in [('active',job,'DISPATCHED'),('disabled_manually',job,'AUDIT_NOT_ACTIVE'),
                                      ('active',{**job,'steps':[]},'AUDIT_NON_DATA_FAILURE')]:
            values = [{'state':state}, {'workflow_runs':[run]}, {'total_count':1,'jobs':[step]}]
            with patch.object(watchdog,'urlopen',side_effect=[io.BytesIO(json.dumps(x).encode()) for x in values]), \
                    patch.object(watchdog,'recover',return_value='DISPATCHED') as send:
                self.assertEqual(watchdog.recover_independent_audit(result,'test/repo','test','main',NOW_MS),expected)
            self.assertEqual(send.call_count, int(expected=='DISPATCHED'))

