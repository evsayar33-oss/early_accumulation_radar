"""Finite technical × observed fund-flow experiment, not a financial claim."""
import math
import re
from datetime import date

from radar.ledger import digest

VERSION = "EAR.flow-synthesis.v1"
# BIST has no verified local flow series here. Use a labeled global risk proxy,
# not Turkish fund flows. Likewise IBIT is context for crypto, not altcoin flow.
PROXY = {"CRYPTO": "IBIT", "US": "IWM", "BIST": "SGOV"}
ARMS = ("observed", "positive", "negative")
KEYS = {f"flow_v1_{symbol}_{arm}" for symbol in PROXY.values() for arm in ARMS}


def flags(macro, seen):
    """Only attach to new first-seen observations; zero is not an outflow."""
    if macro.get("status") != "DATED_CONTEXT" or not 0 <= seen-macro["seen"] <= 7*86_400_000:
        return {}
    out = {}
    for symbol in sorted(set(PROXY.values())):
        flow = macro.get("provenance", {}).get(symbol, {}).get("flow_net_usd_m")
        if type(flow) not in (int, float) or not math.isfinite(flow):
            continue
        for arm, value in zip(ARMS, (True, flow > 0, flow < 0)):
            out[f"flow_v1_{symbol}_{arm}"] = value
    return out


def plans(market, specs, cohort, *, make_rule, rule_id):
    """Three arms share the same technical setup and observed-flow population."""
    tf = "15m" if market == "CRYPTO" else "1d"
    for direction, close, reaction, operator, threshold in (
        ("UP", "upper_close", "compression_release_up", "above", .02),
        ("DOWN", "lower_close", "compression_release_down", "below", -.02),
    ):
        setups = {"quiet_volume_z": [("quiet", True), ("volume_z2", True), (close, True)],
                  "compression_release": [(reaction, True)]}
        for key, spec in sorted(specs.items()):
            if (spec.get("family"), spec.get("frame"), spec.get("window"),
                spec.get("operator"), spec.get("threshold")) == (
                    "rolling_vwap_distance", tf, 20, operator, threshold):
                setups["compression_vwap20"] = [(reaction, True), (key, True)]
                break
        for setup, terms in setups.items():
            for arm in ARMS:
                proxy = PROXY[market]
                rule = make_rule(market, direction, terms + [(f"flow_v1_{proxy}_{arm}", True)])
                yield {"rule_id": rule_id(rule), "rule": rule, "cohort": cohort,
                       "dataset": digest([VERSION, proxy, setup, arm, rule]),
                       "stats": {}, "setup": setup, "arm": arm, "proxy": proxy}


# Port the GCR publisher-agreement principle, not its decisions or outcomes.
# IBIT is only macro context for the crypto universe, not altcoin fund flow.
PEER_VERSION="EAR.GCR-publisher-agreement.v1"
PEER_ARMS=("observed","positive","negative","conflict")
PEER_KEYS={f"flow_peer_v1_IBIT_{arm}" for arm in PEER_ARMS}
SHA=re.compile(r"[a-f0-9]{64}")

def peer_context(doc,seen):
    def mapping(v):return v if isinstance(v,dict) else {}
    entry=mapping(mapping(mapping(doc.get("continuity")).get("assets")).get("IBIT"))
    items=entry.get("candidates")
    if not isinstance(items,list):return None
    by={}
    for candidate in items:
        if not isinstance(candidate,dict):continue
        p=candidate.get("provider")
        if (p not in ("ETFIQ_HISTORY","ISHARES_HISTORY") or candidate.get("symbol")!="IBIT"
                or candidate.get("status")!="OBSERVED" or candidate.get("stale") is not False
                or mapping(candidate.get("provenance")).get("units")!="USD"):continue
        if p in by:return None
        by[p]=candidate
    if len(by)!=2:return None
    a,b=by["ETFIQ_HISTORY"],by["ISHARES_HISTORY"]
    end=a.get("flow_asof")
    if end!=b.get("flow_asof"):return None
    try:
        # Dates are source session dates, not fabricated publication clocks.
        from datetime import datetime,timezone
        end_ms=int(datetime.combine(date.fromisoformat(end),datetime.min.time(),timezone.utc).timestamp()*1000)
    except (ValueError,TypeError):return None
    if not 0<=seen-end_ms<=14*86400000:return None
    x,y=(mapping(mapping(v.get("horizons")).get("1H")) for v in (a,b))
    start=x.get("pressure_start")
    sessions=x.get("directional_sessions")
    if (not start or start!=y.get("pressure_start") or x.get("pressure_end")!=end or y.get("pressure_end")!=end
            or type(sessions) is not int or sessions<3 or sessions!=y.get("directional_sessions")):return None
    try:
        if date.fromisoformat(start)>=date.fromisoformat(end):return None
    except (TypeError,ValueError):return None
    if any(v.get("adaptive_version")!="adaptive-flow-v2.0" or not SHA.fullmatch(str(v.get("adaptive_source_digest",""))) for v in (x,y)):return None
    f,g=(mapping(v.get("adaptive_features")) for v in (x,y))
    if f.get("source_end")!=end or g.get("source_end")!=end:return None
    v,w=f.get("raw"),g.get("raw")
    if any(type(q) not in (int,float) or not math.isfinite(q) for q in (v,w)):return None
    return {"version":PEER_VERSION,"symbol":"IBIT","providers":["ETFIQ_HISTORY","ISHARES_HISTORY"],
            "start":start,"end":end,"sessions":sessions,"raw_values_usd_m":[v,w],
            "source_digests":[x["adaptive_source_digest"],y["adaptive_source_digest"]],
            "independent_upstream_proven":False,"research_only":True}

def peer_flags(macro,seen):
    if macro.get("status")!="DATED_CONTEXT" or not 0<=seen-macro["seen"]<=7*86400000:return {}
    p=macro.get("peer_flow")
    if not p or p.get("version")!=PEER_VERSION:return {}
    v,w=p["raw_values_usd_m"]
    if any(type(q) not in (int,float) or not math.isfinite(q) for q in (v,w)):return {}
    # Flat or opposite-signed inputs are distinct from an absent observation.
    signs=[(q>0)-(q<0) for q in (v,w)]
    return dict(zip((f"flow_peer_v1_IBIT_{k}" for k in PEER_ARMS),
                    (True,signs==[1,1],signs==[-1,-1],signs[0]!=signs[1])))

def peer_plans(specs,cohort,*,make_rule,rule_id):
    # Reuse the already-defined EAR technical entries, not GCR's entry rule.
    # All four arms have exactly the same observed-pair eligibility.
    for p in plans("CRYPTO",specs,cohort,make_rule=make_rule,rule_id=rule_id):
        if p["arm"]!="observed":continue
        terms=[tuple(t) for t in p["rule"]["terms"] if t[0]!="flow_v1_IBIT_observed"]
        for arm in PEER_ARMS:
            r=make_rule("CRYPTO",p["rule"]["direction"],terms+[(f"flow_peer_v1_IBIT_{arm}",True)])
            yield {"rule_id":rule_id(r),"rule":r,"cohort":cohort,
                   "dataset":digest([PEER_VERSION,p["setup"],arm,r]),"stats":{},
                   "setup":p["setup"],"arm":arm,"proxy":"IBIT_PUBLISHER_AGREEMENT"}
