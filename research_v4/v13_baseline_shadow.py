"""Separate EAR V13 1x research shadow. Never changes the hashed V13 protocols."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path

from radar.ledger import canonical, digest, read_verify
from research_v4 import v13_profitability as equity, v13_crypto_profit as crypto
from research_v4.pattern_learner import append_sealed

SCHEMA="EAR.v13_base_cost_shadow.v1"
PERMISSIONS={"research_only":True,"trade_authorized":False,"paper_approved":False,"live_allowed":False}


def variants(rows, costs, evaluator, key, since=None, before=None):
    """Reuse the original allocation, matched controls and evidence gates.
    Original 'stress' block calculation receives the chosen scenario itself, so
    the same lower-bound criterion applies without imposing extra friction.
    """
    base=[dict(x,**{key:x["net_pct"]}) for x in rows]
    stress=[dict(x,**{"net_pct":x["net_pct"]-costs[x["id"]],
                      key:x["net_pct"]-costs[x["id"]]}) for x in rows]
    return (evaluator(base,since=since,before=before),
            evaluator(stress,since=since,before=before))


def first_seen_range(mode, start, end):
    return ((crypto.ms(start),crypto.ms(end)) if mode=="crypto"
            else (equity.timestamp(start),equity.timestamp(end)))


def advance(path, now, duration, grace, upstream, exams, native_ids, *, method_sha=None, allow_new=True):
    """Register every qualified identity once; count only later first-seen observations."""
    old=read_verify(path)
    protocol=method_sha or hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    freeze_id=lambda key:digest([SCHEMA,protocol,upstream,key])
    active={}
    terminal={}
    for x in old:
        if x.get("schema")!=SCHEMA or any(x.get(k) is not v for k,v in PERMISSIONS.items()):
            raise ValueError("BASE_SHADOW_SCHEMA_OR_PERMISSION_VIOLATION")
        if x["kind"]=="freeze":
            expected=digest([SCHEMA,x["protocol_sha"],x["upstream_versions"],x["key"]])
            if x["id"]!=expected or x["id"] in active:
                raise ValueError("BASE_SHADOW_DUPLICATE_OR_INVALID_FREEZE")
            if equity.timestamp(x["created_utc"])>now:
                raise ValueError("BASE_SHADOW_CLOCK_REWIND")
            active[x["id"]]=x
        elif x["kind"]=="decision":
            if x["hypothesis_id"] in terminal or x["hypothesis_id"] not in active:
                raise ValueError("BASE_SHADOW_DUPLICATE_OR_UNLINKED_DECISION")
            terminal[x["hypothesis_id"]]=x
        else:raise ValueError("BASE_SHADOW_UNKNOWN_EVENT")
    qualified=[]
    pending=[]
    new=[]
    now_ms=int(now.timestamp()*1000)
    for key, evaluate in exams.items():
        key=list(key)
        base,stress,passes=evaluate()
        eid=freeze_id(key)
        k=tuple(key)
        if passes(base):
            qualified.append({"key":key,"baseline_1x":base,"stress_2x":stress,
                              "already_native_forward":k in native_ids})
        if eid in terminal:
            continue
        if eid not in active:
            if not allow_new or k in native_ids or not passes(base):
                continue
            start=now.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
            rec={"schema":SCHEMA,"kind":"freeze","id":eid,"key":key,
                 "protocol_sha":protocol,"upstream_versions":upstream,
                 "created_utc":now.isoformat(),"start_utc":start.isoformat(),
                 "end_utc":(start+timedelta(days=duration)).isoformat(),
                 "discovery_1x":base,"discovery_2x_diagnostic":stress,**PERMISSIONS}
            active[eid]=rec
            new.append(rec)
        lock=active[eid]
        if k in native_ids:
            # Native V13 may qualify the same rule on a later cycle. Do not
            # operate two independent lanes on a now-duplicated identity.
            pending.append({"id":eid,"key":key,"status":"OBSERVATION_SHARED_WITH_NATIVE_V13"})
            continue
        if now>=equity.timestamp(lock["end_utc"])+timedelta(days=grace):
            base,stress,passes=evaluate(lock["start_utc"],lock["end_utc"])
            rec={"schema":SCHEMA,"kind":"decision","id":digest([eid,"decision"]),
                 "hypothesis_id":eid,"status":"BASE_1X_FORWARD_REPLICATED_RESEARCH_ONLY" if passes(base)
                 else "BASE_1X_FORWARD_NOT_REPLICATED_OR_INSUFFICIENT",
                 "baseline_1x":base,"stress_2x_diagnostic":stress,
                 "asof_utc":now.isoformat(),**PERMISSIONS}
            terminal[eid]=rec
            new.append(rec)
        else:
            pending.append({"id":eid,"key":key,"status":"WAITING_POST_REGISTRATION_EXACT_MARKS",
                            "start_utc":lock["start_utc"],"end_utc":lock["end_utc"]})
    pending += [{"id":x["id"],"key":x["key"],"status":"PAUSED_METHODOLOGY_DRIFT"}
                for x in active.values() if x["id"] not in terminal
                and (x["protocol_sha"]!=protocol or x["upstream_versions"]!=upstream)]
    if new:
        append_sealed(path,new,now_ms)
    return {"schema":SCHEMA,"asof_utc":now.isoformat(),
            "upstream_versions":upstream,"protocol_sha":protocol,"eligible_1x_candidates":qualified,
            "registered_total":len(active),"new_registrations":sum(x["kind"]=="freeze" for x in new),
            "completed_total":len(terminal),"new_decisions":[x for x in new if x["kind"]=="decision"],
            "active":pending,"new_registration_allowed_by_source":allow_new,
            "cost_scenario_note":"Each metric uses its enclosing named scenario, including legacy-named block fields.",
            "cost_is_model_not_fill":True,**PERMISSIONS}


def equity_exams(archive, market, now, version):
    costs={x["id"]:x["round_trip_cost_proxy_pct"] for x in archive["observations"]}
    exams={}
    def exam(rows, rule, horizon):
        def run(start=None,end=None):
            bounds=first_seen_range("equity",start,end) if start is not None else (None,None)
            a,b=variants(rows,costs,lambda values,**kwargs:equity.summarize(values,rule,horizon,**kwargs),
                         "stressed_net_pct",*bounds)
            return a,b,lambda x:x["passes_fixed_research_gates"]
        return run
    for h in equity.HORIZONS:
        rows=equity.mature_rows(archive,market,h,now,version)
        for rule in equity.RULES:
            exams[(rule,h)]=exam(rows,rule,h)
    return exams


def crypto_exams(state, now, version):
    signals=read_verify(state/"observations.jsonl")
    outcomes=read_verify(state/"outcomes.jsonl")
    exact=[x for x in outcomes if x["status"]=="FUTURE_SNAPSHOT_MARK_ONLY"]
    times={s["id"]:crypto.ms(s["observed_utc"]) for s in signals}
    by_horizon={}
    for x in exact:
        t=times[x["signal_id"]]
        start,end=crypto.ms(x["entry_snapshot_utc"]),crypto.ms(x["exit_snapshot_utc"])
        c=x["model_total_friction_pct"]
        if not (t<start<end<=int(now.timestamp()*1000) and math.isfinite(c) and c>0
                and abs(x["gross_long_pct"]-c-x["modeled_net_long_pct"])<.000005
                and abs(x["gross_short_pct"]-c-x["modeled_net_short_pct"])<.000005):
            raise ValueError("CRYPTO_BASE_SHADOW_INVALID_MATCHED_OUTCOME")
        by_horizon.setdefault(x["horizon_minutes"],{})[x["signal_id"]]=c
    def exam(rows, rule, direction, h):
        def run(start=None,end=None):
            bounds=first_seen_range("crypto",start,end) if start is not None else (None,None)
            a,b=variants(rows,by_horizon.get(h,{}),
                         lambda values,**kwargs:crypto.candidate_summary(values,rule,direction,h,**kwargs),
                         "stressed_pct",*bounds)
            return a,b,lambda x:x["fixed_costed_research_gates_pass"]
        return run
    exams={}
    for h in crypto.HORIZONS_MIN:
        for direction in crypto.DIRECTIONS:
            rows=crypto.evidence_rows(signals,outcomes,version,h,direction)
            for rule in crypto.RULES:
                exams[(rule,direction,h)]=exam(rows,rule,direction,h)
    return exams


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode",choices=("equity","crypto"),required=True)
    parser.add_argument("--source",type=Path)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--native-report",type=Path)
    args=parser.parse_args()
    state=args.state
    now=datetime.now(timezone.utc)
    results={}
    if args.mode=="equity":
        upstream={"source_v12":equity.v12_method_hash(),"v13":equity.method_hash()}
        for market in equity.MARKETS:
            archive=equity.assert_source(args.source,market,now)
            native={(x["rule"],x["horizon_sessions"]) for x in read_verify(state/market/"frozen.jsonl")
                    if x["methodology_sha256"]==upstream["v13"] and x["v12_methodology_sha256"]==upstream["source_v12"]}
            results[market]=advance(state/market/"baseline_1x"/"ledger.jsonl",now,equity.TRIAL_DAYS,
                                    equity.TRIAL_GRACE_DAYS,upstream,
                                    equity_exams(archive,market,now,upstream["source_v12"]),native)
    else:
        upstream={"v13_crypto":crypto.method_hash()}
        native_report=json.loads(args.native_report.read_text()) if args.native_report else {}
        freshness=native_report.get("source_status")=="FRESH_V8_RESEARCH_OBSERVATIONS"
        if native_report.get("methodology_sha256")!=upstream["v13_crypto"]:
            raise ValueError("BASE_SHADOW_NATIVE_V13_REPORT_MISMATCH")
        native={(x["rule"],x["direction"],x["horizon_minutes"]) for x in read_verify(state/"frozen.jsonl")
                if x["methodology_sha256"]==upstream["v13_crypto"]}
        results["CRYPTO"]=advance(state/"baseline_1x"/"ledger.jsonl",now,crypto.TRIAL_DAYS,
                                  crypto.TRIAL_GRACE_DAYS,upstream,
                                  crypto_exams(state,now,upstream["v13_crypto"]),native,allow_new=freshness)
    result={"schema":SCHEMA,"results":results,**PERMISSIONS}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(canonical(result)+"\n",encoding="utf-8")
    print("V13_BASELINE_SHADOW "+canonical({m:{"qualified":len(v["eligible_1x_candidates"]),
                                             "new":v["new_registrations"],"active":len(v["active"])}
                                             for m,v in results.items()}))


if __name__=="__main__":
    main()
