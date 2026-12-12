"""Independent crypto-only ownership, supply and protocol research. No orders."""
import argparse, json, hashlib, math, os, statistics, time, tempfile
from . import crypto_supply_checkpoint as checkpoint
from pathlib import Path
from collections import Counter
from itertools import combinations
from functools import lru_cache
from .crypto_supply_sources import collect, num

VERSION="EAR_CRYPTO_SUPPLY_V1"
HORIZONS=(4,24,72)
# Frozen, interpretable feature families. Prices only mark outcomes and select
# matched controls; USD-denominated liquidity/TVL are explicit mark proxies.
THRESHOLDS={
    "noncirculating_fraction":(.25,.5,.75),"max_unissued_fraction":(.25,.5,.75),"fdv_gap_proxy":(.25,.5,.75),
    "circulating_supply_up":(.01,.03,.1),"circulating_supply_down":(.01,.03,.1),
    "total_supply_up":(.01,.03,.1),"total_supply_down":(.01,.03,.1),
    "goplus_largest_reported_account":(.1,.25,.5),"goplus_top10_reported_accounts":(.25,.5,.75),
    "blockscout_largest_reported_account":(.1,.25,.5),"blockscout_top10_reported_accounts":(.25,.5,.75),
    "goplus_owner_percent":(.05,.2,.5),"goplus_creator_percent":(.05,.2,.5),
    "goplus_is_mintable":(1,),"goplus_is_honeypot":(1,),"goplus_is_blacklisted":(1,),
    "goplus_transfer_pausable":(1,),"goplus_can_take_back_ownership":(1,),"goplus_hidden_owner":(1,),
    "goplus_is_proxy":(1,),"goplus_buy_tax":(.03,.1,.25),"goplus_sell_tax":(.03,.1,.25),
    "goplus_top10_reported_accounts_up":(.03,.1,.25),"blockscout_top10_reported_accounts_up":(.03,.1,.25),
    "goplus_top10_reported_accounts_down":(.03,.1,.25),"blockscout_top10_reported_accounts_down":(.03,.1,.25),
    "chain_total_supply_raw_up":(.01,.03,.1),"chain_total_supply_raw_down":(.01,.03,.1),
    "pool_liquidity_usd_up":(.1,.25,.5),"pool_liquidity_usd_down":(.1,.25,.5),
    "protocol_tvl_usd_up":(.05,.2,.5),"protocol_tvl_usd_down":(.05,.2,.5),
    "protocol_fees_usd_up":(.1,.25,.5),"protocol_fees_usd_down":(.1,.25,.5),
    "protocol_revenue_usd_up":(.1,.25,.5),"protocol_revenue_usd_down":(.1,.25,.5),
    "protocol_holder_revenue_usd_up":(.1,.25,.5),"protocol_holder_revenue_usd_down":(.1,.25,.5),
    "chain_stable_supply_usd_up":(.01,.03,.1),"chain_stable_supply_usd_down":(.01,.03,.1),
    "solana_largest_reported_account":(.1,.25,.5),"solana_top10_reported_accounts":(.25,.5,.75),
    "solana_mintable":(1,),"solana_freezable":(1,),"solana_closable":(1,),"solana_transfer_fee_upgradable":(1,),
    "solana_balance_mutable_authority":(1,),"solana_transfer_hook_upgradable":(1,),"solana_reported_lock_expiry_7d":(1,),
    "solana_reported_total_supply_up":(.01,.03,.1),"solana_reported_total_supply_down":(.01,.03,.1),
    "solana_top10_reported_accounts_up":(.03,.1,.25),"solana_top10_reported_accounts_down":(.03,.1,.25),
    "pool_base_reserve_up":(.1,.25,.5),"pool_base_reserve_down":(.1,.25,.5),
    "pool_quote_reserve_up":(.1,.25,.5),"pool_quote_reserve_down":(.1,.25,.5),"pool_new_7d":(1,),"observed_paid_ad":(1,),
    "observed_paid_boost":(1,),"observed_community_takeover":(1,),"observed_profile":(1,)
}
THRESHOLDS.update({
    "coinpaprika_event_count_30d":(1,2),"coinpaprika_event_upcoming_7d":(1,),"coinpaprika_event_upcoming_30d":(1,),
    "coinpaprika_event_recent_7d":(1,),
    **{"coinpaprika_event_"+family+"_30d":(1,) for family in ("listing","tokenomics","governance","security","legal","partnership","launch_upgrade","funding","conference")},
    **{"coinpaprika_event_recent_"+family+"_7d":(1,) for family in ("listing","tokenomics","governance","security","legal","partnership","launch_upgrade","funding","conference")},
    "coinpaprika_market_count":(1,5,20),"coinpaprika_spot_market_count":(1,5,20),"coinpaprika_exchange_count":(1,3,10),
    "coinpaprika_top_exchange_share":(.25,.5,.75),"coinpaprika_exchange_hhi":(.1,.25,.5),
    "coinpaprika_market_volume_usd_up":(.1,.25,.5),"coinpaprika_market_volume_usd_down":(.1,.25,.5),
    "coinpaprika_market_count_up":(.25,.5,1),"coinpaprika_market_count_down":(.25,.5,1),
    "coinpaprika_exchange_count_up":(.25,.5,1),"coinpaprika_exchange_count_down":(.25,.5,1),
})
DELTA_FIELDS=("circulating_supply","total_supply","goplus_top10_reported_accounts","blockscout_top10_reported_accounts",
              "chain_total_supply_raw","pool_liquidity_usd","protocol_tvl_usd","protocol_fees_usd","protocol_revenue_usd",
              "protocol_holder_revenue_usd","chain_stable_supply_usd","solana_reported_total_supply","solana_top10_reported_accounts","pool_base_reserve","pool_quote_reserve",
              "coinpaprika_market_volume_usd","coinpaprika_market_count","coinpaprika_exchange_count")
