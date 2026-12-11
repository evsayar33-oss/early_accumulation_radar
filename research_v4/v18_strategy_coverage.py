"""One exact causal rule catalog per market, evaluated on the market population.

A symbol is evidence, not an identity, a parameter or a search lane.
Append-only colex ranks survive later feature-catalog growth. The exact and
adaptive lanes use the same V18 rule IDs and attempt memory.
"""
from collections import defaultdict
from math import comb
from radar.ledger import digest
from research_v4.v18_negative_memory import retired

VERSION="EAR.strategy-exact.v1"
SIZES=(1,2,3,4,5,6)
NEW_SLOTS=12
DEEP_SLOTS=2
RETRY_SLOTS=2

def count(n,k):
    return comb(n,k)*(2**k)*2*(1 if k==1 else 2) if 1<=k<=n else 0

def subset(n,k,rank):
    if not 0<=rank<comb(n,k):raise ValueError("strategy subset rank")
    result=[]
    for size in range(k,0,-1):
        lo,hi=size-1,n
        while lo+1<hi:
            mid=(lo+hi)//2
            if comb(mid,size)<=rank:lo=mid
            else:hi=mid
        result.append(lo);rank-=comb(lo,size);n=lo
    return tuple(reversed(result))

def plan(market,features,k,rank):
    if not 0<=rank<count(len(features),k):raise ValueError("strategy rank")
    q,d=divmod(rank,2);q,op=divmod(q,1 if k==1 else 2);base,signs=divmod(q,2**k)
    terms=sorted([[features[i],bool(signs&(1<<j))] for j,i in enumerate(subset(len(features),k,base))])
    return {"market":market,"direction":("UP","DOWN")[d],"operator":("all","any")[op],"terms":terms}

def empty():
    return {"features":[],"frontier":{str(k):0 for k in SIZES},"debt":{},"visits":0}

def restore(batches, *, states=None):
    if states is None:states={}
    for batch in batches:
        for record in batch.get("strategy_scan",[]):
            if record["version"]!=VERSION:raise ValueError("strategy coverage version")
            market=record["market"];s=states.setdefault(market,empty())
            new=record["new_features"]
            if len(set(new))!=len(new) or set(new)&set(s["features"]):raise ValueError("strategy duplicated feature")
            s["features"].extend(new)
            frontier=record["frontier"]
            if any(frontier.get(k,-1)<v for k,v in s["frontier"].items()):raise ValueError("strategy cursor rewind")
            s["frontier"]=dict(frontier);s["visits"]+=1
            for r in record["receipts"]:
                key=(r["size"],r["rank"])
                if r["status"]=="BLOCKED_EVIDENCE":
                    s["debt"][key]=(r["population"],r["dataset"],batch["observed_ms"])
                else:s["debt"].pop(key,None)
    return states

def fingerprint(rows):
    # Same immutable outcome IDs as the existing adaptive V18 proposal lane.
    return digest(sorted(r["id"]+":"+r["outcome"]["bars_sha"] for r in rows))

def new_ranks(state,features):
    frontier=state["frontier"];n=len(features)
    next_positions=dict(frontier)
    for i in range(NEW_SLOTS+DEEP_SLOTS):
        if i<NEW_SLOTS:k=SIZES[(state["visits"]+i)%len(SIZES)]
        elif n>max(SIZES):k=max(SIZES)+1+(state["visits"]*DEEP_SLOTS+i-NEW_SLOTS)%(n-max(SIZES))
        else:continue
        rank=next_positions.get(str(k),0)
        if rank<count(n,k):
            yield k,rank
            next_positions[str(k)]=rank+1

def scan(market,rows,states,asof,specs,attempts,*,rows_for_rule,rule_id,record_attempt):
    if not rows and not specs:return None,[]
    if any(r["market"]!=market for r in rows):raise ValueError("wrong strategy population")
    saved=states.get(market,empty())
    observed=set(specs)|{k for x in rows for k,v in x["features"].items() if type(v) is bool}
    buckets=defaultdict(list)
    for key in sorted(observed-set(saved["features"])):
        spec=specs.get(key,{});native=spec.get("rule")
        family=spec.get("family") or (native.get("name") if isinstance(native,dict) else None) or key
        buckets[family,spec.get("frame","native")].append(key)
    new_features=[b[i] for i in range(max((len(v) for v in buckets.values()),default=0))
                  for _,b in sorted(buckets.items()) if i<len(b)]
    keys=saved["features"]+new_features;frontier=dict(saved["frontier"]);new=[];receipts=[]
    population=fingerprint(rows)
    def assess(k,rank,retry):
        r=plan(market,keys,k,rank);rid=rule_id(r);scoped=rows_for_rule(rows,r)
        dataset=fingerprint(scoped);previous=attempts.get(rid);old_debt=saved["debt"].get((k,rank))
        fresh=False;stats=(previous or {}).get("stats",{})
        if retired(previous):
            receipts.append({"size":k,"rank":rank,"id":rid,"dataset":previous["dataset"],"population":population,
                             "status":"RETIRED_NEGATIVE","fresh_test":False,"retry":retry})
            return
        if scoped and (not previous or previous["dataset"]!=dataset) and not (old_debt and old_debt[1]==dataset):
            a=record_attempt("strategy_exact",r,scoped,dataset)
            stats=a["stats"]
            if stats["valid"]>0:
                attempts[rid]=a;new.append(a);fresh=True
        # A measured but thin population stays explicitly unresolved. Do not
        # call retrying an unchanged input an actual test or a failed strategy.
        blocked=not stats.get("valid") or stats.get("reason")=="INSUFFICIENT_EVIDENCE"
        status="BLOCKED_EVIDENCE" if blocked else "EVALUATED" if fresh else "COVERED_EXISTING"
        receipts.append({"size":k,"rank":rank,"id":rid,"dataset":dataset,"population":population,
                         "status":status,"fresh_test":fresh,"retry":retry})
    eligible=[(k,r) for (k,r),(token,_,_) in sorted(saved["debt"].items(),key=lambda x:(x[1][2],x[0])) if token!=population]
    for k,r in eligible[:RETRY_SLOTS]:assess(k,r,True)
    for k,r in new_ranks(saved,keys):assess(k,r,False);frontier[str(k)]=r+1
    debt=set(saved["debt"])
    for r in receipts:
        k=(r["size"],r["rank"])
        if r["status"]=="BLOCKED_EVIDENCE":debt.add(k)
        else:debt.discard(k)
    return {"version":VERSION,"market":market,"new_features":new_features,"frontier":frontier,
            "receipts":receipts,"population_rows":len(rows),"population_symbols":len({r["symbol"] for r in rows}),
            "registered_all_subset_sizes":str(4*(3**len(keys)-1-len(keys))),"max_registered_size":len(keys),
            "covered_or_measured_ranks":sum(frontier.values())-len(debt),"blocked_ranks":len(debt)},new

def planned_keys(batches, *, states=None):
    """Restore retired feature definitions for the next scheduled ranked rules."""
    needed=set()
    for market,s in (restore(batches) if states is None else states).items():
        keys=s["features"]
        positions=list(new_ranks(s,keys))
        positions+=sorted(s["debt"],key=lambda p:s["debt"][p][2])[:RETRY_SLOTS]
        for k,rank in positions:
            needed.update(key for key,_ in plan(market,keys,k,rank)["terms"])
    return needed
