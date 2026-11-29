"""Per-symbol deterministic discovery catalog, separate from market-wide locks.

Append-only feature ranks survive later catalog growth (colex subsets). The
same asset/rule identity is never re-tested on the identical evidence. A
blocked rank remains an explicit debt, not a rejected trade or promotion.
"""
from __future__ import annotations
from collections import defaultdict
from math import comb
from radar.ledger import digest

VERSION="EAR.asset-exact.v1"
SIZES=(1,2,3,4,5,6)
LANE_SLOTS=12
RETRY_SLOTS=2
MIN_VALID=24
MIN_ACTIVE=5


def count(n,k):
    if n<k:return 0
    return comb(n,k)*(2**k)*2*(1 if k==1 else 2)


def subset(n,k,rank):
    if not 0<=rank<comb(n,k):raise ValueError("subset rank")
    result=[]
    # Colexicographic indexing: adding later features never remaps old ranks.
    for size in range(k,0,-1):
        lo,hi=size-1,n
        while lo+1<hi:
            m=(lo+hi)//2
            if comb(m,size)<=rank:lo=m
            else:hi=m
        result.append(lo);rank-=comb(lo,size);n=lo
    return tuple(reversed(result))


def plan(market,symbol,features,k,rank):
    if not 0<=rank<count(len(features),k):raise ValueError("asset catalog rank")
    q,d=divmod(rank,2)
    q,op=divmod(q,1 if k==1 else 2)
    base,signs=divmod(q,2**k)
    terms=[[features[i],bool(signs&(1<<j))] for j,i in enumerate(subset(len(features),k,base))]
    return {"market":market,"symbol":symbol,"direction":("UP","DOWN")[d],
            "operator":("all","any")[op],"terms":sorted(terms)}


def restore(batches):
    states={}
    for batch in batches:
        for r in batch.get("asset_scan",[]):
            key=(r["market"],r["symbol"])
            s=states.setdefault(key,{"features":[],"frontier":{str(k):0 for k in SIZES},"debt":{},
                                     "visits":0,"evaluated":0,"last_seen":0})
            if r["version"]!=VERSION:raise ValueError("asset coverage version")
            new=r["new_features"]
            if len(set(new))!=len(new) or set(new).intersection(s["features"]):raise ValueError("asset feature identity changed")
            s["features"].extend(new)
            for k,v in r["frontier"].items():
                if v<s["frontier"][k]:raise ValueError("asset rank rewind")
            s["frontier"]=dict(r["frontier"]);s["visits"]+=1;s["last_seen"]=batch["observed_ms"]
            for receipt in r["receipts"]:
                key=(receipt["size"],receipt["rank"])
                if receipt["status"]=="BLOCKED_EVIDENCE":
                    s["debt"][key]=(receipt["dataset"],batch["observed_ms"])
                else:
                    s["debt"].pop(key,None);s["evaluated"]+=1
    return states


def evaluate(rows,r,cost):
    raw=[]
    last_end=None
    for x in sorted(rows,key=lambda x:(x["outcome"]["entry"],x["id"])):
        entry,end=x["outcome"]["entry"],x["outcome"]["end"]
        if entry>end or (last_end is not None and entry<=last_end):continue
        vals=[x["features"].get(k) for k,_ in r["terms"]]
        if any(type(v) is not bool for v in vals):continue
        matches=[v==wanted for v,(_,wanted) in zip(vals,r["terms"],strict=True)]
        signal=all(matches) if r["operator"]=="all" else any(matches)
        signed=x["outcome"]["gross_pct"]*(1 if r["direction"]=="UP" else -1)
        raw.append((x,signal,signed))
        last_end=end
    if len(raw)<MIN_VALID:return "BLOCKED_EVIDENCE",{"valid":len(raw),"reason":"INSUFFICIENT_VALID_WINDOWS"}
    boundary=int(.7*len(raw));validation=raw[boundary:]
    # Purge whole outcome windows reaching the validation start.
    discovery=[x for x in raw[:boundary] if x[0]["outcome"]["end"]<validation[0][0]["outcome"]["entry"]]
    def fold(values):
        active=[v-2*cost for _,flag,v in values if flag]
        base=[v-2*cost for _,_,v in values]
        costed=[v-2*cost if flag else 0. for _,flag,v in values]
        return {"windows":len(values),"active":len(active),"mean_active_stress":sum(active)/len(active) if active else None,
                "mean_all_windows_stress":sum(costed)/len(values) if values else None,
                "unconditional_control_stress":sum(base)/len(values) if values else None,
                "excess":(sum(costed)-sum(base))/len(values) if values else None}
    d,v=fold(discovery),fold(validation)
    # A valid but inactive design has a measured no-signal result, not missing.
    status="EVALUATED_DESCRIPTIVE" if d["windows"]>=12 and v["windows"]>=6 else "BLOCKED_EVIDENCE"
    return status,{"valid":len(raw),"discovery":d,"validation":v,"paper_approved":False,
                   "trade_authorized":False,"active_evidence_sufficient":d["active"]>=MIN_ACTIVE and v["active"]>=MIN_ACTIVE}