MAX_PENDING=360
MAX_STATE=16*1024*1024
DAY=86400

def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()[:24]
def cohort(asset):return "holdout" if int(digest(asset),16)%5==0 else "development"
def empty():return {"schema":VERSION,"cycle":0,"snapshots":{},"pending":{},"last_registered":{},"stats":{},"registered":0,"settled":0,"censored":0,"rules":{},"alternatives":{},"last_batch_hash":None}

def feature_values(row,old):
    f={k:v for k,v in row["features"].items() if num(v) is not None}
    if old and 3600<=row["seen"]-old["seen"]<=14*DAY:
        for k in DELTA_FIELDS:
            a,b=f.get(k),old.get("features",{}).get(k)
            if not a is None and b is not None and b>0:
                c=(a-b)/b
                if math.isfinite(c) and c!=0:f[k+("_up" if c>0 else "_down")]=abs(c)
    return {k:v for k,v in f.items() if k in THRESHOLDS}

@lru_cache(maxsize=1)
def catalog():
    single=[((k,t),) for k,ts in THRESHOLDS.items() for t in ts]
    # Meaningful combinations only: never combine opposing changes of same
    # field, or nested thresholds from one feature.
    pairs=[((a,x),(b,y)) for a,b in combinations(THRESHOLDS,2)
           if a.removesuffix("_up").removesuffix("_down")!=b.removesuffix("_up").removesuffix("_down")
           for x in THRESHOLDS[a] for y in THRESHOLDS[b]]
    return single,pairs

@lru_cache(maxsize=8)
def active(cycle):
    singles,pairs=catalog()
    # Preserve each single; every pair eventually receives a fair turn.
    start=(max(0,cycle-1)*48)%len(pairs)
    return singles+[pairs[(start+i)%len(pairs)] for i in range(48)]

def match(values,conditions):
    return all(k in values and values[k]>=t for k,t in conditions)

def freeze_rules(state,source,values):
    conditions=active(state["cycle"])+[tuple(tuple(x) for x in a["conditions"]) for a in state["alternatives"].values() if a["source"]==source]
    rules=[]
    for c in conditions:
        if not match(values,c):continue
        rid=digest([VERSION,source,c])
        state["rules"].setdefault(rid,{"source":source,"conditions":c})
        if rid not in rules:rules.append(rid)
    return rules

