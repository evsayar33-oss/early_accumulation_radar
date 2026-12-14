"""V18: event discovery, adaptive experiment memory and independent frozen forward studies.

Historical OHLC outcomes are retrospective discovery, NOT first-seen signals.
The immutable forward ledger starts at the actual fetch time, and never uses
an open preceding that time. Existing V3/V8--V17 records are read-only.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import os

from radar.ledger import canonical, digest, read_verify
import base64
import zlib
from research_v4 import v18_sources as source
from research_v4 import v18_archive, v18_flow_synthesis, v18_crypto_supply_synthesis, v18_history, v18_replay, v18_publisher_agreement
from research_v4 import v18_strategy_coverage as strategy_coverage
from research_v4 import v18_strategy_forward as strategy_forward
from research_v4 import v18_negative_memory as negative_memory
from research_v4.v18_reuse import RestoredPrior
from research_v4.v18_replay_summary import ReplaySummary
from research_v4.v18_projected_history import ProjectedHistory, ProjectionBudgetExceeded
from research_v4.multimarket_exploratory import COST

VERSION = "EAR.adaptive.v18.1"
DAY = 86_400_000
HORIZON = {"CRYPTO":16,"BIST":5,"US":5}
THRESHOLD = {"CRYPTO":12.0,"BIST":12.0,"US":15.0}
MARKETS = tuple(HORIZON)
DIRECTIONS = ("UP","DOWN")
MAX_EXPERIMENTS = 36
HISTORICAL_WINDOWS = {"CRYPTO":12,"BIST":48,"US":48}
MIN_CASES = 30
MIN_CONTROLS = 200
TRIAL_DAYS = 30
GRACE_DAYS = 14
MAX_HISTORY_ROWS = 30_000
MAX_SHARD_BYTES = 8 * 1024 * 1024
MAX_COMPRESSED_STATE = 96 * 1024 * 1024
NATIVE = ("volume_high","volume_z2","volume_ratio_125","volume_ratio_300","quiet","compression",
          "upper_close","lower_close","range_expansion","range_ratio_150","range_ratio_300",
          "prior_drawdown","breakout","breakdown","taker_buy","taker_sell",
          "compression_release_up","compression_release_down","volume_absorption",
          "failed_breakout","failed_breakdown","quiet_accumulation","quiet_distribution",
          "oi_rise","funding_positive","basis_positive","tight_spread")
MACRO = tuple("macro_"+s+"_inflow" for s in ("SPY","IWM","IBIT","ETHA","GLD","SGOV"))
CONTEXT_WIDTH = {"8h":8*3600000,"12h":12*3600000,"1d":24*3600000}
FRAMES = {"CRYPTO":("15m","30m","1h","2h","4h","8h","12h","1d"),"BIST":("1d","1w"),"US":("1d","1w")}
FRAME_WIDTH = {"30m":1_800_000,"1h":3_600_000,"2h":7_200_000,"4h":14_400_000}
MAX_TERMS = 6
PAIR_PROPOSAL_LIMIT = 96

def utc(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).isoformat()

def clean_json(x):
    return json.loads(canonical(x))

def catalog(market,generation=0,retained=None,keep=None):
    """Actual Eaverse grammar + indicator evaluator, commit-pinned by workflow.
    Same feature IDs across all runs; deliberately not a claim of exhaustive tests.
    """
    from eaverse import indicator_bank as bank, parameter_grid
    from research_v4.v18_numeric import catalog as numeric_catalog
    result={}
    frames=FRAMES[market]
    for frame in frames:
        for name in bank.FAMILIES:
            for i in range(2):
                seed=digest([VERSION,market,frame,name,i])
                spec=bank.choose(name,random.Random(seed),default=i==0,frame=frame)
                result["e_"+digest([frame,spec])[:12]]={"frame":frame,"rule":spec}
        for spec in numeric_catalog(frame):
            result["n_"+digest([VERSION,market,spec])[:12]]=spec
    if generation:
        for slot in range(12):
            frame=frames[(generation+slot)%len(frames)]
            name=bank.FAMILIES[(generation*6+slot)%len(bank.FAMILIES)]
            spec=bank.choose(name,random.Random(digest([VERSION,market,generation,slot])),frame=frame)
            key="e_"+digest([frame,spec])[:12]
            if key not in result:result[key]={"frame":frame,"rule":spec,"generation":generation}
        # Additional immutable-grid proposals, independent of the old seeded
        # variations. Round-robin across families AND actual source frames.
        grid_groups=[(f,"bank:"+name) for f in frames for name in bank.FAMILIES]
        for slot in range(8):
            round_index,group_index=divmod(generation*8+slot,len(grid_groups))
            frame,family=grid_groups[group_index]
            neighbors=parameter_grid.neighbors(family,frame)
            # Near-neighbor coverage first. Exact combinations continue on
            # Eaverse; this is a bounded prospective proposal stream.
            spec=neighbors[round_index%len(neighbors)]["rule"]
            key="e_"+digest([frame,spec])[:12]
            if key not in result:result[key]={"frame":frame,"rule":spec,"generation":generation,
                                             "origin":"eaverse.parameter-grid-v1"}
        # Preserve frozen/active-paper parameters; retire only unneeded old
        # proposals, not observations or negative results.
        for key,spec in (retained or {}).items():
            if key not in result and (spec.get("generation",0)>=generation-8 or key in (keep or set())):
                result[key]=spec
    return result

def compute_flags(bars, market, specs, context_bars=None):
    import numpy as np
    import pandas as pd
    from research_v4.v18_numeric import signal as numeric_signal

    def evaluate_indicator(data, spec, cache):
        if spec.get("kind") == "numeric":
            return numeric_signal(data, spec, cache)
        from eaverse.indicator_bank import signal
        return signal(data, spec["rule"])

    frame=pd.DataFrame(bars)
    c,h,l,v=frame.close,frame.high,frame.low,frame.volume
    rng=(h-l)/c
    prior_vol=v.shift(1).rolling(20)
    prior_rng=rng.shift(1).rolling(20).median()
    ret=c.pct_change(4)
    location=(c-l)/(h-l).where(h>l)
    def compare(series, op):
        return [(bool(op(x)) if np.isfinite(x) else None) for x in series]
    volume_ratio=v/prior_vol.median().where(prior_vol.median()>0)
    range_ratio=rng/prior_rng.where(prior_rng>0)
    flags={
        "volume_high":compare(volume_ratio,lambda x:x>=1.8),
        "volume_z2":compare((v-prior_vol.mean())/prior_vol.std().where(prior_vol.std()>0),lambda x:x>=2),
        "volume_ratio_125":compare(volume_ratio,lambda x:x>=1.25),
        "volume_ratio_300":compare(volume_ratio,lambda x:x>=3),
        "quiet":compare(ret,lambda x:abs(x)<=.03),
        "compression":compare(rng.rolling(4).median()/prior_rng.where(prior_rng>0),lambda x:x<=.65),
        "upper_close":compare(location,lambda x:x>=.8),
        "lower_close":compare(location,lambda x:x<=.2),
        "range_expansion":compare(range_ratio,lambda x:x>=2),
        "range_ratio_150":compare(range_ratio,lambda x:x>=1.5),
        "range_ratio_300":compare(range_ratio,lambda x:x>=3),
        "prior_drawdown":compare(c/c.shift(1).rolling(20).max()-1,lambda x:x<=-.1),
        "breakout":compare(c/h.shift(1).rolling(20).max()-1,lambda x:x>0),
        "breakdown":compare(c/l.shift(1).rolling(20).min()-1,lambda x:x<0),
    }
    buy=frame.get("buy_fraction",pd.Series(np.nan,index=frame.index))
    flags["taker_buy"]=compare(buy,lambda x:x>.65)
    flags["taker_sell"]=compare(buy,lambda x:x<.35)
    def prior_any(name,i,n=8):
        values=flags[name][max(0,i-n):i]
        return any(x is True for x in values) if values else False
    # Ordered mechanisms are evaluated causally: the precursor must exist on a
    # completed earlier bar and the release/confirmation on the current bar.
    flags["compression_release_up"]=[prior_any("compression",i) and flags["range_expansion"][i] is True and flags["upper_close"][i] is True for i in range(len(frame))]
    flags["compression_release_down"]=[prior_any("compression",i) and flags["range_expansion"][i] is True and flags["lower_close"][i] is True for i in range(len(frame))]
    flags["volume_absorption"]=[flags["volume_z2"][i] is True and flags["quiet"][i] is True for i in range(len(frame))]
    flags["failed_breakout"]=[prior_any("breakout",i,4) and flags["lower_close"][i] is True for i in range(len(frame))]
    flags["failed_breakdown"]=[prior_any("breakdown",i,4) and flags["upper_close"][i] is True for i in range(len(frame))]
    flags["quiet_accumulation"]=[flags["quiet"][i] is True and flags["volume_ratio_125"][i] is True and flags["upper_close"][i] is True for i in range(len(frame))]
    flags["quiet_distribution"]=[flags["quiet"][i] is True and flags["volume_ratio_125"][i] is True and flags["lower_close"][i] is True for i in range(len(frame))]
    errors={}
    aggregated={}
    numeric_caches=defaultdict(dict)
    for key,spec in specs.items():
        try:
            tf=spec["frame"]
            if market=="CRYPTO" and tf in CONTEXT_WIDTH:
                if tf not in aggregated:
                    width=CONTEXT_WIDTH[tf]
                    groups=defaultdict(list)
                    for b in context_bars or []:
                        groups[b["start"]//width].append(b)
                    blocks=[];ends=[]
                    for bucket,chunk in sorted(groups.items()):
                        required=width//source.CONTEXT_BAR_MS
                        if (len(chunk)!=required or chunk[0]["start"]!=bucket*width
                                or chunk[-1]["end"]!=(bucket+1)*width or not valid_path(chunk,market)):
                            continue
                        blocks.append({"open":chunk[0]["open"],"high":max(b["high"] for b in chunk),
                                       "low":min(b["low"] for b in chunk),"close":chunk[-1]["close"],
                                       "volume":sum(b["volume"] for b in chunk)})
                        ends.append(chunk[-1]["end"])
                    bounds=[0]+[i for i in range(1,len(ends)) if ends[i]-ends[i-1]!=width]+[len(ends)]
                    aggregated[tf]=[(pd.DataFrame(blocks[a:z]),ends[a:z])
                                    for a,z in zip(bounds,bounds[1:]) if z>a]
                by_end={}
                for part,(larger,ends) in enumerate(aggregated[tf]):
                    f,ok=evaluate_indicator(larger,spec,numeric_caches[(tf,part)])
                    by_end.update(zip(ends,[bool(x) if bool(y) else None for x,y in zip(f,ok)]))
                flags[key]=[by_end.get(b["end"]//CONTEXT_WIDTH[tf]*CONTEXT_WIDTH[tf]) for b in bars]
            elif tf in ("1d","15m"):
                f,ok=evaluate_indicator(frame,spec,numeric_caches[tf])
                flags[key]=[bool(x) if bool(y) else None for x,y in zip(f,ok)]
            else:
                if tf not in aggregated:
                    groups=defaultdict(list)
                    width=FRAME_WIDTH.get(tf)
                    for i,b in enumerate(bars):
                        if width:
                            bucket=b["start"]//width
                        else:
                            date=datetime.fromtimestamp(b["start"]/1000,timezone.utc).date()
                            bucket=(date.toordinal()-date.weekday())//7
                        groups[bucket].append(i)
                    blocks=[];ends=[]
                    for indexes in groups.values():
                        chunk=[bars[i] for i in indexes]
                        if width:
                            if len(chunk)!=width//source.BAR_MS or chunk[0]["start"]%width or not valid_path(chunk,market):continue
                        else:
                            # Avoid partially observed calendar weeks.
                            if datetime.fromtimestamp(chunk[-1]["start"]/1000,timezone.utc).weekday()!=4 or len(chunk)<3:continue
                        blocks.append({"open":chunk[0]["open"],"high":max(b["high"] for b in chunk),
                                      "low":min(b["low"] for b in chunk),"close":chunk[-1]["close"],
                                      "volume":sum(b["volume"] for b in chunk)})
                        ends.append(chunk[-1]["end"])
                    aggregated[tf]=(pd.DataFrame(blocks),ends)
                larger,ends=aggregated[tf]
                if larger.empty:
                    flags[key]=[None]*len(bars);continue
                f,ok=evaluate_indicator(larger,spec,numeric_caches[tf])
                from bisect import bisect_right
                vals=[bool(x) if bool(y) else None for x,y in zip(f,ok)]
                positions=[bisect_right(ends,b["end"])-1 for b in bars]
                flags[key]=[vals[i] if i>=0 else None for i in positions]
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            flags[key]=[None]*len(frame)
            errors[key]=type(exc).__name__
    return flags,errors

def valid_path(bars,market):
    if not bars:
        return False
    for a,b in zip(bars,bars[1:]):
        if market=="CRYPTO" and b["start"]!=a["end"]:
            return False
        if market!="CRYPTO" and not 0<b["start"]-a["start"]<=7*DAY:
            return False
        if abs(b["open"]/a["close"]-1)>.75:
            return False
    return True

def outcome(bars, market, start_after, *, historical=False, now=None):
    """The first entry is strictly after first observation (or >= next bar for retrospective).
    Return mark-based outcome only. Never infer a missing bar or exact execution.
    """
    n=HORIZON[market]
    available=[b for b in bars if b["start"]>start_after or (historical and b["start"]==start_after)]
    if len(available)<n:
        return None
    window=available[:n]
    start=window[0]["start"]
    # No delayed/stale fill is silently substituted.
    delay=source.BAR_MS*2 if market=="CRYPTO" else 7*DAY
    if start-start_after>delay or not valid_path(window,market):
        return {"status":"CENSORED_GAP_OR_SCALE_CHANGE"}
    if now is not None and window[-1]["end"]>now:
        return None
    entry=window[0]["open"]
    exit_=window[-1]["close"]
    gross=100*(exit_/entry-1)
    up=100*(max(b["high"] for b in window)/entry-1)
    down=100*(min(b["low"] for b in window)/entry-1)
    # Extreme moves are retained unless likely split/rebase; no future-based signal deletion.
    if max(up,-down)>75:
        return {"status":"CENSORED_POSSIBLE_REBASE"}
    t=THRESHOLD[market]
    if market!="CRYPTO":
        up,down=gross,gross
    label="BOTH" if up>=t and down<=-t else "UP" if up>=t else "DOWN" if down<=-t else "NONE"
    return {"status":"COMPLETE_MARK_ONLY","label":label,"entry":start,"end":window[-1]["end"],
            "entry_open":entry,"exit_close":exit_,"gross_pct":round(gross,8),
            "up_pct":round(up,8),"down_pct":round(down,8),
            "bars_sha":digest(window),"bars":window,"first_next_open_is_not_verified_fill":True}

def obs_id(market,symbol,venue,stamp,kind,cohort=None):
    # No re-enrolment after source revisions or code changes.
    return digest([market,symbol,stamp,kind]+([cohort] if cohort else []))

def liquidity(bars,i):
    vol=sum(b["volume"]*b["close"] for b in bars[max(0,i-19):i+1])
    return "L" if vol<1e6 else "M" if vol<1e7 else "H"

def firstseen_flags(micro, macro, market, seen):
    result={}
    if micro and abs(micro.get("ts",0)-seen)<=15*60_000:
        for name,key,threshold in (("funding_positive","funding_rate_pct",0),
                                   ("basis_positive","mark_basis_bps",0),("tight_spread","spread_bps",10)):
            x=micro.get(key)
            if isinstance(x,(int,float)) and math.isfinite(x):
                result[name]=x<threshold if name=="tight_spread" else x>threshold
    if macro.get("status")=="DATED_CONTEXT" and macro["seen"]<=seen:
        result.update(macro["flags"])
        result.update(v18_flow_synthesis.flags(macro,seen))
    if market=="CRYPTO":result.update(v18_publisher_agreement.flags(macro,seen))
    return result

def records_from_panel(key,panel,asof,specs,known,allow_forward,macro):
    market,symbol,venue=key
    if market=="CRYPTO" and panel.get("cohort")!=source.COHORT:
        raise ValueError("V18_UNVERIFIED_CRYPTO_UNDERLYING")
    bars=panel["bars"]
    if not bars or any(b["end"]>asof for b in bars):raise ValueError("FUTURE_BAR_INPUT")
    # A gap/scale discontinuity resets all recursive indicator history.
    last_break=max((i for i in range(1,len(bars)) if not valid_path(bars[i-1:i+1],market)),default=0)
    bars=bars[last_break:]
    if len(bars)<61:return [],{}
    flagrows,errors=compute_flags(bars,market,specs,panel.get("context_bars"))
    rows=[]
    n=HORIZON[market]
    # Nonoverlapping retrospective blocks; uniformly sample across the available
    # series (not on the realized winners). Crypto uses fixed UTC 4h boundaries.
    anchors=[i for i in range(60,len(bars)-n)
             if (bars[i]["end"]%(n*source.BAR_MS)==0 if market=="CRYPTO" else datetime.fromtimestamp(bars[i]["start"]/1000,timezone.utc).weekday()==4)]
    cap=HISTORICAL_WINDOWS[market]
    if len(anchors)>cap:
        anchors=[anchors[j*(len(anchors)-1)//(cap-1)] for j in range(cap)]
    def flags_at(i):
        return {k:v[i] for k,v in flagrows.items() if v[i] is not None}
    def usable(i):
        return valid_path(bars[max(0,i-90):i+1],market) and bool(flags_at(i))
    def make(i,kind,seen):
        bar=bars[i]
        context=[b for b in panel.get("context_bars",[]) if b["end"]<=bar["end"]]
        receipt={"native_frame":"4h","venue":venue,"bars":len(context),
                 "first_start":context[0]["start"],"last_end":context[-1]["end"],
                 "sha256":digest(context)} if context else None
        return {"context_receipt":receipt,"id":obs_id(market,symbol,venue,bar["end"],kind,panel.get("cohort")), "kind":kind,"market":market,
                "symbol":symbol,"venue":venue,"anchor":bar["end"],"seen":seen,"liquidity":liquidity(bars,i),
                "features":flags_at(i),"asof_bar_sha":digest(bars[max(0,i-90):i+1]),
                "corroboration":panel["corroboration"],"source_sha":panel.get("source_sha"),
                "cohort":panel.get("cohort"),"underlying_metadata":panel.get("underlying_metadata"),
                "method":VERSION,"feature_catalog_keys":sorted(specs),"prior_move_pct":round(100*(bar["close"]/bars[max(0,i-(8 if market=="CRYPTO" else 1))]["close"]-1),6)}
    for i in anchors:
        if not usable(i):continue
        row=make(i,"HISTORICAL_DISCOVERY",asof)
        if row["id"] in known:continue
        o=outcome(bars[i+1:],market,row["anchor"],historical=True,now=asof)
        if o and o["status"]=="COMPLETE_MARK_ONLY":
            row["outcome"]=o
            rows.append(row)
    i=len(bars)-1
    last=bars[i]
    # Latest completed bar actually received; no stale signal on an old sample.
    age_limit=45*60_000 if market=="CRYPTO" else 4*DAY
    if allow_forward and i>=60 and 0<=asof-last["end"]<=age_limit and usable(i):
        row=make(i,"FIRST_SEEN",asof)
        row["features"].update(firstseen_flags(panel.get("asof_microstructure"),macro,market,asof))
        row["macro_sha"]=macro.get("sha")
        micro=panel.get("asof_microstructure") or {}
        row["micro"]={k:micro[k] for k in ("ts","oi_contracts","funding_rate_pct","spread_bps","mark_basis_bps") if k in micro}
        if row["id"] not in known:
            rows.append(row)
    return rows,errors

def iter_state(path, *, streaming=True, _sealed_receipt=None):
    """Stream verified logical batches; existing callers still replay from genesis."""
    root=Path(path)
    if not root.exists():return
    active=sorted(root.glob("ledger-*.jsonl"))
    if sum(f.stat().st_size for f in active)>MAX_COMPRESSED_STATE:raise ValueError("V18_STATE_CAPACITY_ARCHIVE_REQUIRED")
    rows=v18_archive.manifest(root) if _sealed_receipt is not None and not active else None
    files=(v18_archive.sparse_files(root) if streaming and v18_archive.sparse_enabled()
           else v18_archive.combined_files(root,streaming=streaming))
    tail=None;count=0
    for tail in v18_replay.iter_verified_files(files,digest=digest,decode=v18_history.decode):
        count+=1
        yield tail
    # A proof exists only after a complete, successful replay of a sealed prefix.
    # It is process-local, not a persisted or untrusted cache assertion.
    if rows and rows==v18_archive.manifest(root) and not list(root.glob("ledger-*.jsonl")):
        _sealed_receipt.append(v18_replay.capture(root,rows,tail,count))


@contextmanager
def verified_prior_history(path):
    receipt=[]
    with v18_history.verified_history(iter_state(path,_sealed_receipt=receipt)) as history:
        history._sealed_prefix=receipt[0] if receipt else None
        yield history


def read_state(path):
    return list(iter_state(path,streaming=False))

def append_batch(path, prior, batch):
    """Append one logical batch as one or more hash-linked physical records.

    Oversized coverage batches cannot be dropped. Preflight every shard and
    total bytes, preserving prior bytes, ordering and the logical restore API.
    """
    root=Path(path);root.mkdir(parents=True,exist_ok=True)
    stamp=max(batch["observed_ms"],prior[-1]["scan_utc_ms"]+1 if prior else 1)
    prev=prior[-1]["sha256"] if prior else "GENESIS"
    encoded=base64.b64encode(zlib.compress(canonical(batch).encode(),9)).decode()
    def make(payload,clock,parent,part=None):
        record={"observed_ms":batch["observed_ms"],"scan_utc_ms":clock,"prev_sha256":parent,"compressed":payload}
        if part is not None:record["fragment"]=part
        record["sha256"]=digest(record)
        return record,(canonical(record)+"\n").encode()
    record,line=make(encoded,stamp,prev)
    records=[(record,line)]
    if len(line)>MAX_SHARD_BYTES:
        logical_id=digest(encoded)
        # Reserve header space, including hashes, clock and fragment index.
        chunk=MAX_SHARD_BYTES-512
        if chunk<=0:raise ValueError("V18_SHARD_HEADER_CAPACITY")
        pieces=[encoded[i:i+chunk] for i in range(0,len(encoded),chunk)]
        records=[]
        for i,piece in enumerate(pieces):
            record,line=make(piece,stamp+i,prev,{"id":logical_id,"index":i,"total":len(pieces)})
            if len(line)>MAX_SHARD_BYTES:raise ValueError("V18_SHARD_HEADER_CAPACITY")
            records.append((record,line));prev=record["sha256"]
    files=sorted(root.glob("ledger-*.jsonl"));sizes={f:f.stat().st_size for f in files}
    prefix=getattr(prior,"_sealed_prefix",None) if isinstance(prior,(v18_history.SpillHistory,ProjectedHistory)) else None
    if prefix is not None:
        if files:raise ValueError("V18_VERIFIED_PREFIX_CHANGED")
        v18_replay.check_prefix(prefix,root,v18_archive.manifest(root),prior[-1],len(prior))
    if sum(sizes.values())+sum(len(line) for _,line in records)>MAX_COMPRESSED_STATE:
        raise ValueError("V18_STATE_CAPACITY_ARCHIVE_REQUIRED")
    original=dict(sizes);index=int(files[-1].stem.split("-")[-1]) if files else len(v18_archive.manifest(root))
    try:
        for record,line in records:
            current=root/f"ledger-{index:06d}.jsonl"
            if sizes.get(current,0)+len(line)>MAX_SHARD_BYTES:
                index+=1;current=root/f"ledger-{index:06d}.jsonl"
            with current.open("ab") as f:f.write(line)
            sizes[current]=sizes.get(current,0)+len(line)
        tail=None
        if prefix is None:
            for tail in iter_state(root):pass
        else:
            # Recheck every original physical shard SHA before reusing its
            # already verified logical prefix. Decode only the new suffix.
            rows=v18_archive.manifest(root)
            v18_replay.check_prefix(prefix,root,rows,prior[-1],len(prior))
            if v18_archive.sparse_enabled():
                suffix=v18_archive.verified_suffix(root,rows,prefix.shard_count)
            else:
                suffix=v18_archive.combined_files(root,streaming=True)[prefix.shard_count:]
            n=0
            for tail in v18_replay.iter_verified_files(suffix,digest=digest,decode=v18_history.decode,
                    start=prefix.shard_count,prev=prefix.tail_sha256,last=prefix.tail_scan_ms):
                n+=1
            if n!=1:raise ValueError("V18_UNEXPECTED_APPEND_BATCH_COUNT")
            print("V18_INCREMENTAL_APPEND",json.dumps({"verified_prefix_batches":prefix.batch_count,
                  "verified_prefix_shards":prefix.shard_count,"verified_prefix_bytes":sum(r["bytes"] for r in rows),
                  "decoded_new_batches":n},sort_keys=True),flush=True)
        if tail is None or tail["sha256"]!=record["sha256"]:raise ValueError("V18_LEDGER_NOT_VERIFIED")
    except Exception:
        # A failed local append must not leave a partial logical batch.
        for file in root.glob("ledger-*.jsonl"):
            if file not in original:file.unlink()
            elif file.stat().st_size!=original[file]:
                with file.open("r+b") as f:f.truncate(original[file])
        raise
    return record

def restore(batches, *, _state=None):
    observations,settlements,attempts,locks,decisions,shadows,cursor=(
        ({},{},{},{},{},{},0) if _state is None else _state)
    for b in batches:
        if b.get("schema")!=VERSION:
            raise ValueError("V18_LEDGER_SCHEMA")
        for row in b["observations"]:
            if row["id"] in observations:raise ValueError("V18_DUPLICATE_OBSERVATION")
            observations[row["id"]]=row
        for row in b["settlements"]:
            i=row["id"]
            if i not in observations or i in settlements:raise ValueError("V18_INVALID_SETTLEMENT")
            settlements[i]=row["outcome"]
        for a in b["attempts"]:attempts[a["rule_id"]]=a
        for x in b["locks"]:locks[x["id"]]=x
        for x in b["decisions"]:
            decisions[x["lock_id"]]=x
            lock=locks.get(x["lock_id"])
            if lock and lock["rule_id"] in attempts and x["status"]=="FORWARD_FAILED_OR_INSUFFICIENT":
                attempts[lock["rule_id"]]={**attempts[lock["rule_id"]],"forward_failed":True,
                    "forward_checks":x["receipt"]["checks"]}
        for x in b.get("strategy_forward_decisions",[]):
            if x["status"]=="STRATEGY_FORWARD_NOT_REPLICATED" and x["rule_id"] in attempts:
                attempts[x["rule_id"]]={**attempts[x["rule_id"]],"forward_failed":True,
                    "forward_checks":(x.get("independent_receipt") or {}).get("checks",{})}
        for x in b.get("shadows",[]):shadows[x["lock_id"]]=x
        cursor=b["cursor"]
    return observations,settlements,attempts,locks,decisions,shadows,cursor

def materialize_research(history, *, initial=None):
    state,summary=(None,ReplaySummary(source.COHORT)) if initial is None else initial
    state=restore(summary.stream(history),_state=state)
    print("V18_RESEARCH_PROJECTION",json.dumps({"verified_batches":summary.batches,
          "shared_materialization_passes":1,"attempts":summary.attempts,
          "forward_registrations":len(summary.forward[0])},sort_keys=True),flush=True)
    return state,summary


@contextmanager
def verified_projected_prior(path):
    """Materialize directly from the fully verified ledger, without a batch spool."""
    from research_v4 import v18_materialized as persistent
    directory=os.getenv('V18_MATERIALIZED_CACHE')
    warm=persistent.load(path,directory,source.COHORT) if directory else None
    if warm is not None:
        prior,initial,rows,files,saved=warm
        try:
            suffix=files
            suffix_count=len(rows)-saved['shards']
            batches=v18_replay.iter_verified_files(suffix,digest=digest,decode=v18_history.decode,
                start=saved['shards'],prev=saved['tail_sha256'],last=saved['tail_scan_ms']) if suffix_count else ()
            materialized=RestoredPrior(prior,lambda _:materialize_research(prior.capture(batches),initial=initial))
        except ProjectionBudgetExceeded:
            # Drop partially applied cache state before the original full replay.
            del prior,initial,warm
        else:
            prior._sealed_prefix=v18_replay.capture(path,rows,prior[-1],len(prior))
            # Refresh before reaching the suffix ceiling; never rewrite source evidence.
            if suffix_count>=persistent.REFRESH_SUFFIX_SHARDS:
                try:
                    persistent.save(path,directory,prior,*materialized.state)
                except (OSError,ValueError,TypeError) as exc:
                    persistent.cache_skip('OPTIONAL_REFRESH_FAILED',error_type=type(exc).__name__)
            print("V18_MATERIALIZED_REUSE",json.dumps({"reused_batches":saved['batches'],
                  "decoded_batches":len(prior)-saved['batches'],"logical_batches":len(prior)},sort_keys=True),flush=True)
            yield prior,materialized
            return
    prior=ProjectedHistory()
    receipt=[]
    try:
        materialized=RestoredPrior(prior,lambda _:materialize_research(
            prior.capture(iter_state(path,_sealed_receipt=receipt))))
    except ProjectionBudgetExceeded:
        # A catalogue budget miss is not evidence failure. Preserve the existing
        # disk-spill fallback; all other validation errors propagate unchanged.
        print("V18_PROJECTED_HISTORY_FALLBACK",flush=True)
        with verified_prior_history(path) as old:
            yield old,RestoredPrior(old,materialize_research)
        return
    prior._sealed_prefix=receipt[0] if receipt else None
    if directory and prior._sealed_prefix is not None:
        try:
            persistent.save(path,directory,prior,*materialized.state)
        except (OSError,ValueError,TypeError) as exc:
            persistent.cache_skip('OPTIONAL_SAVE_FAILED',error_type=type(exc).__name__)
    print("V18_PROJECTED_HISTORY",json.dumps({"batches":len(prior),
          "catalogue_versions":len(prior.catalogues),"catalogue_bytes":prior.catalogue_bytes,
          "batch_spool_bytes":0},sort_keys=True),flush=True)
    yield prior,materialized


def retained_catalogues(prior,keep):
    last_catalog=prior[-1].get("catalog",{}) if prior else {}
    retained={m:dict(last_catalog.get(m,{})) for m in MARKETS}
    for m in MARKETS:
        missing={k for k in keep if k.startswith(("e_","n_")) and k not in retained[m]}
        history=prior.catalogue_history() if isinstance(prior,ProjectedHistory) else reversed(prior)
        for b in history:
            if not missing:break
            available=b.get("catalog",{}).get(m,{})
            for key in tuple(missing.intersection(available)):
                retained[m][key]=available[key];missing.remove(key)
    return retained


def predicate(features,rule):
    vals=[]
    for key,wanted in rule["terms"]:
        val=features.get(key)
        if type(val) is not bool:
            return None
        vals.append(val==wanted)
    return all(vals) if rule.get("operator","all")=="all" else any(vals)

def rule_id(rule):
    r=dict(rule);r["terms"]=sorted(r["terms"])
    return digest([VERSION,r])

def rule(market,direction,terms,operator="all"):
    return {"market":market,"direction":direction,"terms":sorted([list(t) for t in terms]),"operator":operator}

ASOF_ONLY=set(MACRO)|v18_flow_synthesis.KEYS|v18_publisher_agreement.KEYS|{"oi_rise","funding_positive","basis_positive","tight_spread"}

def rows_for_rule(rows,r):
    keys={k for k,_ in r["terms"]}
    asof_only=bool(keys.intersection(ASOF_ONLY)) or any(k.startswith("crypto_supply_") for k in keys)
    return [x for x in rows if (not asof_only or x.get("kind")=="FIRST_SEEN")
            and all(k in x.get("feature_catalog_keys",x["features"]) for k in keys if k.startswith(("e_", "n_"))) ]

def descriptive_event_uncertainty(tp, fn, fp, tn):
    """Eaverse statistical-audit Wilson method, separate from discovery gates.

    Cross-asset and overlapping events are dependent; these intervals are
    descriptive only, not selection-adjusted significance or forward proof.
    """
    def interval(hits, n):
        if not n:
            return None
        z = 1.95996398454
        p = hits / n
        denom = 1 + z*z/n
        center = (p + z*z/(2*n))/denom
        radius = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))/denom
        return [round(max(0., center-radius), 5), round(min(1., center+radius), 5)]
    return {"method":"WILSON95_DESCRIPTIVE_ONLY", "selection_adjusted":False,
            "dependence_adjusted":False, "precision_n":tp+fp, "recall_n":tp+fn,
            "fpr_n":fp+tn, "precision":interval(tp,tp+fp),
            "recall":interval(tp,tp+fn), "fpr":interval(fp,fp+tn)}

def event_timing(items, market, direction):
    """Time from entry to first threshold, retaining unknown legacy receipts."""
    leads=[];unknown=0;terminal_only=0
    for row,case,flag,*_ in items:
        if not (case and flag):continue
        out=row["outcome"];bars=out.get("bars") or []
        if len(bars)!=HORIZON[market] or not valid_path(bars,market):
            unknown+=1;continue
        if market!="CRYPTO":
            # Daily equity label uses terminal close, never infer an intraday hit.
            terminal_only+=1;continue
        entry=out.get("entry_open")
        if not entry or entry<=0:unknown+=1;continue
        threshold=THRESHOLD[market]
        hit=next((i+1 for i,bar in enumerate(bars) if
                  (100*(bar["high"]/entry-1)>=threshold if direction=="UP" else
                   100*(bar["low"]/entry-1)<=-threshold)),None)
        if hit is None:unknown+=1
        else:leads.append(hit)
    return {"exact_hits":len(leads),"unavailable_hits":unknown,"terminal_label_hits":terminal_only,
            "first_quarter_hits":sum(i<=HORIZON[market]/4 for i in leads),
            "first_half_hits":sum(i<=HORIZON[market]/2 for i in leads),
            "mean_bars_to_threshold":sum(leads)/len(leads) if leads else None,
            "bar_high_low_not_intrabar_order_or_fill":True}


def evaluate(rows,r):
    rows=rows_for_rule(rows,r)
    # Complete population denominator, including opposite-side moves.
    p=[]; missing=0
    groups=defaultdict(list)
    for x in rows:
        y=predicate(x["features"],r)
        if y is None:missing+=1;continue
        o=x["outcome"]
        case=o["label"]==r["direction"]
        gross=o["gross_pct"]*(1 if r["direction"]=="UP" else -1)
        trip=COST[r["market"]]
        item=(x,case,y,gross-trip,gross-2*trip)
        p.append(item)
        # Match exact period and liquidity rather than selected past winners.
        period=x["anchor"]//(4*3600000 if r["market"]=="CRYPTO" else DAY)
        groups[(period,x["liquidity"])].append(item)
    a=sum(case and y for _,case,y,_,_ in p);b=sum(case and not y for _,case,y,_,_ in p)
    c=sum(not case and y for _,case,y,_,_ in p);d=sum(not case and not y for _,case,y,_,_ in p)
    precision=a/(a+c) if a+c else None
    base=(a+b)/len(p) if p else None
    recall=a/(a+b) if a+b else None
    fpr=c/(c+d) if c+d else None
    trades=[u[3] for u in p if u[2]]
    stressed=[u[4] for u in p if u[2]]
    paired=[]
    for items in groups.values():
        yes=[u[4] for u in items if u[2]]
        no=[u[4] for u in items if not u[2]]
        if yes and no:paired.append(sum(yes)/len(yes)-sum(no)/len(no))
    s={"rows":len(rows),"valid":len(p),"missing":missing,"tp":a,"fn":b,"fp":c,"tn":d,
       "base_rate":base,"precision":precision,"recall":recall,"fpr":fpr,
       "lift":precision/base if precision is not None and base else None,
       "net_mean":sum(trades)/len(trades) if trades else None,
       "stress_mean":sum(stressed)/len(stressed) if stressed else None,
       "matched_blocks":len(paired),"matched_stress_excess":sum(paired)/len(paired) if paired else None,
       "case_symbols":len({x["symbol"] for x,case,*_ in p if case}),
       "case_days":len({x["anchor"]//DAY for x,case,*_ in p if case})}
    if a+b<MIN_CASES or c+d<MIN_CONTROLS or s["case_symbols"]<5 or s["case_days"]<5:
        reason="INSUFFICIENT_EVIDENCE"
    elif a<5 or recall<.10:
        reason="MISSED_EVENTS"
    elif fpr>.15 or precision is None or s["lift"]<1.5:
        reason="FALSE_ALARMS"
    elif s["stress_mean"] is None or s["stress_mean"]<=0 or s["matched_blocks"]<5 or (s["matched_stress_excess"] or 0)<=0:
        reason="COST_OR_CONTROL_FAILURE"
    else:reason="DISCOVERY_PROMISING"
    s["reason"]=reason
    s["event_timing_v1"]=event_timing(p,r["market"],r["direction"])
    s["descriptive_uncertainty"]=descriptive_event_uncertainty(a,b,c,d)
    s["transfer"]=strategy_forward.transfer(rows,r,predicate,COST[r["market"]])
    return s

def proposals(market,specs,attempts,rows,seed,budget=MAX_EXPERIMENTS,extra_features=(),lineage=None):
    """Bounded exploitation, singles, direct synthesis, misses and inversion.
    No duplicate dataset replay or change to the immutable rule identity.
    Negative results choose a different hypothesis, not a lower success gate.
    """
    features=sorted(set(NATIVE+MACRO+tuple(extra_features))|set(specs))
    active_features={k for x in rows for k in x["features"]}
    features=[k for k in features if k in active_features]
    prior=[v for v in attempts.values() if v["rule"]["market"]==market]
    rng=random.Random(seed)
    candidates={"exploit":[],"explore":[],"synthesis":[],"missed":[],"reverse":[]}
    for k in features:
        for direction in DIRECTIONS:
            candidates["explore"].append(rule(market,direction,[(k,True)]))
    rng.shuffle(candidates["explore"])
    # Direct pair testing is independent of earlier single-rule success. Include
    # same/cross-family and same/cross-frame rules, signed terms, AND and OR.
    # The seed includes the durable attempt count; a new run explores new pairs
    # without storing or materializing a quadratic universe.
    if len(features)>=2:
        def group(k):
            spec=specs.get(k,{})
            native=spec.get("rule")
            family=spec.get("family") or ((native.get("family") or native.get("name")) if isinstance(native,dict) else
                   native[0] if isinstance(native,(tuple,list)) and native else None)
            return family or k
        grouped=defaultdict(list)
        for k in features:
            grouped[group(k)].append(k)
        same=[items for items in grouped.values() if len(items)>=2]
        narrow=set();broad=set()
        for _ in range(PAIR_PROPOSAL_LIMIT*4):
            if same and len(narrow)<PAIR_PROPOSAL_LIMIT//3:
                narrow.add(tuple(sorted(rng.sample(rng.choice(same),2))))
            if len(broad)<PAIR_PROPOSAL_LIMIT-len(narrow):
                k,j=rng.sample(features,2)
                pair=tuple(sorted((k,j)))
                if group(k)!=group(j):broad.add(pair)
            if len(broad)+len(narrow)>=PAIR_PROPOSAL_LIMIT:break
        broad,narrow=sorted(broad),sorted(narrow)
        rng.shuffle(broad);rng.shuffle(narrow)
        # Interleave within- and cross-family designs so neither is a fallback.
        pairs=[]
        for i in range(max(len(broad),len(narrow))):
            if i<len(broad):pairs.append(broad[i])
            if i<len(narrow):pairs.append(narrow[i])
        variants=[(a,b,op,d) for a in (True,False) for b in (True,False)
                  for op in ("all","any") for d in DIRECTIONS]
        orders=[]
        for k,j in pairs:
            order=variants[:]
            rng.shuffle(order)
            orders.append((k,j,order))
        for i in range(len(variants)):
            for k,j,order in orders:
                a,b,op,direction=order[i]
                candidates["synthesis"].append(rule(market,direction,[(k,a),(j,b)],op))
    positives=sorted([a for a in prior if a["stats"]["reason"]=="DISCOVERY_PROMISING" and not a.get("forward_failed")],
                     key=lambda a:-(a["stats"]["matched_stress_excess"] or 0))
    failing=[a for a in prior if a.get("forward_failed") or a["stats"]["reason"] in ("MISSED_EVENTS","FALSE_ALARMS","COST_OR_CONTROL_FAILURE")]
    # Reserve exploitation for promising development parents. Interleave
    # local edits across parents so one elite does not monopolize the budget.
    # No forward result is used as a positive optimization score.
    elite=positives[:20];later=positives[20:]
    rng.shuffle(later);parents=elite+later[:60];rng.shuffle(parents)
    groups=[];ancestry={}
    for a in parents:
        r=a["rule"];terms=r["terms"];used={k for k,_ in terms};variants=[]
        if not used.issubset(features):continue
        if len(terms)>1:
            variants.append(("operator",rule(market,r["direction"],terms,"any" if r["operator"]=="all" else "all")))
            for i in range(len(terms)):
                variants.append(("drop",rule(market,r["direction"],terms[:i]+terms[i+1:],r["operator"])))
        for i,(k,v) in enumerate(terms):
            variants.append(("invert_term",rule(market,r["direction"],terms[:i]+[[k,not v]]+terms[i+1:],r["operator"])))
        for k in rng.sample(features,min(6,len(features))):
            if k not in used and len(terms)<MAX_TERMS:
                for v in (True,False):
                    variants.append(("add_term",rule(market,r["direction"],terms+[[k,v]],r["operator"])))
        rng.shuffle(variants);groups.append((rule_id(r),variants))
    for i in range(max((len(v) for _,v in groups),default=0)):
        for parent,variants in groups:
            if i>=len(variants):continue
            kind,r=variants[i];rid=rule_id(r)
            if rid==parent:continue
            candidates["exploit"].append(r)
            ancestry.setdefault(rid,{"parent_id":parent,"mutation":kind,"selection":"discovery_promising"})
    rng.shuffle(failing)
    for a in failing[:80]:
        r=a["rule"]
        for k in rng.sample(features,min(5,len(features))):
            if k not in {x[0] for x in r["terms"]} and len(r["terms"])<MAX_TERMS:
                # Misses: broaden with OR; false alarms: tighten with AND.
                candidates["missed"].append(rule(market,r["direction"],r["terms"]+[[k,True]],
                                      "any" if a["stats"]["reason"]=="MISSED_EVENTS" else "all"))
        candidates["reverse"].append(rule(market,"DOWN" if r["direction"]=="UP" else "UP",r["terms"],r["operator"]))
        if len(r["terms"])==1:
            k,v=r["terms"][0]
            candidates["reverse"].append(rule(market,r["direction"],[(k,not v)]))
    # Initial inverse / interaction controls even before first results.
    for k in features:
        for direction in DIRECTIONS:
            candidates["reverse"].append(rule(market,direction,[(k,False)]))
    allocated=[];selected=set();datasets={}
    def pick(lane,count):
        for r in candidates[lane]:
            if count<=0:return
            rid=rule_id(r);old=attempts.get(rid)
            if rid in selected or negative_memory.retired(old):continue
            scope=tuple(sorted(k for k,_ in r["terms"] if k in ASOF_ONLY or k.startswith(("e_","n_","crypto_supply_"))))
            if scope not in datasets:
                scoped=rows_for_rule(rows,r)
                datasets[scope]=(digest(sorted(x["id"]+":"+x["outcome"]["bars_sha"] for x in scoped)),
                                 len(scoped),max((x.get("anchor",0) for x in scoped),default=0))
            dataset,count_rows,last_anchor=datasets[scope]
            if not count_rows:continue
            if old and (old["dataset"]==dataset or (count_rows-old["stats"]["rows"]<max(30,math.ceil(.15*old["stats"]["rows"])) and last_anchor-old.get("latest_anchor",0)<30*DAY)):
                continue
            selected.add(rid);allocated.append((lane,rid,r,dataset));count-=1
            if lineage is not None and lane=="exploit" and rid in ancestry:lineage[rid]=ancestry[rid]
    for lane,weight in (("exploit",.30),("explore",.20),("synthesis",.25),("missed",.15),("reverse",.10)):
        pick(lane,int(budget*weight))
    for lane in ("synthesis","explore","missed","exploit","reverse"):
        pick(lane,budget-len(allocated))
    return allocated

def fresh_forward_rows(observations,settlements,lock):
    return [{**r,"outcome":settlements[i]} for i,r in observations.items()
            if r["kind"]=="FIRST_SEEN" and r["market"]==lock["rule"]["market"]
            and lock["start"]<=r["seen"]<lock["end"] and i in settlements
            and settlements[i]["status"]=="COMPLETE_MARK_ONLY"]

def qualified(row):
    market=row.get("market",row.get("rule",{}).get("market"))
    return market!="CRYPTO" or row.get("cohort")==source.COHORT

def run(state,panels,settle,asof,metadata,macro,specs_by_market,cursor=None,allow_forward=True,legacy=None,*,verified_prior=None,_restored_prior=None,crypto_supply_state=None):
    path=Path(state)
    if verified_prior is None:
        if _restored_prior is not None:raise ValueError('V18_RESTORED_PRIOR_MISMATCH')
        with verified_prior_history(path) as history:
            return run(state,panels,settle,asof,metadata,macro,specs_by_market,cursor,allow_forward,legacy,verified_prior=history,crypto_supply_state=crypto_supply_state)
    old=verified_prior
    restored,summary=(_restored_prior.take(old) if _restored_prior is not None else materialize_research(old))
    raw_obs,raw_outcomes,raw_attempts,raw_locks,raw_decisions,raw_shadows,prior_cursor=restored
    del restored
    # Old mixed-underlying evidence is immutable, but not eligible for crypto training.
    obs={i:r for i,r in raw_obs.items() if qualified(r)}
    outcomes={i:r for i,r in raw_outcomes.items() if i in obs}
    attempts={i:r for i,r in raw_attempts.items() if qualified(r)}
    locks={i:r for i,r in raw_locks.items() if qualified(r)}
    decisions={i:r for i,r in raw_decisions.items() if i in locks}
    shadows={i:r for i,r in raw_shadows.items() if i in locks}
    quarantined={"observations":len(raw_obs)-len(obs),"rules":len(raw_attempts)-len(attempts),"locks":len(raw_locks)-len(locks)}
    del raw_obs,raw_outcomes,raw_attempts,raw_locks,raw_decisions,raw_shadows
    if old and asof<=old[-1]["observed_ms"]:raise ValueError("V18_CLOCK_REWIND")
    new=[];new_out=[];errors={}
    supply_context,supply_coverage=v18_crypto_supply_synthesis.contexts(crypto_supply_state or {},asof)
    historical_intervals=defaultdict(list)
    for r in obs.values():
        if r["kind"]=="HISTORICAL_DISCOVERY":historical_intervals[(r["market"],r["symbol"])].append((r["outcome"]["entry"],r["outcome"]["end"]))
    occupied={(r["market"],r["symbol"]):r["seen"] for r in sorted(obs.values(),key=lambda v:v["seen"]) if r["kind"]=="FIRST_SEEN"}
    prior_micro={}
    for r in sorted(obs.values(),key=lambda x:x["seen"]):
        if r["kind"]=="FIRST_SEEN" and r.get("micro",{}).get("oi_contracts"):
            prior_micro[(r["symbol"],r["venue"])]=r
    for key,panel in sorted(panels.items()):
        market,symbol,venue=key
        cooldown=5*3600000 if market=="CRYPTO" else 8*DAY
        new_ok=allow_forward and asof-occupied.get((market,symbol),0)>=cooldown
        rows,err=records_from_panel(key,panel,asof,specs_by_market[market],obs,new_ok,macro)
        errors.update({market+":"+symbol+":"+k:v for k,v in err.items()})
        if market=="CRYPTO":
            ticker=v18_crypto_supply_synthesis.base_ticker(symbol)
            context=supply_context.get(ticker,{}) if ticker else {}
            for r in rows:
                if r["kind"]!="FIRST_SEEN":continue
                for feature,value in context.get("features",{}).items():
                    seen_at=context.get("times",{}).get(feature)
                    if type(seen_at) is int and 0<=r["seen"]-seen_at<=v18_crypto_supply_synthesis.MAX_AGE_MS:
                        r["features"][feature]=value
        for r in rows:
            if r["kind"]=="HISTORICAL_DISCOVERY":
                interval=(r["outcome"]["entry"],r["outcome"]["end"])
                previous=historical_intervals[(market,symbol)]
                if any(interval[0]<b and a<interval[1] for a,b in previous):continue
                previous.append(interval)
            if r["kind"]=="FIRST_SEEN" and market=="CRYPTO":
                micro=r.get("micro",{})
                prev=prior_micro.get((symbol,venue))
                if prev and 0<r["seen"]-prev["seen"]<=48*3600000 and micro.get("oi_contracts") and abs(micro.get("ts",0)-r["seen"])<=15*60_000:
                    r["features"]["oi_rise"]=micro["oi_contracts"]/prev["micro"]["oi_contracts"]>=1.1
            obs[r["id"]]=r;new.append(r)
            if r["kind"]=="FIRST_SEEN":occupied[(market,symbol)]=r["seen"]
    for i,r in obs.items():
        if r["kind"]!="FIRST_SEEN" or i in outcomes:continue
        if r["seen"]>=asof:continue
        bars=settle.get((r["market"],r["symbol"],r["venue"]),[])
        # Do not censor a retryable transport gap as an economic outcome.
        # Wait for the exact native window; an expired missing window is explicit.
        o=(outcome(bars,r["market"],r["seen"],now=asof)
           if r["market"]!="CRYPTO" or source.exact_outcome_window(bars,r["seen"]) else None)
        expiry=7*DAY if r["market"]=="CRYPTO" else 30*DAY
        if o is None and asof-r["seen"]>expiry:o={"status":"CENSORED_NO_SOURCE_OUTCOME"}
        if o:
            outcomes[i]=o;new_out.append({"id":i,"outcome":o})
    new_attempts=[];new_locks=[];new_decisions=[];new_shadows=[];event_audits=[]
    strategy_states=summary.coverage;strategy_scans=[];strategy_forward_plans=[]
    thin_active_ids=strategy_forward.active_rule_ids((),restored=summary.forward)
    from research_v4.v18_validation import validate
    total_attempts=summary.attempts
    flow_plans={plan["rule_id"]:plan for market in MARKETS
                for plan in v18_flow_synthesis.plans(market,specs_by_market[market],source.COHORT if market=="CRYPTO" else None,
                                                      make_rule=rule,rule_id=rule_id)}
    active_supply_features={k for r in new if r["market"]=="CRYPTO" for k in r["features"]
                            if k.startswith("crypto_supply_")}
    supply_plans={plan["rule_id"]:plan for plan in v18_crypto_supply_synthesis.plans(
        specs_by_market["CRYPTO"],active_supply_features,source.COHORT,
        make_rule=rule,rule_id=rule_id,cycle=asof//v18_crypto_supply_synthesis.MAX_AGE_MS,
        selected=supply_coverage["selected_conditions"])}
    flow_plans.update(supply_plans)
    peer_catalog={p["rule_id"]:p for p in v18_publisher_agreement.plans(source.COHORT,make_rule=rule,rule_id=rule_id)}
    # Actual new first-seen observations must contain the paired-source feature.
    # A missing input cannot start a phantom research registration.
    peer_features={k for row in new if row["market"]=="CRYPTO" and row["kind"]=="FIRST_SEEN"
                   for k in row["features"] if k in v18_publisher_agreement.KEYS}
    peer_plans={rid:p for rid,p in peer_catalog.items()
                if any(k in peer_features for k,_ in p["rule"]["terms"])}
    for plan in [*flow_plans.values(),*peer_plans.values()]:
        plan["additional_trials"]=len(flow_plans)+len(peer_plans)
    for market in MARKETS:
        market_locks=[x for x in locks.values() if x["rule"]["market"]==market]
        def holdout_overlap(r):
            return any(r["outcome"]["entry"]<x["end"]+GRACE_DAYS*DAY and
                       x["start"]<r["outcome"]["end"] for x in market_locks)
        historical=sorted((r for r in obs.values() if r["kind"]=="HISTORICAL_DISCOVERY" and r["market"]==market
                           and not holdout_overlap(r)),key=lambda x:(x["anchor"],x["id"]))[-MAX_HISTORY_ROWS:]
        # Use actual first-seen evidence preferentially, excluding overlapping
        # retrospective marks and never recycling a locked holdout into discovery.
        forward=[{**r,"outcome":outcomes[i]} for i,r in obs.items()
                 if r["kind"]=="FIRST_SEEN" and r["market"]==market and i in outcomes
                 and outcomes[i]["status"]=="COMPLETE_MARK_ONLY"]
        forward=[r for r in forward if not holdout_overlap(r)]
        intervals=defaultdict(list)
        for r in forward:intervals[r["symbol"]].append((r["outcome"]["entry"],r["outcome"]["end"]))
        rows=[r for r in historical if not any(a<r["outcome"]["end"] and r["outcome"]["entry"]<b
                                             for a,b in intervals[r["symbol"]])]+forward
        def record_attempt(lane,r,scoped,dataset):
            rid=rule_id(r)
            stats=evaluate(scoped,r)
            a={"rule_id":rid,"rule":r,"lane":lane,"dataset":dataset,"stats":stats,
               "cohort":source.COHORT if market=="CRYPTO" else None,"tested_at":asof,
               "latest_anchor":max(x["anchor"] for x in scoped)}
            if attempts.get(rid,{}).get("forward_failed"):
                a["forward_failed"]=True;a["forward_checks"]=attempts[rid].get("forward_checks",{})
            return a
        ranked,fresh=strategy_coverage.scan(market,rows,strategy_states,asof,specs_by_market[market],attempts,
            rows_for_rule=rows_for_rule,rule_id=rule_id,record_attempt=record_attempt)
        if ranked is not None:
            strategy_scans.append(ranked)
            keys=strategy_states.get(market,strategy_coverage.empty())["features"]+ranked["new_features"]
            for rec in ranked["receipts"]:
                planned_rule=strategy_coverage.plan(market,keys,rec["size"],rec["rank"])
                strategy_forward_plans.append({"rule_id":rec["id"],"rule":planned_rule,"dataset":rec["dataset"],
                    "stats":attempts.get(rec["id"],{}).get("stats",{}),"cohort":source.COHORT if market=="CRYPTO" else None})
        new_attempts.extend(fresh)
        if not rows:continue
        lineage={}
        batches=proposals(market,specs_by_market[market],attempts,rows,digest([market,len(rows),len(attempts)]),extra_features=tuple(k for x in rows for k in x["features"] if k.startswith("crypto_supply_")),lineage=lineage)
        for lane,rid,r,data in batches:
            a=record_attempt(lane,r,rows_for_rule(rows,r),data)
            if rid in lineage:a["research_lineage"]=lineage[rid]
            attempts[rid]=a;new_attempts.append(a)
        # Report actual missed, false-positive and late cases with identifiers;
        # they remain research labels, never Telegram advice.
        bests=[a for a in attempts.values() if a["rule"]["market"]==market and a["stats"]["valid"]>0]
        for direction in DIRECTIONS:
            best=max((a for a in bests if a["rule"]["direction"]==direction),
                     key=lambda a:(a["stats"]["reason"]=="DISCOVERY_PROMISING",a["stats"]["lift"] or 0),default=None)
            if not best:continue
            cats=defaultdict(list)
            for r in rows:
                hit=predicate(r["features"],best["rule"])
                case=r["outcome"]["label"]==direction
                label=("UNKNOWN" if hit is None else "MISSED" if case and not hit else
                       "FALSE_ALARM" if hit and not case else "LATE" if hit and case and abs(r["prior_move_pct"])>3
                       else "CORRECT" if hit and case else "CONTROL")
                if label!="CONTROL":
                    cats[label].append({"symbol":r["symbol"],"anchor":utc(r["anchor"]),"id":r["id"]})
            event_audits.append({"market":market,"direction":direction,"rule_id":best["rule_id"],
                                "counts":{k:len(v) for k,v in cats.items()},"examples":{k:v[-10:] for k,v in cats.items()}})
        active=[x for x in locks.values() if x["rule"]["market"]==market and x["id"] not in decisions]
        # Freeze at most one per market per 30-day cycle; don't relock a failed rule.
        if not active and not any(asof-x["created"]<TRIAL_DAYS*DAY for x in locks.values() if x["rule"]["market"]==market):
            prior={x["rule_id"] for x in locks.values()}
            possible=[a for a in new_attempts if a["rule"]["market"]==market and a["stats"]["reason"]=="DISCOVERY_PROMISING" and a["rule_id"] not in prior
                      and a["rule_id"] not in thin_active_ids and not a.get("forward_failed")
                      and strategy_forward.qualifies(a["stats"])
                      and (market!="CRYPTO" or strategy_forward.breadth_passes(a["stats"]))]
            for a in sorted(possible,key=lambda x:-(x["stats"]["matched_stress_excess"] or 0))[:3]:
                receipt=validate(a["rule"],rows_for_rule(rows,a["rule"]),stage="DISCOVERY",n_trials=max(1,total_attempts+len(new_attempts)))
                if receipt["verdict"]!="SCREEN_PASSED":continue
                lock={"id":digest([a["rule_id"],asof]),"rule":a["rule"],"rule_id":a["rule_id"],
                      "cohort":source.COHORT if market=="CRYPTO" else None,"created":asof,"start":((asof//DAY)+1)*DAY,"end":((asof//DAY)+1+TRIAL_DAYS)*DAY,
                      "discovery_receipt":receipt,"n_trials":max(1,total_attempts+len(new_attempts)),
                      "strategy_scope":strategy_forward.VERSION,"transfer":a["stats"]["transfer"]}
                if market=="CRYPTO":
                    lock["market_breadth_policy"]=strategy_forward.MARKET_BREADTH_POLICY
                locks[lock["id"]]=lock;new_locks.append(lock);break
    for lock in list(locks.values()):
        if lock["id"] in decisions or asof<lock["end"]+GRACE_DAYS*DAY:continue
        rows=fresh_forward_rows(obs,outcomes,lock)
        population=[r for r in obs.values() if r["kind"]=="FIRST_SEEN" and r["market"]==lock["rule"]["market"] and lock["start"]<=r["seen"]<lock["end"]]
        receipt=validate(lock["rule"],rows,stage="FORWARD",n_trials=lock["n_trials"],lock=lock)
        coverage=len(rows)/len(population) if population else 0
        transfer_stats=evaluate(rows,lock["rule"]) if lock.get("strategy_scope")==strategy_forward.VERSION else None
        transfer_ok=transfer_stats is None or strategy_forward.qualifies(transfer_stats)
        if lock.get("market_breadth_policy")==strategy_forward.MARKET_BREADTH_POLICY:
            transfer_ok=transfer_ok and strategy_forward.breadth_passes(transfer_stats or {})
        status="FORWARD_REPLICATED_RESEARCH_ONLY" if receipt["verdict"]=="SCREEN_PASSED" and coverage>=.8 and transfer_ok else "FORWARD_FAILED_OR_INSUFFICIENT"
        record={"lock_id":lock["id"],"rule":lock["rule"],"evaluated_at":asof,"status":status,"coverage":coverage,"receipt":receipt,
                "strategy_transfer":None if transfer_stats is None else transfer_stats["transfer"],
                "market_breadth_policy":lock.get("market_breadth_policy")}
        decisions[lock["id"]]=record;new_decisions.append(record)
        # A research-only shadow candidate, NOT official Quant Superlab ACCEPT.
        # Long-only mark paper excludes unknown short borrow/liquidation and
        # begins after validation. Other directions stay detection studies.
        if status=="FORWARD_REPLICATED_RESEARCH_ONLY" and lock["rule"]["direction"]=="UP":
            shadow={"lock_id":lock["id"],"start":((asof//DAY)+1)*DAY,"initial_nav":10000,
                    "mode":"CONDITIONAL_MARK_PAPER_NOT_EXECUTABLE","duration_days":90,"rule":lock["rule"]}
            shadows[lock["id"]]=shadow;new_shadows.append(shadow)
    shadow_reports=[]
    for x in shadows.values():
        rows=[{**r,"outcome":outcomes[i]} for i,r in obs.items()
              if r["kind"]=="FIRST_SEEN" and r["market"]==x["rule"]["market"]
              and x["start"]<=r["seen"]<x["start"]+90*DAY and i in outcomes
              and outcomes[i]["status"]=="COMPLETE_MARK_ONLY" and predicate(r["features"],x["rule"]) is True]
        # Non-overlapping equal-weight groups; no leverage. Mark research, not fills.
        nav=x["initial_nav"];stress_nav=nav;peak=nav;dd=0.;last_end=0;trades=0;peak_time=x["start"];recovery_days=0
        by=defaultdict(list)
        for r in rows:by[r["outcome"]["entry"]].append(r)
        for entry,rs in sorted(by.items()):
            if entry<last_end:continue
            last_end=max(r["outcome"]["end"] for r in rs)
            net=sum((r["outcome"]["gross_pct"]-COST[r["market"]])/100 for r in rs)/len(rs)
            nav*=max(0,1+net)
            stress_nav*=max(0,1+net-COST[rs[0]["market"]]/100)
            if nav>=peak:
                peak=nav;peak_time=last_end
            else:recovery_days=max(recovery_days,(last_end-peak_time)/DAY)
            dd=max(dd,1-nav/peak);trades+=len(rs)
        shadow_reports.append({"lock_id":x["lock_id"],"nav":nav,"trades":trades,"max_drawdown":dd,
                               "stress_nav":stress_nav,"capital_survives":nav>0 and stress_nav>0,"max_underwater_days":recovery_days,
                               "paper_mode":x["mode"],"complete":asof>=x["start"]+(90+GRACE_DAYS)*DAY,
                               "trade_authorized":False})
    alerts=[]
    for x in decisions.values():
        if x["status"]!="FORWARD_REPLICATED_RESEARCH_ONLY":continue
        l=locks.get(x["lock_id"])
        if l is None or asof-x["evaluated_at"]>90*DAY:continue
        for r in new:
            if r["kind"]!="FIRST_SEEN" or r["market"]!=l["rule"]["market"] or r["seen"]<=x["evaluated_at"]:continue
            # A validated research rule must still trigger before a large move;
            # no signal if independent venue quotes diverge/are unavailable.
            if abs(r["prior_move_pct"])>3 or predicate(r["features"],l["rule"]) is not True:continue
            if r["market"]=="CRYPTO" and r["corroboration"]!="AGREEMENT":continue
            alert={"id":digest([l["id"],r["id"]]),"symbol":r["symbol"],"market":r["market"],
                   "direction":l["rule"]["direction"],"seen":r["seen"],"lock_id":l["id"],
                   "scope":"VALIDATED_ASSOCIATION_RESEARCH_ALERT_NOT_ORDER"}
            alerts.append(alert)
    alerts=alerts[:5]
    strategy_new,strategy_decisions,strategy_active=strategy_forward.run(old,[*strategy_forward_plans,*attempts.values(),*flow_plans.values(),*peer_plans.values()],locks,obs,outcomes,asof,
        evaluate=evaluate,rows_for_rule=rows_for_rule,validate=validate,n_trials=total_attempts+len(new_attempts),_restored=summary.forward)
    batch={"schema":VERSION,"observed_ms":asof,"cursor":prior_cursor if cursor is None else cursor,
           "observations":new,"settlements":new_out,"attempts":new_attempts,"locks":new_locks,
           "decisions":new_decisions,"shadows":new_shadows,"source":metadata,"macro":macro,"v8_recovery":legacy or [],"catalog":specs_by_market,"alerts":alerts,"strategy_scan":strategy_scans,
           "strategy_forward_new":strategy_new,"strategy_forward_decisions":strategy_decisions}
    append_batch(path,old,batch)
    counts=Counter(r["outcome"]["label"] for r in obs.values() if r["kind"]=="HISTORICAL_DISCOVERY")
    counts.update(o["label"] for o in outcomes.values() if o["status"]=="COMPLETE_MARK_ONLY")
    coverage={}
    for market in MARKETS:
        frame_counts=Counter(x["frame"] for x in specs_by_market[market].values())
        kind_counts=Counter("numeric_transform" if x.get("kind")=="numeric" else "technical_indicator"
                            for x in specs_by_market[market].values())
        observed=set().union(*(set(r.get("features",{})) for r in obs.values() if r["market"]==market)) if any(r["market"]==market for r in obs.values()) else set()
        coverage[market]={"requested_frames":list(FRAMES[market]),"catalog_by_frame":dict(frame_counts),
                          "catalog_by_kind":dict(kind_counts),
                          "observed_feature_keys":len(observed),
                          "status":"ACTIVE" if observed else "NO_USABLE_OBSERVATION"}
    coverage["not_imputed"]={
        "status":"UNAVAILABLE_UNTIL_TIMESTAMPED_SOURCE_EXISTS",
        "families":["full_depth_l2","native_cvd_all_venues","liquidation_tape","options_surface",
                    "point_in_time_float_ownership","kap_sec_event_clock","broad_onchain_history"]}
    report={"schema":VERSION,"asof":utc(asof),"source":metadata,"macro":macro,"indicator_errors":errors,
            "historical_observations":sum(r["kind"]=="HISTORICAL_DISCOVERY" for r in obs.values()),
            "first_seen_observations":sum(r["kind"]=="FIRST_SEEN" for r in obs.values()),
            "settlement_statuses":dict(Counter(o["status"] for o in outcomes.values())),
            "event_labels":dict(counts),"new_observations":len(new),"new_settlements":len(new_out),"quarantined_legacy_mixed_underlying":quarantined,
            "unique_rules":len(attempts),"total_actual_tests":total_attempts+len(new_attempts),
            "new_tests":len(new_attempts),"test_lanes":dict(Counter(a["lane"] for a in new_attempts)),
            "new_test_summary":[{"rule_id":a["rule_id"],"lane":a["lane"],"rule":a["rule"],
                                 "reason":a["stats"]["reason"],"rows":a["stats"]["rows"],
                                 "lift":a["stats"]["lift"],"recall":a["stats"]["recall"],
                                 "fpr":a["stats"]["fpr"],
                                 "stress_excess":a["stats"]["matched_stress_excess"],
                                 "descriptive_uncertainty":a["stats"].get("descriptive_uncertainty")}
                                for a in new_attempts],
            "rule_statuses":dict(Counter(a["stats"]["reason"] for a in attempts.values())),
            "negative_memory":{"policy":negative_memory.POLICY,"retired_exact_rules":sum(negative_memory.retired(a) for a in attempts.values()),
                "historical_evidence_preserved":True,"existing_forward_trials_preserved":True,
                "forward_policy":"UNTOUCHED_PROSPECTIVE_ALLOWED_REGARDLESS_OF_DISCOVERY_RESULT"},
            "event_audits":event_audits,
            "strategy_exact_coverage":{"version":strategy_coverage.VERSION,"scope":"MARKET_WIDE_RULE_NOT_SYMBOL",
                "latest":[{k:v for k,v in x.items() if k not in ("new_features","receipts")} for x in strategy_scans],
                "actual_new_evaluations":sum(r["fresh_test"] for x in strategy_scans for r in x["receipts"])},
            "strategy_forward":{"new":strategy_new,"active":strategy_active[:250],"active_count":len(strategy_active),
                "active_report_truncated":len(strategy_active)>250,"decisions":strategy_decisions,"paper_approved":False},
            "flow_synthesis":{"version":v18_flow_synthesis.VERSION,"scope":"PROSPECTIVE_ONLY_NO_BACKFILL",
                "plan_count":len(flow_plans),
                "new_registration_count":sum(a["rule_id"] in flow_plans for a in strategy_new),
                "measurements":[{**a,**{k:flow_plans[a["rule_id"]][k] for k in ("setup","arm","proxy")}}
                                for a in [*strategy_active,*strategy_decisions] if a["rule_id"] in flow_plans]},
            "publisher_agreement_synthesis":{"version":v18_publisher_agreement.VERSION,
                "scope":"IBIT_ETHA_CONTEXT_ONLY_FIRST_SEEN_NO_UPSTREAM_OUTCOMES",
                "plan_count":len(peer_catalog),"eligible_new_templates":len(peer_plans),
                "new_registration_count":sum(a["rule_id"] in peer_catalog for a in strategy_new),
                "measurements":[{**a,**{k:peer_catalog[a["rule_id"]][k] for k in ("setup","arm","proxy")}}
                                for a in [*strategy_active,*strategy_decisions] if a["rule_id"] in peer_catalog],
                "trade_authorized":False},
            "crypto_motor_synthesis":{"version":v18_crypto_supply_synthesis.VERSION,
                "scope":"V18_CRYPTO_STRATEGY × CRYPTO_SUPPLY_SOURCE_CONDITION; FIRST_SEEN_ONLY",
                "supply_context":supply_coverage,"catalog_conditions":len(v18_crypto_supply_synthesis.all_conditions()),
                "source_lanes":list(v18_crypto_supply_synthesis.SOURCES),
                "conditions_per_source_cycle":v18_crypto_supply_synthesis.CONDITIONS_PER_SOURCE,
                "join_status":("PLANS_AVAILABLE" if supply_plans else
                    "NO_MATCHED_FIRST_SEEN_FEATURES" if not active_supply_features and supply_context else
                    "NO_ELIGIBLE_RULE_PAIRS" if active_supply_features else supply_coverage["status"]),
                "cross_rules_planned":len(supply_plans),
                "cross_rules_registered":sum(a["rule_id"] in supply_plans for a in strategy_new),
                "cross_rules_active":sum(a["rule_id"] in supply_plans for a in strategy_active),
                "ambiguous_tickers_excluded":supply_coverage["ambiguous_ticker_source_pairs"],
                "backfill":False,"trade_authorized":False,"causality_proven":False},
            "legacy_asset_research":{"status":"ARCHIVED_READ_ONLY_STRATEGY_SCOPE_CORRECTION",
                "scan_records":summary.asset_scans,
                "registrations":summary.asset_registrations,
                "new_asset_registrations":0},
            "coverage_audit":coverage,
            "v8_recovery_total":summary.v8_totals(batch.get("v8_recovery",[])),
            "new_locks":new_locks,"new_decisions":new_decisions,"new_shadows":new_shadows,"new_alerts":alerts,
            "active_locks":[x for x in locks.values() if x["id"] not in decisions],"mark_paper":shadow_reports,
            "paper_approved":False,"trade_authorized":False,"official_gate":"NOT_RUN"}
    return report

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--state",required=True);p.add_argument("--out",required=True)
    p.add_argument("--equity-csv");p.add_argument("--equity-quality");p.add_argument("--macro");p.add_argument("--v8-ledger");p.add_argument("--forward-priority");p.add_argument("--crypto-supply-state");p.add_argument("--crypto-supply-source-commit")
    p.add_argument("--symbols",type=int,default=source.MAX_SYMBOLS)
    p.add_argument("--skip-crypto",action="store_true");a=p.parse_args()
    if not 1<=a.symbols<=source.MAX_SYMBOLS:raise ValueError("SYMBOL_BUDGET")
    path=Path(a.state)
    with verified_projected_prior(path) as (prior,materialized):
        _run_main(a,path,prior,materialized)

def _run_main(a,path,prior,materialized):
    obs,settlements,_,locks,decisions,shadows,cursor=materialized.state[0]
    summary=materialized.state[1]
    t=source.now_ms()
    pending=[r for i,r in obs.items() if r["kind"]=="FIRST_SEEN" and i not in settlements and qualified(r)]
    if prior and not summary.cohort_seen:cursor=0
    panels={};settle={};meta={}
    if not a.skip_crypto:
        panels,settle,cursor,meta["CRYPTO"]=source.collect_crypto(obs,pending,asof=t,cursor=cursor,limit=a.symbols,priority=source.read_forward_priority(a.forward_priority,t))
    if a.equity_csv and a.equity_quality:
        ep=source.equity_panels(a.equity_csv,a.equity_quality,t)
        panels.update(ep);settle.update({k:v["bars"] for k,v in ep.items()})
        # Recover off-universe first-seen equity observations for settlement only.
        from research_v4.equity_followthrough import recover_settlement_universe
        from datetime import date
        for market in ("BIST","US"):
            selected={(m,s):[{"date":datetime.fromtimestamp(b["start"]/1000,timezone.utc).date(),
                               **{k:b[k] for k in ("open","high","low","close","volume")}} for b in v["bars"]]
                      for (m,s,_),v in ep.items() if m==market}
            prior_equity=[{**r,"observed_utc":utc(r["seen"])} for r in pending if r["market"]==market]
            rec,diagnostic=recover_settlement_universe(selected,market,prior_equity,datetime.fromtimestamp(t/1000,timezone.utc))
            for (m,s),bars in rec.items():
                if (m,s,"V5_YAHOO") in settle:continue
                settle[(m,s,"V5_YAHOO")]=[{**{k:b[k] for k in ("open","high","low","close","volume")},
                       "start":int(datetime.combine(b["date"],datetime.min.time(),tzinfo=timezone.utc).timestamp()*1000),
                       "end":int(datetime.combine(b["date"],datetime.min.time(),tzinfo=timezone.utc).timestamp()*1000)+DAY} for b in bars]
            meta[market]={"panels":len(selected),"settlement_recovery":diagnostic}
    else:
        meta["EQUITIES"]={"status":"VERIFIED_V5_ARTIFACT_UNAVAILABLE"}
    # Recover a bounded batch of archived V8 pre-event cases without changing
    # any historical V8/V11/V13 labels or claiming executable old fills.
    from research_v4.v18_v8_recovery import recover
    known=summary.known_v8(t,DAY)
    legacy,meta["V8_RECOVERY"]=recover(a.v8_ledger,known,t)
    if not panels and not settle and not legacy:
        out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
        (out/"source_failure.json").write_text(json.dumps(meta,indent=2)+"\n")
        raise RuntimeError("V18_NO_NATIVE_SOURCE_DATA")
    # Actual first observation time AFTER fetching, never the historical candle timestamp.
    seen=source.now_ms()
    macro=source.macro_context(a.macro,seen)
    if a.macro:
        commit_file=Path(a.macro).with_name("macro_commit.txt")
        if commit_file.is_file():macro["source_commit"]=commit_file.read_text().strip()
    meta["external_code"]={"eaverse":os.environ.get("V18_EAVERSE_PIN","LOCAL_TEST"),
                           "quant_superlab":os.environ.get("V18_SUPERLAB_PIN","LOCAL_TEST")}
    generation=seen//(7*DAY)
    keep={k for x in locks.values() if x["id"] not in decisions for k,_ in x["rule"]["terms"]}
    keep.update(k for x in shadows.values() if seen<x["start"]+(90+GRACE_DAYS)*DAY for k,_ in x["rule"]["terms"])
    keep.update(strategy_forward.active_keys((),restored=summary.forward))
    keep.update(strategy_coverage.planned_keys((),states=summary.coverage))
    # Restore the exact historical feature definition of an active rule, even
    # when a weekly proposal had previously left the rotating live catalogue.
    retained=retained_catalogues(prior,keep)
    specs={m:catalog(m,generation,retained[m],keep) for m in MARKETS}
    del obs,settlements,_,locks,decisions,shadows,pending
    crypto_supply_state={}
    if a.crypto_supply_state and Path(a.crypto_supply_state).is_file():
        candidate=json.loads(Path(a.crypto_supply_state).read_text())
        if candidate.get("schema")=="EAR_CRYPTO_SUPPLY_V1":
            candidate.pop("verified_source_commit",None)
            if a.crypto_supply_source_commit:
                commit=a.crypto_supply_source_commit
                if len(commit)!=40 or any(c not in "0123456789abcdef" for c in commit):
                    raise ValueError("INVALID_SUPPLY_SOURCE_COMMIT")
                candidate["verified_source_commit"]=commit
            crypto_supply_state=candidate
        else:meta["CRYPTO_SUPPLY_SYNTHESIS"]={"status":"INVALID_SUPPLY_STATE_SCHEMA"}
    report=run(path,panels,settle,seen,meta,macro,specs,cursor,legacy=legacy,verified_prior=prior,_restored_prior=materialized,crypto_supply_state=crypto_supply_state)
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    (out/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False)+"\n")
    (out/"catalog.json").write_text(json.dumps(specs,indent=2,sort_keys=True)+"\n")
    print("EAR_V18",report["event_labels"],"new tests",report["new_tests"],"settlements",report["new_settlements"])

if __name__=="__main__":main()
