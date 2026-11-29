"""LEGACY ARCHIVE ONLY: not called by current V18 strategy research.

Per-symbol prospective watches; no new acceptance gate or real orders."""
from collections import defaultdict
from research_v4 import v18_asset_coverage as coverage
from radar.ledger import digest

DAY=86400000
MIN_DAYS=90
MAX_DAYS=180
MIN_WINDOWS=24
MIN_ACTIVE=12

def restore(batches):
    registered={};decisions={}
    for batch in batches:
        for r in batch.get("asset_forward_new",[]):
            if r["id"] in registered or r["id"]!=digest([coverage.VERSION,"asset-forward",r["rule"],r["venue"]]):
                raise ValueError("ASSET_FORWARD_ID")
            registered[r["id"]]=r
        for r in batch.get("asset_forward_decisions",[]):
            if r["id"] not in registered or r["id"] in decisions:raise ValueError("ASSET_FORWARD_DECISION")
            decisions[r["id"]]=r
    return registered,decisions

def run(old,scans,observations,settlements,asof,costs):
    registered,decisions=restore(old);new=[];completed=[];active=[]
    for scan in scans:
        for r in scan.get("forward_proposals",[]):
            if r["id"] not in registered:
                registered[r["id"]]=r;new.append(r)
    grouped=defaultdict(list)
    for i,row in observations.items():
        outcome=settlements.get(i)
        if row["kind"]=="FIRST_SEEN" and outcome and outcome["status"]=="COMPLETE_MARK_ONLY" and outcome["entry"]>row["seen"]:
            grouped[row["market"],row["symbol"],row["venue"]].append({**row,"outcome":outcome})
    for i,r in registered.items():
        if i in decisions:continue
        rule=r["rule"]
        matching=[row for row in grouped[rule["market"],rule["symbol"],r["venue"]]
                  if r["registered_ms"]<row["seen"]<r["registered_ms"]+MAX_DAYS*DAY]
        windows=coverage.window_rows(matching,rule)
        stats=coverage.fold_stats(windows,costs[rule["market"]])
        sufficient=stats["windows"]>=MIN_WINDOWS and stats["active"]>=MIN_ACTIVE
        days=(asof-r["registered_ms"])/DAY
        done=days>=MIN_DAYS and sufficient or days>=MAX_DAYS+30
        status="OBSERVING_PROSPECTIVE" if not done else "INSUFFICIENT_FORWARD_EVIDENCE" if not sufficient else (
            "POSITIVE_FORWARD_RESEARCH_ONLY" if stats["mean_active_stress"]>0 and stats["excess"]>0 else "FORWARD_NOT_REPLICATED")
        summary={"id":i,"rule":rule,"venue":r["venue"],"registered_ms":r["registered_ms"],"asof_ms":asof,
                 "status":status,"stats":stats,"minimum_days":MIN_DAYS,"max_observation_days":MAX_DAYS,
                 "paper_approved":False,"trade_authorized":False}
        if done:completed.append(summary)
        else:active.append(summary)
    return new,completed,active

def active_keys(batches):
    registered,decisions=restore(batches)
    return {k for i,r in registered.items() if i not in decisions for k,_ in r["rule"]["terms"]}

def active_crypto(batches,asof):
    registered,decisions=restore(batches)
    syms=sorted({r["rule"]["symbol"] for i,r in registered.items() if i not in decisions and r["rule"]["market"]=="CRYPTO"})
    if not syms:return []
    offset=(asof//(2*3600000))%len(syms)
    return syms[offset:]+syms[:offset]

def preferred_venues(batches,asof):
    registered,decisions=restore(batches)
    options=defaultdict(set)
    for i,r in registered.items():
        if i not in decisions and r["rule"]["market"]=="CRYPTO":
            options[r["rule"]["symbol"]].add(r["venue"])
    # Distinct venue watches of one symbol receive alternating source turns.
    return {sym:sorted(venues)[(asof//(2*3600000))%len(venues)] for sym,venues in options.items()}