def mutate(state):
    # Only sufficiently broad *development* failures, never holdout results.
    for rid,by_h in list(state["stats"].items()):
        if len(state["alternatives"])>=96:break
        meta=state["rules"].get(rid)
        if not meta:continue
        for h,groups in by_h.items():
            d=groups.get("development",{})
            if d.get("paired",0)<30 or len(d.get("assets",{}))<8 or len(d.get("days",{}))<20:continue
            # Neither directional shock frequency exceeds matched peers.
            if d["up"]>d["peer_up"] or d["down"]>d["peer_down"]:continue
            for scale in (.75,1.25):
                c=tuple((k,round(t*scale,6) if len(THRESHOLDS[k])>1 else t) for k,t in meta["conditions"])
                if c==tuple(tuple(x) for x in meta["conditions"]):continue
                k=digest([meta["source"],c])
                if len(state["alternatives"])<96:state["alternatives"].setdefault(k,{"source":meta["source"],"conditions":c,"parent":rid})

def control_for(row,rows,values):
    # Match on same provider, same chain if known, comparable reported liquidity/
    # turnover. No claim of true event-free peers; exclude detected candidates.
    q=row.get("liquidity")
    if not q:return {}
    pool=[]
    for k,x in rows.items():
        if x["source"]!=row["source"] or x["asset"]==row["asset"] or x.get("chain")!=row.get("chain"):continue
        if not x.get("liquidity") or x.get("corroboration")=="DISAGREEMENT" or abs(x["seen"]-row["seen"])>1200:continue
        if any(match(values[k],c) for c in catalog()[0]):continue
        pool.append((abs(math.log(x["liquidity"]/q)),k,x))
    return {k:{"price":x["price"],"seen":x["seen"]} for _,k,x in sorted(pool,key=lambda x:(x[0],x[1]))[:3]}

