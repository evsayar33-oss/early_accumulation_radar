"""Frozen market-wide early-event strategies; never symbol-specific watches."""
from collections import defaultdict
from radar.ledger import digest
from research_v4.v18_negative_memory import retired

VERSION="EAR.strategy-forward.v1"
DAY=86400000
MIN_DAYS=30
MAX_DAYS=180
GRACE_DAYS=14
MARKET_BREADTH_POLICY="EAR.crypto-market-breadth.v1"
LEGACY_SCOPE_RETIREMENT="RETIRED_LEGACY_NEGATIVE_SCOPE"

def prospective_positive_hint(stats):
    # Conservative: preserve even thin positive marks or matched excess.
    return (stats.get("reason")=="DISCOVERY_PROMISING" or (stats.get("stress_mean") or 0)>0
            or (stats.get("matched_stress_excess") or 0)>0 or qualifies(stats))


def market_breadth(rows,rule,predicate,cost):
    """Descriptive transfer across distinct symbols, not per-symbol optimization.
    Count non-overlapping early windows per symbol across venues. A symbol
    with both a target event and a control is evaluable; missed events count
    against breadth, not just symbols on which the rule fired.
    """
    by=defaultdict(list)
    for row in rows:
        by[row["symbol"]].append(row)
    opportunity=eligible=positive=0
    for series in by.values():
        valid=[]
        last_end=None
        # Legacy descriptive rows without an exact outcome interval are
        # not eligible for independent breadth evidence.
        timed=[x for x in series if type(x["outcome"].get("entry")) is int
               and type(x["outcome"].get("end")) is int]
        for row in sorted(timed,key=lambda x:(x["outcome"]["entry"],x["id"])):
            move=row.get("prior_move_pct")
            flag=predicate(row["features"],rule)
            o=row["outcome"]
            if not isinstance(move,(int,float)) or not abs(move)<=3:
                continue
            if o["end"]<o["entry"] or (last_end is not None and o["entry"]<last_end):
                continue
            last_end=o["end"]
            valid.append((flag,o["label"]==rule["direction"],
                          o["gross_pct"]*(1 if rule["direction"]=="UP" else -1)-2*cost))
        if not any(hit for _,hit,_ in valid):
            continue
        opportunity+=1
        known=[x for x in valid if x[0] is not None]
        if not any(hit for _,hit,_ in known) or not any(not hit for _,hit,_ in known):
            continue
        eligible+=1
        signals=[v for flag,_,v in known if flag]
        if signals and sum(signals)>0 and any(flag and hit for flag,hit,_ in known):
            positive+=1
    fraction=positive/eligible if eligible else None
    coverage=eligible/opportunity if opportunity else 0.
    status=("INSUFFICIENT_MARKET_BREADTH" if eligible<5 or coverage<.8 else
            "MARKET_MAJORITY_POSITIVE" if positive*2>eligible else "MARKET_MAJORITY_NOT_DEMONSTRATED")
    return {"policy":MARKET_BREADTH_POLICY,"status":status,"observed_symbols":len(by),
            "event_opportunity_symbols":opportunity,"evaluable_symbols":eligible,
            "positive_symbols":positive,"positive_fraction":fraction,"opportunity_coverage":coverage}


def breadth_passes(stats):
    return (stats.get("transfer",{}).get("market_breadth") or {}).get("status")=="MARKET_MAJORITY_POSITIVE"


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
            "max_symbol_signal_share":max(map(len,signals.values()))/n if n else None,
            "market_breadth":market_breadth(rows,rule,predicate,cost) if rule["market"]=="CRYPTO" else None}

def qualifies(stats):
    t=stats.get("transfer",{})
    return ((stats.get("stress_mean") or 0)>0 and (stats.get("lift") or 0)>1
            and t.get("early_correct_symbols",0)>=2 and (t.get("early_equal_weight_stress") or 0)>0)

