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


class RecoveryTests(unittest.TestCase):
    def run_watchdog(self, age_minutes, active=False):
        workflow = (Path(__file__).resolve().parents[1] /
                    ".github/workflows/evidence_watchdog.yml").read_text()
        self.assertIn("Independent V2 evidence and freshness audit", workflow)
        script = workflow.split("python - <<'PY'\n", 1)[1].split("\n          PY", 1)[0]
        code = compile(textwrap.dedent(script), "watchdog", "exec")
        calls = []
        stamp = int(time.time()*1000) - age_minutes*60000

        class Response(io.BytesIO):
            status = 204

        def request(req, timeout):
            calls.append((req.get_method(), req.full_url))
            return Response(json.dumps({"total_count": int(active)}).encode())

        output = io.StringIO()
        with patch.dict(os.environ, {"GH_REPOSITORY":"test/repo","GH_TOKEN":"test"}), \
             patch("subprocess.run"), \
             patch("subprocess.check_output", return_value=json.dumps({"scan_utc_ms":stamp}).encode()), \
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