def settle(state,rows,instant):
    results=[]
    for ident,p in list(state["pending"].items()):
        x=rows.get(p["asset_id"])
        # No price before the enrichment/registration clock can be an entry.
        if p.get("anchor_seen") is None:
            if x and p["seen"]<x["seen"]<=p["seen"]+3*3600 and (x.get("provider_time") is None or x["provider_time"]>p["seen"]) and x.get("corroboration")!="DISAGREEMENT":
                drift=x["price"]/p["initial_price"]-1
                p["anchor_seen"]=x["seen"];p["price"]=x["price"]
                p["controls"]={k:{"price":rows[k]["price"],"seen":rows[k]["seen"]} for k in p["controls"] if k in rows and rows[k]["seen"]>p["seen"] and abs(rows[k]["seen"]-x["seen"])<=1200 and (rows[k].get("provider_time") is None or rows[k]["provider_time"]>p["seen"])}
                results.append({"id":ident,"status":"ANCHOR_OBSERVED","anchor_seen":x["seen"],"pre_anchor_move":drift,"already_shocked_before_anchor":abs(drift)>=.10})
            elif instant>p["seen"]+3*3600:
                results.append({"id":ident,"status":"CENSORED_NO_POST_REGISTRATION_ANCHOR"});state["censored"]+=len(p["remaining"]);del state["pending"][ident]
            continue
        for h in list(p["remaining"]):
            due=p["anchor_seen"]+h*3600
            if instant<due:continue
            if not x or not due<=x["seen"]<=due+3*3600 or (x.get("provider_time") is not None and x["provider_time"]<due) or x.get("corroboration")=="DISAGREEMENT":
                if instant<=due+3*3600:continue
                outcome={"id":ident,"horizon_hours":h,"status":"CENSORED_MISSING_OR_LATE"}
                state["censored"]+=1
            else:
                ret=x["price"]/p["price"]-1
                if not math.isfinite(ret) or ret>100: # suspected redenomination/provider error
                    outcome={"id":ident,"horizon_hours":h,"status":"CENSORED_SCALE_CONFLICT"};state["censored"]+=1
                else:
                    ctr=[]
                    for k,c in p["controls"].items():
                        v=rows.get(k)
                        if v and due<=v["seen"]<=due+3*3600 and abs(v["seen"]-x["seen"])<=1200 and (v.get("provider_time") is None or v["provider_time"]>=due) and v.get("corroboration")!="DISAGREEMENT":
                            r=v["price"]/c["price"]-1
                            if math.isfinite(r) and r<=100:ctr.append(r)
                    threshold=.10 if h==4 else .20 if h==24 else .35
                    outcome={"id":ident,"asset_id":p["asset_id"],"horizon_hours":h,"status":"MEASURED_MARK_ONLY",
                        "seen":x["seen"],"gross_return":ret,"threshold":threshold,"control_count":len(ctr),
                        "control_mean":statistics.mean(ctr) if ctr else None,"up":ret>=threshold,"down":ret<=-threshold}
                    state["settled"]+=1
                    for rid in p["rules"]:
                        g=state["stats"].setdefault(rid,{}).setdefault(str(h),{}).setdefault(p["cohort"],{"n":0,"paired":0,"up":0,"down":0,"peer_up":0.,"peer_down":0.,"net_up":0.,"net_down":0.,"stress_up":0.,"stress_down":0.,"assets":{},"days":{}})
                        g["n"]+=1
                        if ctr:
                            g["paired"]+=1;g["up"]+=int(ret>=threshold);g["down"]+=int(ret<=-threshold)
                            g["peer_up"]+=statistics.mean(v>=threshold for v in ctr);g["peer_down"]+=statistics.mean(v<=-threshold for v in ctr)
                            g["net_up"]+=ret-.007;g["net_down"]+=-ret-.007
                            g["stress_up"]+=ret-.014;g["stress_down"]+=-ret-.014
                            # Cardinality lower bounds, capped for durable capacity.
                            if len(g["assets"])<32:g["assets"][p["asset"]]=1
                            if len(g["days"])<64:g["days"][str(int(p["seen"]//DAY))]=1
            results.append(outcome);p["remaining"].remove(h)
        if not p["remaining"]:del state["pending"][ident]
    return results

def run(state,rows,health,instant):
    if state.get("schema")!=VERSION:raise ValueError("SCHEMA_MISMATCH")
    state["cycle"]+=1;outcomes=settle(state,rows,instant);mutate(state)
    values={k:feature_values(r,state["snapshots"].get(k)) for k,r in rows.items()}
    # Keep a bounded fair budget for independent provider lanes. Overlap of
    # the same source asset is forbidden across all horizons.
    active_keys={(p["source"],p["asset"]) for p in state["pending"].values()}
    regs=[]
    for source in ("DEXSCREENER","COINGECKO","COINPAPRIKA"):
        candidates=[r for r in rows.values() if r["source"]==source and 0<=instant-r["seen"]<=1200 and values[r["id"]] and r.get("corroboration")!="DISAGREEMENT" and (source,r["asset"]) not in active_keys]
        candidates.sort(key=lambda r:(state["last_registered"].get(source+":"+r["asset"],0),r["id"]))
        # Reserve breadth; no huge concentration on repeatedly observed tokens.
        added=0
        for row in candidates:
            if added>=4 or len(state["pending"])>=MAX_PENDING or sum(p["source"]==source for p in state["pending"].values())>=MAX_PENDING//3:break
            if (source,row["asset"]) in active_keys:continue
            rules=freeze_rules(state,source,values[row["id"]])
            if not rules:continue
            ident=digest([VERSION,row["id"],instant,rules])
            p={"asset_id":row["id"],"asset":row["asset"],"source":source,"initial_price":row["price"],"price":None,"seen":instant,"anchor_seen":None,
                "cohort":cohort(row["asset"]),"rules":rules,"remaining":list(HORIZONS),"controls":control_for(row,rows,values),
                "features":values[row["id"]],"identity":row["identity"],"event_evidence":row.get("event_evidence",[]),"corroboration":row.get("corroboration","UNAVAILABLE")}
            state["pending"][ident]=p;state["registered"]+=1;regs.append({"id":ident,**p});added+=1
            active_keys.add((source,row["asset"]));state["last_registered"][source+":"+row["asset"]]=row["seen"]
    # Previous snapshots are source-specific and never inferred from price.
    for k,r in rows.items():
        state["snapshots"][k]={"seen":r["seen"],"features":r["features"],
            "derived_features":values[k],"asset":r.get("asset"),"symbol":r.get("symbol"),
            "source":r.get("source"),"chain":r.get("chain"),"contract":r.get("contract"),
            "identity":r.get("identity")}
    for k,r in list(state["snapshots"].items()):
        if instant-r["seen"]>14*DAY:del state["snapshots"][k]
    for k,t in list(state["last_registered"].items()):
        if instant-t>90*DAY:del state["last_registered"][k]
    singles,pairs=catalog()
    report={"schema":VERSION,"cycle":state["cycle"],"observed_at":instant,"scope":"CRYPTO_ONLY_FUNDAMENTAL_AND_EXPLICIT_PROXY_RESEARCH",
        "sources":health,"observed_rows":len(rows),"observed_by_source":dict(Counter(r["source"] for r in rows.values())),
        "feature_coverage":dict(Counter(k for f in values.values() for k in f)),
        "raw_feature_coverage":dict(Counter(k for r in rows.values() for k in r["features"])),
        "quote_corroboration":dict(Counter(r.get("corroboration","UNAVAILABLE") for r in rows.values())),
        "new_registrations":len(regs),"registered_total":state["registered"],"pending":len(state["pending"]),
        "new_outcomes":len(outcomes),"settled_total":state["settled"],"censored_total":state["censored"],
        "conditions_catalog":len(singles)+len(pairs),"active_conditions":len(active(state["cycle"])),
        "rules_observed":len(state["rules"]),"pending_by_source":dict(Counter(p["source"] for p in state["pending"].values())),"alternative_conditions":len(state["alternatives"]),
        "status":"PROSPECTIVE_RESEARCH_ONLY" if rows else "NO_REAL_SOURCE_DATA","measured_rule_count":len(state["stats"]),"exit_research":"4_24_72_HOUR_MARK_ONLY_NO_EXECUTABLE_FILLS","trade_authorized":False,"paper_approved":False,"causality_proven":False,
        "missing_families":["verified_unlock_calendar","beneficial_owner_identity","labeled_cex_netflows","complete_historical_holder_distribution","staking_unlocks","governance_exploits_full_calendar","verified_fills"]}
    receipt={"schema":VERSION,"observed_at":instant,"parent":state["last_batch_hash"],"registrations":regs,"settlements":outcomes,
        "sources":health,"received_counts":report["observed_by_source"]}
    receipt["hash"]=digest(receipt);state["last_batch_hash"]=receipt["hash"]
    return report,receipt

def atomic(path,obj,*,state_file=False):
    data=(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode()
    if state_file:
        checkpoint.require_capacity(len(data),path.parent)
    elif len(data)>MAX_STATE:raise ValueError("REPORT_CAPACITY_CHECKPOINT_PRESERVED")
    checkpoint.atomic_bytes(path,data)

def main():
    p=argparse.ArgumentParser();p.add_argument("--state",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    root=Path(a.state);root.mkdir(parents=True,exist_ok=True);out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    exists=(root/"state.json").exists() or (root/"checkpoint.json").exists()
    if (root/"checkpoint").exists() and not (root/"checkpoint.json").exists():
        raise ValueError("SUPPLY_MISSING_MANIFEST")
    with tempfile.TemporaryDirectory(prefix="supply-state-") as tmp:
        sp=Path(tmp)/"state.json"
        if exists:
            checkpoint.restore(root,sp)
            state=json.loads(sp.read_text())
            checkpoint.verify_receipt(json.loads((root/"receipt.json").read_text()),state["last_batch_hash"])
        else:
            state=empty()
        rows,health=collect(state);report,receipt=run(state,rows,health,time.time())
        atomic(sp,state,state_file=True)
        atomic(root/"receipt.json",receipt);atomic(root/"latest.json",report)
        context=checkpoint.project_context(state,receipt["observed_at"],checkpoint.digest(sp))
        # Projection is only a reader view; the full checkpoint remains exact.
        atomic(root/"synthesis_context.json",context,state_file=True)
        checkpoint.pack(sp,root,"receipt.json")
        atomic(out/"report.json",report)
    print(json.dumps(report,indent=2))
if __name__=="__main__":main()