def restore(batches):
    registered={};decisions={}
    for batch in batches:
        for r in batch.get("strategy_forward_new",[]):
            previous=r.get("previous_epoch")
            expected=digest([VERSION,r["rule_id"],previous]) if previous else digest([VERSION,r["rule_id"]])
            if r["id"] in registered or r["id"]!=expected or "symbol" in r["rule"] or "venue" in r["rule"]:
                raise ValueError("STRATEGY_FORWARD_ID")
            if previous and (previous not in decisions or registered[previous]["rule_id"]!=r["rule_id"]
                             or decisions[previous]["status"]!="INSUFFICIENT_FORWARD_EVIDENCE"
                             or r["registered_ms"]<=registered[previous]["end"]):
                raise ValueError("STRATEGY_FORWARD_EPOCH")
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
    # Strict historical qualification stays separate. This lane observes
    # previously planned strategies, except measured exact negative rules.
    known={r["rule_id"]:r for r in registered.values()}
    offered={}
    for a in attempts:
        rid=a["rule_id"]
        # An empty preregistration template must not overwrite measured evidence.
        if rid not in offered or a.get("stats") or not offered[rid].get("stats"):
            offered[rid]=a
    for r in registered.values():
        d=decisions.get(r["id"])
        if d and d["status"]=="INSUFFICIENT_FORWARD_EVIDENCE":
            offered.setdefault(r["rule_id"],{"rule_id":r["rule_id"],"rule":r["rule"],"cohort":r.get("cohort"),
                "dataset":r["discovery_dataset"],"stats":r["discovery_stats"]})
    for a in offered.values():
        if retired(a):continue
        previous=known.get(a["rule_id"])
        if previous:
            d=decisions.get(previous["id"])
            if not d or d["status"]!="INSUFFICIENT_FORWARD_EVIDENCE" or asof<=previous["end"]:continue
        i=digest([VERSION,a["rule_id"],previous["id"]]) if previous else digest([VERSION,a["rule_id"]])
        rule=a["rule"]
        if "symbol" in rule or "venue" in rule:raise ValueError("symbol-specific strategy")
        r={"id":i,"rule_id":a["rule_id"],"rule":rule,"cohort":a.get("cohort"),"registered_ms":asof,
           "start":asof+1,"end":asof+MAX_DAYS*DAY,"n_trials":max(1,n_trials+a.get("additional_trials",0)),
           "discovery_dataset":a["dataset"],"discovery_stats":a["stats"],"paper_approved":False}
        if previous:r["previous_epoch"]=previous["id"]
        if rule["market"]=="CRYPTO":
            r["market_breadth_policy"]=MARKET_BREADTH_POLICY
        r["historically_qualified"]=qualifies(a["stats"]) and (rule["market"]!="CRYPTO" or breadth_passes(a["stats"]))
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
    # Consecutive registrations share their observation interval. Keep only
    # one window in memory: preserve row ordering and avoid per-rule rescans.
    last_window=None;rows=[];population=0
    protected_rule_ids={x["rule_id"] for x in locks.values()}
    for i,r in registered.items():
        if i in decisions:continue
        rule=r["rule"]
        window=(rule["market"],r["start"],r["end"])
        if window!=last_window:
            rows=[x for x in by[rule["market"]] if r["start"]<=x["seen"]<r["end"]]
            population=sum(r["start"]<=seen<r["end"] for seen in population_by[rule["market"]])
            last_window=window
        stats=evaluate(rows,rule)
        # User scope migration: only old crypto registrations with an exact
        # measured negative discovery record, no prior qualification, no
        # strict lock, and no positive prospective hint are retired. This is
        # an administrative decision, never a forward failure or proof of loss.
        prior=offered.get(r["rule_id"])
        if prior is None:
            prior={"stats":r["discovery_stats"],"dataset":r["discovery_dataset"]}
        scope_retire=(rule["market"]=="CRYPTO" and not r.get("market_breadth_policy")
                      and not r.get("historically_qualified")
                      and r["rule_id"] not in protected_rule_ids and retired(prior)
                      and not prospective_positive_hint(stats))
        evidence_coverage=stats["valid"]/population if population else 0.
        mature=(asof>=r["registered_ms"]+MIN_DAYS*DAY and stats["reason"]!="INSUFFICIENT_EVIDENCE"
                and evidence_coverage>=.8)
        breadth_required=r.get("market_breadth_policy")==MARKET_BREADTH_POLICY
        if breadth_required:
            breadth=stats.get("transfer",{}).get("market_breadth") or {}
            mature=mature and breadth.get("status") in ("MARKET_MAJORITY_POSITIVE","MARKET_MAJORITY_NOT_DEMONSTRATED")
        expired=asof>=r["end"]+GRACE_DAYS*DAY
        # Independent prospective screen after actual sufficient evidence.
        receipt=None
        if scope_retire and not mature:
            status=LEGACY_SCOPE_RETIREMENT
        elif mature:
            receipt=validate(rule,rows_for_rule(rows,rule),stage="FORWARD",n_trials=r["n_trials"],lock=r)
            status="STRATEGY_FORWARD_SCREEN_PASSED_RESEARCH_ONLY" if receipt["verdict"]=="SCREEN_PASSED" and qualifies(stats) and (not breadth_required or breadth_passes(stats)) else "STRATEGY_FORWARD_NOT_REPLICATED"
        elif expired:status="INSUFFICIENT_FORWARD_EVIDENCE"
        else:status="OBSERVING_PROSPECTIVE_STRATEGY"
        report={"id":i,"rule_id":r["rule_id"],"rule":rule,"registered_ms":r["registered_ms"],"asof_ms":asof,
                "status":status,"stats":stats,"eligible_population":population,"evidence_coverage":evidence_coverage,
                "independent_receipt":receipt,"market_breadth_policy":r.get("market_breadth_policy"),
                "paper_approved":False,"trade_authorized":False}
        if status==LEGACY_SCOPE_RETIREMENT:
            report["scope_retirement"]={"policy":MARKET_BREADTH_POLICY,
                 "discovery_dataset":prior["dataset"],"discovery_reason":prior["stats"]["reason"],
                 "discovery_valid":prior["stats"]["valid"],"not_a_forward_verdict":True}
        if mature or expired or status==LEGACY_SCOPE_RETIREMENT:completed.append(report)
        else:active.append(report)
    return new,completed,active
