"""Causal numeric representations for V18 adaptive research.

Each rule is a frozen, explicit transform/window/operator/threshold contract.
Missing history stays unknown.  Rolling baselines use strictly prior bars;
rolling VWAP is an observable average-cost proxy, never an investor cost basis.
"""
from __future__ import annotations

import math

SIGNED_THRESHOLDS = (0.0, .01, .03, .06)
Z_THRESHOLDS = (1.0, 2.0, 3.0)
ROBUST_Z_THRESHOLDS = (1.5, 3.0)
DISTANCE_THRESHOLDS = (0.0, .02, .05)


def _two_sided(family, windows, thresholds):
    for window in windows:
        for threshold in thresholds:
            yield {"kind":"numeric","family":family,"window":window,
                   "operator":"above","threshold":threshold}
            yield {"kind":"numeric","family":family,"window":window,
                   "operator":"below","threshold":-threshold}


def catalog(frame):
    """Finite preregistered grid; identical semantics on every supported frame."""
    specs=[]
    for family in ("return_pct","log_return"):
        specs.extend(_two_sided(family,(1,2,4,8,16,32),SIGNED_THRESHOLDS))
    for family in ("price_z","volume_z","range_z"):
        specs.extend(_two_sided(family,(20,50),Z_THRESHOLDS))
    for family in ("robust_price_z","robust_volume_z"):
        specs.extend(_two_sided(family,(20,50),ROBUST_Z_THRESHOLDS))
    for family in ("sma_distance","ema_distance","rolling_vwap_distance"):
        specs.extend(_two_sided(family,(10,20,50),DISTANCE_THRESHOLDS))
    for family in ("slope_pct","acceleration"):
        specs.extend(_two_sided(family,(4,8,20),SIGNED_THRESHOLDS[:-1]))
    for family in ("price_percentile","volume_percentile"):
        for window in (20,50):
            for op,threshold in (("below",.1),("below",.2),("above",.8),("above",.9)):
                specs.append({"kind":"numeric","family":family,"window":window,
                              "operator":op,"threshold":threshold})
    for window in (20,50):
        for op,threshold in (("above",1.0),("above",2.0)):
            specs.append({"kind":"numeric","family":"realized_vol_z","window":window,
                          "operator":op,"threshold":threshold})
    # Append-only numeric families; existing frozen IDs are unchanged.
    specs.extend(_two_sided("robust_dollar_volume",(20,50),ROBUST_Z_THRESHOLDS))
    specs.extend(_two_sided("atr_normalized_gap",(14,20),(.25,.5,1.,1.5)))
    specs.extend(_two_sided("return_efficiency",(10,20,50),(.2,.4,.6)))
    for n in (20,50):
        for op,t in (("below",.5),("below",.75),("above",1.25),("above",1.5)):
            specs.append({"kind":"numeric","family":"parkinson_ratio","window":n,
                          "operator":op,"threshold":t})
    return [{**s,"frame":frame,"average_cost_claim":False,
             "rolling_vwap_is_observable_cost_proxy":s["family"]=="rolling_vwap_distance"}
            for s in specs]


def _prior_z(x,n):
    mean=x.shift(1).rolling(n).mean()
    std=x.shift(1).rolling(n).std()
    return (x-mean)/std.where(std>1e-12)


def _robust_z(x,n):
    import numpy as np
    prior=x.shift(1).rolling(n)
    med=prior.median()
    mad=prior.apply(lambda a: float(np.median(np.abs(a-np.median(a)))),raw=True)
    return (x-med)/(1.4826*mad).where(mad>1e-12)


def _percentile(x,n):
    import numpy as np
    values=x.to_numpy(dtype=float);out=np.full(len(values),np.nan)
    for i,value in enumerate(values):
        prior=values[max(0,i-n):i]
        prior=prior[np.isfinite(prior)]
        if len(prior)==n and np.isfinite(value):
            out[i]=(np.count_nonzero(prior<value)+.5*np.count_nonzero(prior==value))/n
    return x.__class__(out,index=x.index)


def values(frame,spec,cache=None):
    """Return a continuous causal series; cache shares expensive transforms."""
    cache={} if cache is None else cache
    family,n=spec["family"],int(spec["window"])
    key=(family,n)
    if key in cache:return cache[key]
    c=frame.close.astype(float);v=frame.volume.astype(float)
    rng=(frame.high-frame.low)/c.where(c.abs()>1e-12)
    if family=="return_pct":result=c/c.shift(n)-1
    elif family=="log_return":
        import numpy as np
        result=np.log(c/c.shift(n))
    elif family=="price_z":result=_prior_z(c,n)
    elif family=="volume_z":result=_prior_z(v,n)
    elif family=="range_z":result=_prior_z(rng,n)
    elif family=="robust_price_z":result=_robust_z(c,n)
    elif family=="robust_volume_z":result=_robust_z(v,n)
    elif family=="sma_distance":
        base=c.shift(1).rolling(n).mean();result=c/base.where(base.abs()>1e-12)-1
    elif family=="ema_distance":
        base=c.shift(1).ewm(span=n,min_periods=n,adjust=False).mean();result=c/base.where(base.abs()>1e-12)-1
    elif family=="rolling_vwap_distance":
        typical=(frame.high+frame.low+frame.close)/3
        denom=v.rolling(n).sum();proxy=(typical*v).rolling(n).sum()/denom.where(denom>0)
        result=c/proxy.where(proxy.abs()>1e-12)-1
    elif family=="slope_pct":result=(c/c.shift(n)-1)/n
    elif family=="acceleration":
        speed=c/c.shift(n)-1;result=speed-speed.shift(n)
    elif family=="price_percentile":result=_percentile(c,n)
    elif family=="volume_percentile":result=_percentile(v,n)
    elif family=="realized_vol_z":
        realized=c.pct_change().rolling(max(2,n//4)).std();result=_prior_z(realized,n)
    elif family=="robust_dollar_volume":
        import numpy as np
        result=_robust_z(np.log((c*v).where(v>0)),n)
    elif family=="atr_normalized_gap":
        import pandas as pd
        tr=pd.concat([frame.high-frame.low,(frame.high-c.shift()).abs(),(frame.low-c.shift()).abs()],axis=1).max(axis=1)
        base=tr.shift().rolling(n).mean();result=(frame.open-c.shift())/base.where(base>1e-12)
    elif family=="return_efficiency":
        base=c.diff().abs().rolling(n).sum();result=(c-c.shift(n))/base.where(base>1e-12)
    elif family=="parkinson_ratio":
        import numpy as np
        v2=np.log(frame.high/frame.low).pow(2)
        base=v2.shift().rolling(n).mean()
        result=v2.rolling(max(3,n//4)).mean()/base.where(base>1e-12)
    else:raise ValueError("UNKNOWN_NUMERIC_FAMILY")
    cache[key]=result
    return result


def signal(frame,spec,cache=None):
    import numpy as np
    raw=values(frame,spec,cache)
    threshold=float(spec["threshold"]);op=spec["operator"]
    if not math.isfinite(threshold) or op not in ("above","below"):
        raise ValueError("INVALID_NUMERIC_RULE")
    valid=np.isfinite(raw.to_numpy(dtype=float))
    selected=(raw>=threshold if op=="above" else raw<=threshold)
    return selected.fillna(False),valid
