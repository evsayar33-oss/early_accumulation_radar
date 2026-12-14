"""GCR publisher agreement transferred as crypto-context hypotheses only.

IBIT/ETHA ETF flows are not altcoin flows. Same-date issuer and aggregator
observations are two publishing channels, not certified independent upstream.
No GCR outcome or threshold selection is imported.
"""
from datetime import datetime,timezone
import math,re
from radar.ledger import digest
VERSION="EAR.publisher-agreement.v1"
SYMBOLS=("IBIT","ETHA")
ISSUER="ISHARES_HISTORY"
AGG="ETFIQ_HISTORY"
ARMS=("observed","agree_inflow","agree_outflow","conflict")
KEYS={f"publisher_v1_{s}_{a}" for s in SYMBOLS for a in ARMS}
DAY=86400000

def sign(x):return (x>0)-(x<0)
def valid(x):return type(x) in (int,float) and math.isfinite(x)

def context(doc,seen):
    out={}
    continuity=doc.get("continuity")
    assets=continuity.get("assets") if isinstance(continuity,dict) else None
    if not isinstance(assets,dict):return out
    for symbol in SYMBOLS:
        row=assets.get(symbol)
        if not isinstance(row,dict) or not isinstance(row.get("candidates"),list):continue
        by={};ambiguous=False
        for c in row["candidates"]:
            if (not isinstance(c,dict) or c.get("provider") not in (AGG,ISSUER)
                    or c.get("symbol")!=symbol or c.get("status")!="OBSERVED"
                    or c.get("stale") is not False or not isinstance(c.get("provenance"),dict) or c["provenance"].get("units")!="USD"
                    or not valid(c.get("daily_flow_usd"))):continue
            if c["provider"] in by:ambiguous=True;break
            by[c["provider"]]=c
        if ambiguous or set(by)!={AGG,ISSUER}:continue
        a,b=by[AGG],by[ISSUER]
        if a.get("flow_asof")!=b.get("flow_asof"):continue
        try:
            day=a["flow_asof"]
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",day):continue
            dt=int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()*1000)
        except (KeyError,TypeError,ValueError,OverflowError):continue
        if not 0<=seen-dt<=7*DAY:continue
        out[symbol]={"source_date":day,"providers":[AGG,ISSUER],
                     "values_usd":[a["daily_flow_usd"],b["daily_flow_usd"]],
                     "source_record_digests":[digest(a),digest(b)],
                     "independent_upstream_proven":False,"context_not_altcoin_flow":True}
    return out

def flags(macro,seen):
    # The actual workflow pins the checked-out upstream revision. A loose
    # local JSON fixture without a source pin cannot seed this new lane.
    pin=macro.get("source_commit")
    if (not isinstance(pin,str) or not re.fullmatch(r"[a-f0-9]{40}",pin)
            or type(macro.get("seen")) is not int or not 0<=seen-macro["seen"]<=7*DAY):
        return {}
    out={}
    pairs=macro.get("publisher_agreement")
    if not isinstance(pairs,dict):return out
    for symbol,row in pairs.items():
        if symbol not in SYMBOLS or not isinstance(row,dict) or row.get("providers")!=[AGG,ISSUER]:continue
        try:
            x,y=row["values_usd"]
            day=int(datetime.fromisoformat(row["source_date"]).replace(tzinfo=timezone.utc).timestamp()*1000)
        except (KeyError,TypeError,ValueError,OverflowError):continue
        if not valid(x) or not valid(y) or not 0<=seen-day<=7*DAY:continue
        for arm,value in zip(ARMS,(True,x>0 and y>0,x<0 and y<0,sign(x)!=sign(y))):
            out[f"publisher_v1_{symbol}_{arm}"]=value
    return out

def plans(cohort,*,make_rule,rule_id):
    for direction,close,release in (("UP","upper_close","compression_release_up"),
                                    ("DOWN","lower_close","compression_release_down")):
        setups={"quiet_volume_z":[("quiet",True),("volume_z2",True),(close,True)],
                "compression_release":[(release,True)]}
        for symbol in SYMBOLS:
            for setup,terms in setups.items():
                for arm in ARMS:
                    r=make_rule("CRYPTO",direction,terms+[(f"publisher_v1_{symbol}_{arm}",True)])
                    yield {"rule_id":rule_id(r),"rule":r,"cohort":cohort,
                           "dataset":digest([VERSION,symbol,setup,arm,r]),"stats":{},
                           "setup":setup,"arm":arm,"proxy":symbol}
