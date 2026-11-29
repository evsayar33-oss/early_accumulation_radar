"""Frozen market-wide early-event strategies; never symbol-specific watches."""
from collections import defaultdict
from radar.ledger import digest

VERSION="EAR.strategy-forward.v1"
DAY=86400000
MIN_DAYS=30
MAX_DAYS=180
GRACE_DAYS=14

def transfer(rows,rule,predicate,cost):
    """Cross-asset early detection diagnostics (not a fill or approval).
    Equal weight by symbol so a single heavily sampled winner cannot dominate.
    """
    signals=defaultdict(list);early=defaultdict(list);correct=set();early_correct=set()
    population=set();early_hits=early_count=0
    for row in rows:
        flag=predicate(row["features"],rule)
        if flag is None:continue
        symbol=row["symbol"];population.add(symbol)
        if flag is not True:continue
        hit=row["outcome"]["label"]==rule["direction"]
        signed=row["outcome"]["gross_pct"]*(1 if rule["direction"]=="UP" else -1)-2*cost
        signals[symbol].append(signed)
        if hit:correct.add(symbol)
        move=row.get("prior_move_pct")
        if isinstance(move,(int,float)) and abs(move)<=3:
            early[symbol].append(signed);early_count+=1
            if hit:early_correct.add(symbol);early_hits+=1
    n=sum(map(len,signals.values()))
    means=[sum(v)/len(v) for v in early.values()]
    return {"population_symbols":len(population),"signal_symbols":len(signals),"correct_symbols":len(correct),
            "early_signal_symbols":len(early),"early_correct_symbols":len(early_correct),
            "early_signals":early_count,"early_correct":early_hits,
            "early_equal_weight_stress":sum(means)/len(means) if means else None,
            "max_symbol_signal_share":max(map(len,signals.values()))/n if n else None}

def qualifies(stats):
    t=stats.get("transfer",{})
    return ((stats.get("stress_mean") or 0)>0 and (stats.get("lift") or 0)>1
            and t.get("early_correct_symbols",0)>=2 and (t.get("early_equal_weight_stress") or 0)>0)

def restore(batches):
    registered={};decisions={}
    for batch in batches:
        for r in batch.get("strategy_forward_new",[]):
            if r["id"] in registered or r["id"]!=digest([VERSION,r["rule_id"]]) or "symbol" in r["rule"] or "venue" in r["rule"]:
                raise ValueError("STRATEGY_FORWARD_ID")
            registered[r["id"]]=r
        for r in batch.get("strategy_forward_decisions",[]):
            if r["id"] not in registered or r["id"] in decisions:raise ValueError("STRATEGY_FORWARD_DECISION")
            decisions[r["id"]]=r
    return registered,decisions

def active_rule_ids(batches):
    r,d=restore(batches)
    return {x["rule_id"] for i,x in r.items() if i not in d}

def active_keys(batches):
    r,d=restore(batches)
    return {k for i,x in r.items() if i not in d for k,_ in x["rule"]["terms"]}

def run(old,attempts,locks,obs,outcomes,asof,*,evaluate,rows_for_rule,validate,n_trials):
    registered,decisions=restore(old);new=[];completed=[];active=[]
    strict_ids={x["rule_id"] for x in locks.values()}
    for a in attempts:
        i=digest([VERSION,a["rule_id"]])
        if i in registered or a["rule_id"] in strict_ids or a.get("forward_failed") or not qualifies(a["stats"]):continue
        rule=a["rule"]
        if "symbol" in rule or "venue" in rule:raise ValueError("symbol-specific strategy")
        r={"id":i,"rule_id":a["rule_id"],"rule":rule,"cohort":a.get("cohort"),"registered_ms":asof,
           "start":asof+1,"end":asof+MAX_DAYS*DAY,"n_trials":max(1,n_trials),
           "discovery_dataset":a["dataset"],"discovery_stats":a["stats"],"paper_approved":False}
        registered[i]=r;new.append(r)
    population_by=defaultdict(list);by=defaultdict(list)
    for k,r in obs.items():
        if r["kind"]=="FIRST_SEEN":
            # Pending recent marks are not failures; aged unresolved or
            # censored marks remain in the observable denominator.
            grace=6*3600000 if r["market"]=="CRYPTO" else 10*DAY
            if k in outcomes or r["seen"]<=asof-grace:
                population_by[r["market"]].append(r["seen"])
    for k,o in outcomes.items():
        r=obs.get(k)
        if r and r["kind"]=="FIRST_SEEN" and o["status"]=="COMPLETE_MARK_ONLY" and o["entry"]>r["seen"]:
            by[r["market"]].append({**r,"outcome":o})
    for i,r in registered.items():
        if i in decisions:continue
        rule=r["rule"]
        rows=[x for x in by[rule["market"]] if r["start"]<=x["seen"]<r["end"]]
        stats=evaluate(rows,rule)
        population=sum(r["start"]<=seen<r["end"] for seen in population_by[rule["market"]])
        evidence_coverage=stats["valid"]/population if population else 0.
        mature=(asof>=r["registered_ms"]+MIN_DAYS*DAY and stats["reason"]!="INSUFFICIENT_EVIDENCE"
                and evidence_coverage>=.8)
        expired=asof>=r["end"]+GRACE_DAYS*DAY
        # Independent prospective screen after actual sufficient evidence.
        receipt=None
        if mature:
            receipt=validate(rule,rows_for_rule(rows,rule),stage="FORWARD",n_trials=r["n_trials"],lock=r)
            status="STRATEGY_FORWARD_SCREEN_PASSED_RESEARCH_ONLY" if receipt["verdict"]=="SCREEN_PASSED" and qualifies(stats) else "STRATEGY_FORWARD_NOT_REPLICATED"
        elif expired:status="INSUFFICIENT_FORWARD_EVIDENCE"
        else:status="OBSERVING_PROSPECTIVE_STRATEGY"
        report={"id":i,"rule_id":r["rule_id"],"rule":rule,"registered_ms":r["registered_ms"],"asof_ms":asof,
                "status":status,"stats":stats,"eligible_population":population,"evidence_coverage":evidence_coverage,
                "independent_receipt":receipt,"paper_approved":False,"trade_authorized":False}
        if mature or expired:completed.append(report)
        else:active.append(report)
    return new,completed,active