def scan(market,rows,states,asof,cost,specs=None):
    grouped=defaultdict(list)
    for row in rows:grouped[row["symbol"]].append(row)
    if not grouped:return None
    symbol=min(grouped,key=lambda x:(states.get((market,x),{}).get("last_seen",0),x))
    saved=states.get((market,symbol),{"features":[],"frontier":{str(k):0 for k in SIZES},"debt":{},"visits":0,"evaluated":0})
    ordered=sorted(grouped[symbol],key=lambda x:(x["anchor"],x["id"]))
    observed={k for x in ordered for k,v in x["features"].items() if type(v) is bool}
    # Interleave economic families and timeframes before assigning immutable
    # ranks; later features append and never change an old rank.
    buckets=defaultdict(list)
    for key in sorted(observed-set(saved["features"])):
        spec=(specs or {}).get(key,{})
        native=spec.get("rule")
        family=spec.get("family") or (native.get("name") if isinstance(native,dict) else None) or key
        buckets[(family,spec.get("frame","native"))].append(key)
    new_features=[b[i] for i in range(max((len(v) for v in buckets.values()),default=0))
                  for _,b in sorted(buckets.items()) if i<len(b)]
    keys=saved["features"]+new_features
    # Outcomes alone are not enough: newly available causal feature values
    # on the same source windows must be permitted to resolve the debt.
    fingerprint=digest([(x["id"],x["outcome"]["bars_sha"],x["features"]) for x in ordered])
    frontier=dict(saved["frontier"]);receipts=[];attempted=set()
    def assess(k,rank,retry):
        r=plan(market,symbol,keys,k,rank)
        status,stats=evaluate(ordered,r,cost)
        receipts.append({"size":k,"rank":rank,"id":digest([VERSION,r]),"dataset":fingerprint,"retry":retry,
                         "status":status,"stats":stats})
        attempted.add((k,rank))
    # Retry only when source/outcome evidence changes; rotate old debts first.
    retry=[(k,r) for (k,r),(token,_) in sorted(saved["debt"].items(),key=lambda item:(item[1][1],item[0]))
           if token!=fingerprint][:RETRY_SLOTS]
    for k,r in retry:assess(k,r,True)
    # Every size advances independently; no high-order starvation on singles.
    for i in range(LANE_SLOTS):
        k=SIZES[(saved["visits"]+i)%len(SIZES)]
        r=frontier[str(k)]
        if r>=count(len(keys),k):continue
        assess(k,r,False);frontier[str(k)]=r+1
    blocked=set(saved["debt"])
    for r in receipts:
        key=(r["size"],r["rank"])
        if r["status"]=="BLOCKED_EVIDENCE":blocked.add(key)
        else:blocked.discard(key)
    return {"version":VERSION,"market":market,"symbol":symbol,"new_features":new_features,"frontier":frontier,
            "receipts":receipts,"rows":len(ordered),"registered_by_size":{str(k):str(count(len(keys),k)) for k in SIZES},
            "total_features":len(keys),"blocked_ranks":len(blocked),"paper_approved":False,"trade_authorized":False}
