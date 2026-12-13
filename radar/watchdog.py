"""Read-only evidence checks and bounded dispatch of existing collectors."""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .audit import audit
from .ledger import read_verify
from research_v4.crypto_supply_checkpoint import context_git

MINUTE_MS = 60_000
MAX_AGE = 120 * MINUTE_MS
RECOVERY_COOLDOWN = 90 * MINUTE_MS
SUPPLY_RECOVERY_AGE = 150 * MINUTE_MS  # normal two-hour cadence + scheduler grace
V18_HANDOFF_GAP = 90 * MINUTE_MS
SUPPLY_WORKFLOW = "crypto_supply_research.yml"
V18_WORKFLOW = "v18_adaptive.yml"
SUPPLY_REF = "refs/heads/research/crypto-supply-evidence"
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


def recover(workflow, repo, token, branch, now_ms, *, verify_active=False, inputs=None):
    endpoint = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "Content-Type": "application/json", "X-GitHub-Api-Version": "2022-11-28"}
    if verify_active:
        with urlopen(Request(endpoint, headers=headers), timeout=15) as response:
            if json.load(response).get("state") != "active":
                return "WORKFLOW_NOT_ACTIVE"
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

    body = json.dumps({"ref": branch, **({"inputs": inputs} if inputs else {})}).encode()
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


def read_supply_context():
    # Match the production V18 authority: same evidence ref, fixed Git SHA,
    # receipt hash and manifest projection, never producer artifacts or code.
    subprocess.run(["git", "fetch", "--depth=1", "--no-tags", "origin", SUPPLY_REF],
                   check=True, capture_output=True, timeout=35)
    ref = subprocess.check_output(["git", "rev-parse", "FETCH_HEAD"], text=True, timeout=10).strip()
    if len(ref) != 40 or any(c not in "0123456789abcdef" for c in ref):
        raise ValueError("invalid supply source commit")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "supply.json"
        context_git(ref, path)
        return ref, json.loads(path.read_bytes())


def assess_supply(context, now_ms):
    projection = context["projection_asof"]
    if type(projection) not in (int, float) or not math.isfinite(projection):
        raise ValueError("invalid supply observation time")
    observed = math.ceil(projection * 1000)
    if observed <= 0 or observed > now_ms:
        raise ValueError("future or invalid supply observation time")
    age = now_ms - observed
    # Fresh publication alone is not evidence that an input is still usable.
    fresh = 0
    for row in context["snapshots"].values():
        seen = row.get("seen")
        if type(seen) in (int, float) and math.isfinite(seen):
            seen_ms = math.ceil(seen * 1000)
            fresh += 0 <= now_ms - seen_ms <= MAX_AGE
    status = ("EVIDENCE_STALE" if age > MAX_AGE else
              "HEALTHY" if fresh else "NO_FRESH_SUPPLY_SNAPSHOTS")
    return {"status": status, "age_minutes": round(age / MINUTE_MS, 1),
            "latest_scan_utc_ms": observed, "fresh_snapshots": fresh,
            "recovery_due": age > SUPPLY_RECOVERY_AGE}


def supply_handoff_due(previous, ref, now_ms):
    if not isinstance(previous, dict):
        return False
    if not str(previous.get("schema", "")).startswith("EAR.adaptive.v18."):
        return False
    prior_ref = previous.get("crypto_motor_synthesis", {}).get("supply_context", {}).get("source_commit")
    if prior_ref == ref:
        return False
    stamp = datetime.fromisoformat(previous["asof"])
    if stamp.utcoffset() is None:
        raise ValueError("invalid previous V18 clock")
    age = now_ms - math.ceil(stamp.timestamp() * 1000)
    return age >= V18_HANDOFF_GAP


def read_v18_receipt(repo, token):
    # The watchdog only needs the small published receipt. Do not fetch the
    # growing V18 evidence branch into the routine polling job.
    query = urlencode({"ref": "research/v18-adaptive-evidence"})
    url = f"https://api.github.com/repos/{repo}/contents/research_archive/v18/latest.json?{query}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    maximum = 2 * 1024 * 1024
    try:
        with urlopen(Request(url, headers=headers), timeout=15) as response:
            raw = response.read(maximum + 1)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if not 0 < len(raw) <= maximum:
        raise ValueError("V18_RECEIPT_CAPACITY")
    return json.loads(raw)


def check_supply(repo, token, branch, now_ms, *, completed_supply=False):
    try:
        ref, context = read_supply_context()
        result = assess_supply(context, now_ms)
        result["source_commit"] = ref
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError,
            subprocess.SubprocessError) as exc:
        # A missing ref, corrupt evidence, or outage is not confirmed stale.
        return {"status": "EVIDENCE_UNREADABLE", "error_type": type(exc).__name__}
    try:
        if result["recovery_due"] and not completed_supply:
            result["recovery"] = recover(SUPPLY_WORKFLOW, repo, token, branch, now_ms,
                                         verify_active=True)
        elif result["status"] == "HEALTHY":
            # A producer completion can occur just after V18 captured stale
            # input; normal watchdog wakes can reconsider once the gap is due.
            # The same immutable SHA and both cooldown locks still apply.
            prior = read_v18_receipt(repo, token)
            if supply_handoff_due(prior, ref, now_ms):
                result["recovery"] = recover(V18_WORKFLOW, repo, token, branch, now_ms,
                                             verify_active=True,
                                             inputs={"supply_handoff_commit": ref})
            else:
                result["recovery"] = "HANDOFF_NOT_DUE"
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError,
            subprocess.SubprocessError) as exc:
        result.update(recovery="RECOVERY_FAILED", error_type=type(exc).__name__)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    repo, token = os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"]
    branch, now_ms = os.environ["WATCHDOG_DEFAULT_BRANCH"], int(now.timestamp() * 1000)
    results = check_targets(repo, token, branch, now_ms)
    if os.environ.get("WATCHDOG_SUPPLY_MODE") in {"periodic", "producer"}:
        results["CRYPTO SUPPLY"] = check_supply(
            repo, token, branch, now_ms,
            completed_supply=os.environ["WATCHDOG_SUPPLY_MODE"] == "producer",
        )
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
