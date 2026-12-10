"""Read-only evidence checks and bounded dispatch of existing collectors."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .audit import audit
from .ledger import read_verify

MINUTE_MS = 60_000
MAX_AGE = 120 * MINUTE_MS
RECOVERY_COOLDOWN = 90 * MINUTE_MS
TARGETS = (
    ("V2", "paper/early-radar-v2", "observations/scan.jsonl", "research_v2.yml"),
    ("V3 PAPER", "paper/early-radar-nav", "paper_state/events.jsonl", "v3_paper.yml"),
    ("V8 PERP", "research/v8-perp-forward", "observations/perp/snapshots.jsonl", "perp_early_watch.yml"),
)
ERRORS = {"EVIDENCE_UNREADABLE", "EVIDENCE_INTEGRITY_FAILED", "RECOVERY_FAILED"}


def read_ledger(branch, path):
    ref = f"refs/heads/{branch}"
    try:
        subprocess.run(["git", "fetch", "--depth=1", "--no-tags", "origin", ref],
                       check=True, capture_output=True, timeout=35)
    except subprocess.CalledProcessError:
        exists = subprocess.run(["git", "ls-remote", "--exit-code", "--heads", "origin", ref],
                                capture_output=True, timeout=20)
        if exists.returncode == 2:
            return None
        raise
    return subprocess.check_output(["git", "show", f"FETCH_HEAD:{path}"], timeout=20,
                                   stderr=subprocess.PIPE)


def assess(label, raw, now_ms):
    if raw is None:
        return {"status": "BRANCH_MISSING", "recovery_due": True}
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "ledger.jsonl"
        path.write_bytes(raw)
        if label == "V2":
            health = audit(path, now_ms=now_ms, max_age_ms=MAX_AGE)
            stamp = health.get("latest_scan_utc_ms")
        else:
            rows = read_verify(path)
            stamp = rows[-1]["scan_utc_ms"] if rows else None
            health = {}
    if stamp is None:
        return {"status": "EVIDENCE_EMPTY", "recovery_due": True}
    age = now_ms - int(stamp)
    if age < -30_000:
        raise ValueError("future observation")
    result = {"status": "HEALTHY", "recovery_due": False, "age_minutes": round(age / MINUTE_MS, 1),
              "latest_scan_utc_ms": int(stamp)}
    if label == "V2":
        result.update(
            weak_quote_assets=health["unhealthy_quote_assets"],
            quote_status_by_asset=health["quote_status_by_asset"],
            missing_candle_assets=health["missing_candle_assets"],
            prior_gap_count=health["prior_gap_count"],
            failed_source_count=health["latest_failed_source_count"],
        )
    if age > MAX_AGE:
        result.update(status="EVIDENCE_STALE", recovery_due=True)
    elif label == "V2" and not health["candle_observation_ok"]:
        result.update(status="CANDLE_SOURCE_DEGRADED", recovery_due=age >= 30 * MINUTE_MS)
    elif label == "V2" and not health["quote_quality_ok"]:
        # Retry delayed samples with source failures, not ordinary thin books.
        result.update(status="QUOTE_QUALITY_DEGRADED", recovery_due=(
            age >= 30 * MINUTE_MS and bool(health["latest_failed_source_count"])
        ))
    return result


def recover(workflow, repo, token, branch, now_ms):
    endpoint = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "Content-Type": "application/json", "X-GitHub-Api-Version": "2022-11-28"}
    query = urlencode({"branch": branch, "per_page": 50})
    with urlopen(Request(f"{endpoint}/runs?{query}", headers=headers), timeout=15) as response:
        runs = json.load(response)["workflow_runs"]
    if any(run["status"] != "completed" for run in runs):
        return "ALREADY_ACTIVE"
    for run in runs:
        if run["event"] == "workflow_dispatch":
            created = datetime.fromisoformat(run["created_at"])
            elapsed = now_ms - int(created.timestamp() * 1000)
            if elapsed < RECOVERY_COOLDOWN:
                return "COOLDOWN"

    body = json.dumps({"ref": branch}).encode()
    # Do not retry an ambiguous POST. The next watchdog run rechecks the run list.
    request = Request(f"{endpoint}/dispatches", headers=headers, data=body, method="POST")
    with urlopen(request, timeout=15) as response:
        if response.status not in (200, 201, 202, 204):
            raise OSError("unexpected dispatch response")
    return "DISPATCHED"


def audit_retry_eligible(result, run):
    """Only a newer independently verified healthy sample can reopen a failed audit."""
    if result.get('status') != 'HEALTHY' or result.get('recovery_due') is not False:
        return False
    if run.get('status') != 'completed' or run.get('conclusion') != 'failure':
        return False
    try:
        finished = datetime.fromisoformat(run['updated_at'].replace('Z', '+00:00'))
        stamp = result['latest_scan_utc_ms']
        return (finished.tzinfo is not None and type(stamp) is int
                and stamp > int(finished.timestamp() * 1000))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False


def failed_evidence_step(jobs):
    """Do not retry code/test/notification failures as market data failures."""
    if not isinstance(jobs, list) or len(jobs) != 1:
        return False
    job = jobs[0]
    if job.get('name') != 'verify' or job.get('conclusion') != 'failure':
        return False
    steps = job.get('steps', [])
    return [s.get('name') for s in steps if s.get('conclusion') == 'failure'] == [
        'Fetch independent state branch without modifying it']


def recover_independent_audit(result, repo, token, branch, now_ms):
    workflow = 'audit_evidence.yml'
    root = f'https://api.github.com/repos/{repo}/actions'
    headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json',
               'X-GitHub-Api-Version': '2022-11-28'}
    def read(path):
        with urlopen(Request(root + path, headers=headers), timeout=15) as response:
            return json.load(response)
    endpoint = '/workflows/' + workflow
    # Manual disable is never overridden.
    if read(endpoint).get('state') != 'active':
        return 'AUDIT_NOT_ACTIVE'
    runs = read(endpoint + '/runs?' + urlencode({'branch': branch, 'per_page': 1}))['workflow_runs']
    if not runs or not audit_retry_eligible(result, runs[0]):
        return 'AUDIT_NOT_DUE'
    run = runs[0]
    if type(run.get('id')) is not int or run.get('head_branch') != branch:
        raise ValueError('invalid audit run identity')
    jobs = read(f"/runs/{run['id']}/jobs?per_page=10")
    if jobs.get('total_count') != 1 or not failed_evidence_step(jobs['jobs']):
        return 'AUDIT_NON_DATA_FAILURE'
    # Existing dispatch guard checks active runs and the 90-minute manual cooldown.
    # A new dispatch is not a successful independent audit receipt.
    return recover(workflow, repo, token, branch, now_ms)


def check_targets(repo, token, branch, now_ms):
    results = {}
    for label, evidence_branch, path, workflow in TARGETS:
        try:
            raw = read_ledger(evidence_branch, path)
        except (OSError, subprocess.SubprocessError) as exc:
            results[label] = {"status": "EVIDENCE_UNREADABLE", "error_type": type(exc).__name__}
            continue
        try:
            result = assess(label, raw, now_ms)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            results[label] = {"status": "EVIDENCE_INTEGRITY_FAILED", "error_type": type(exc).__name__}
            continue
        results[label] = result
        if result["recovery_due"]:
            try:
                result["recovery"] = recover(workflow, repo, token, branch, now_ms)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                result.update(recovery="RECOVERY_FAILED", error_type=type(exc).__name__)
        elif label == "V2" and result["status"] == "HEALTHY":
            try:
                result["independent_audit_recovery"] = recover_independent_audit(result, repo, token, branch, now_ms)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                result.update(independent_audit_recovery="AUDIT_RECOVERY_FAILED", audit_error_type=type(exc).__name__)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    results = check_targets(os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"],
                            os.environ["WATCHDOG_DEFAULT_BRANCH"], int(now.timestamp() * 1000))
    payload = {"observed_at": now.isoformat(), "targets": results, "trade_allowed": False}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    lines = ["| Evidence | Status | Age (min) | Recovery |", "|---|---|---:|---|"]
    for target, result in results.items():
        lines.append(f"| {target} | {result['status']} | {result.get('age_minutes', '-')} | {result.get('recovery', '-')} |")
    table = "\n".join(lines) + "\n"
    print(table, end="")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(table)
    return int(any(r["status"] in ERRORS or r.get("recovery") in ERRORS
                   or r.get("independent_audit_recovery") == "AUDIT_RECOVERY_FAILED"
                   for r in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
