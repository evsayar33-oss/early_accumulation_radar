"""V9: strictly pre-impulse feature cohorts versus non-movers in the SAME futures universe.

Uses only timestamped observations saved by V8. A case labelled after future
price changes is NOT evidence that its as-of features were predictive.
Each symbol's snapshots are spaced >=4h for non-overlapping outcome windows.
Feature calculations are exclusively t and earlier; eligibility is decided
before the forward 4h price outcome is inspected. Never uses screenshot high/low.
"""
from __future__ import annotations
import argparse,json,math
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
from statistics import median
from research_v4.perp_watch import read,unpack
from research_v4.perp_anomaly import analyze_one, METRICS, GROUPS

HORIZON_MS=4*3600000
EXTREME_MOVE_PCT=12.0
MAX_FUTURE_DELAY_MS=45*60000
MIN_FUTURE_SAMPLES=4
MIN_CASES_PER_DIRECTION=30
MIN_CONTROLS=200
HISTORY_SCANS=1450  # <= ~30 days at 30-minute cadence, no change to ledger
SOURCE_ORDER=("okx","bitget","binance")
MOTIFS=("activity_up_20pct","activity_up_flat_3pct","quiet_price_2pct",
        "oi_contracts_up_10pct","oi_contracts_up_flat_3pct",
        "relative_any_metric_outlier","relative_multiple_metrics_outlier",
        "relative_turnover_24h_outlier","relative_oi_contracts_outlier",
        "relative_spread_outlier","relative_funding_outlier",
        "relative_mark_basis_outlier")

def near(history,ts,minutes,tolerance):
    options=[x for x in history if abs((ts-x[0])/60000-minutes)<=tolerance]
    return min(options,key=lambda x:abs((ts-x[0])/60000-minutes)) if options else None

def zone(volume,ret_24):
    if volume<1000000:v="L"
    elif volume<10000000:v="M"
    else:v="H"
    r=abs(ret_24)
    return v+(":CALM" if r<5 else ":MOVING" if r<15 else ":VERY_ACTIVE")

def features(history,t,venue):
    past=[(ts,assets[venue]) for ts,assets in history
          if ts<=t and venue in assets]
    cur=next((p for ts,p in reversed(past) if ts==t),None)
    one=near(past,t,60,25)
    two=near(past,t,120,30)
    if cur is None or one is None or two is None:return None
    q=cur.get("q");p=cur.get("p")
    q1=one[1].get("q");p1=one[1].get("p");p2=two[1].get("p")
    if not all(isinstance(x,(int,float)) and math.isfinite(x) and x>0
               for x in (p,p1,p2,q,q1)):return None
    r2=100*(p/p2-1)
    r1=100*(p/p1-1)
    # Both trend and liquidity/turnover are knowable AS OF timestamp t.
    # Rolling 24h turnover change is NOT trades executed during the last 1h.
    d24=cur.get("d")
    if not isinstance(d24,(int,float)) or not math.isfinite(d24):return None
    # OI in raw contracts is less mechanically price-inflated than OI in
    # USD. Available only on contemporaneous OKX snapshots after V9 deploy.
    oi_now=cur.get("oi_contracts")
    oi_then=one[1].get("oi_contracts")
    oi_change=(oi_now/oi_then-1
        if isinstance(oi_now,(int,float)) and isinstance(oi_then,(int,float))
           and 0<oi_then and 0<=oi_now and math.isfinite(oi_now) and math.isfinite(oi_then)
        else None)
    acceleration=q/q1-1
    own_current=next((assets for ts,assets in reversed(history) if ts==t),None)
    if own_current is None:return None
    # V10 calculates each metric on its OWN historical venue, e.g. OKX OI
    # and Bitget funding; never merge raw samples from these two exchanges.
    anomaly_vector=analyze_one("SAME_SYMBOL",t,own_current,history)["metric_results"]
    def flag(name):
        x=anomaly_vector[name]["status"]
        if x=="OUTLIER_ABOVE_OWN_BASELINE":return True
        if x=="WITHIN_OWN_BASELINE":return False
        return None
    metric_flags={metric:flag(metric) for metric in METRICS}
    valid_flags=[v for v in metric_flags.values() if v is not None]
    anomaly_count=sum(x is True for x in valid_flags)
    any_outlier=(anomaly_count>0 if valid_flags else None)
    distinct_outlier_groups=len({GROUPS[name] for name,value in metric_flags.items()
                                 if value is True})
    multiple_outliers=(distinct_outlier_groups>=2 if len(valid_flags)>=2 else None)
    return {"price_return_2h_pct":round(r2,5),
        "price_return_1h_pct":round(r1,5),
        "turnover_24h_change_1h_pct":round(100*acceleration,5),
        "turnover_24h_usdt":q,
        "return_24h_pct":d24,
        "turnover_proxy":bool(cur.get("q_proxy",False)),
        "oi_contracts_change_1h_pct":round(100*oi_change,5) if oi_change is not None else None,
        "motifs":{
            "activity_up_20pct":acceleration>=.2,
            "activity_up_flat_3pct":acceleration>=.2 and abs(r2)<=3,
            "quiet_price_2pct":abs(r2)<=2,
            "oi_contracts_up_10pct":oi_change>=.10 if oi_change is not None else None,
            "oi_contracts_up_flat_3pct":(oi_change>=.10 and abs(r2)<=3)
                if oi_change is not None else None,
            "relative_any_metric_outlier":any_outlier,
            "relative_multiple_metrics_outlier":multiple_outliers,
            "relative_turnover_24h_outlier":flag("turnover_24h_level_usdt"),
            "relative_oi_contracts_outlier":flag("oi_contracts_level"),
            "relative_spread_outlier":flag("bid_ask_spread_bps"),
            "relative_funding_outlier":flag("funding_abs_pct"),
            "relative_mark_basis_outlier":flag("mark_basis_abs_bps")},
        "relative_outlier_metrics":[name for name,value in metric_flags.items() if value is True],
        "relative_baseline_available_count":len(valid_flags),
        "funding_observed":False,"open_interest_observed":oi_change is not None,
        "stratum":zone(q,d24)}

def shock_path(samples, start_price, direction):
    """First extreme and subsequent return to baseline, sampled not executable."""
    first = next((i for i,(_,p) in enumerate(samples)
                  if direction*100*(p/start_price-1)>=EXTREME_MOVE_PCT), None)
    if first is None:
        return None
    t, _ = samples[first]
    recovery = next((ts for ts,p in samples[first+1:]
                     if direction*(p/start_price-1)<=0), None)
    return {"first_extreme_after_minutes":(t-samples[0][0])/60000,
            "return_to_baseline_minutes":(recovery-t)/60000 if recovery is not None else None,
            "right_censored":recovery is None,
            "followup_minutes":(samples[-1][0]-t)/60000}


def forward(samples,index,symbol,venue,start_price,*,exit_book=None,motifs=None):
    start=samples[index][0]
    later=[(ts,assets[symbol][venue]["p"])
           for ts,assets in samples[index+1:]
           if ts<=start+HORIZON_MS+MAX_FUTURE_DELAY_MS
              and symbol in assets and venue in assets[symbol]
              and isinstance(assets[symbol][venue].get("p"),(float,int))]
    end=next(((ts,p) for ts,p in later if
             start+HORIZON_MS<=ts<=start+HORIZON_MS+MAX_FUTURE_DELAY_MS),None)
    within=[(ts,p) for ts,p in later if ts<=start+HORIZON_MS]
    if end is None or len(within)<MIN_FUTURE_SAMPLES:
        return {"status":"PENDING_INCOMPLETE_FUTURE_SNAPSHOTS"}
    sampled=[(start,start_price)]+within+[end]
    if any((b[0]-a[0])>90*60000 for a,b in zip(sampled,sampled[1:])):
        return {"status":"PENDING_GAPS_IN_FUTURE_SAMPLING"}
    if any(not math.isfinite(p) or p<=0 for _,p in sampled):
        return {"status":"CENSORED_INVALID_FUTURE_PRICE"}
    if any(abs(b[1]/a[1]-1)>.75 for a,b in zip(sampled,sampled[1:])):
        return {"status":"CENSORED_POSSIBLE_SCALE_CHANGE"}
    if exit_book is not None:
        # First strictly later snapshot, not a contemporaneous fill.
        from exit_policy_research import compare_peer as compare_exits, add as add_exits
        # Stop exactly at the original first terminal observation.
        marks=sorted(dict((ts,p) for ts,p in later if ts<=end[0]).items())
        if len(marks)>=3:
            prices=[p for _,p in marks]
            for side in (-1,1):
                vals=[side*(p/prices[0]-1) for p in prices]
                outcome=compare_exits(vals[:-1],vals,.002)
                for motif,active in (motifs or {}).items():
                    if active is True:
                        key=venue+"/"+motif+"/"+str(side)
                        add_exits(exit_book,key,outcome)
                        if outcome and outcome["fixed"]["net"]<=0:
                            add_exits(exit_book,key+"/original_nonpositive_diagnostic",outcome)
    high=max(p for _,p in within)
    low=min(p for _,p in within)
    up=100*(high/start_price-1)
    down=100*(low/start_price-1)
    label=("BOTH_SIDES_EXTREME" if up>=EXTREME_MOVE_PCT and down<=-EXTREME_MOVE_PCT
           else "UPSIDE_EXTREME" if up>=EXTREME_MOVE_PCT
           else "DOWNSIDE_EXTREME" if down<=-EXTREME_MOVE_PCT
           else "NO_EXTREME_MOVE")
    return {"status":"OBSERVED_FUTURE_ONLY_NOT_EXECUTION",
            "label":label,"shock_path_up":shock_path([(start,start_price)]+within,start_price,1),
            "shock_path_down":shock_path([(start,start_price)]+within,start_price,-1),
            "forward_4h_max_snapshot_return_pct":round(up,5),
            "forward_4h_min_snapshot_return_pct":round(down,5),
            "future_end_utc":datetime.fromtimestamp(end[0]/1000,timezone.utc).isoformat()}

def study(records,include_rows=False):
    # A bounded review window is EXPLORATORY. No retrospective re-labelling
    # of a signal. Requires V8 samples *before* each event.
    valid=records[-HISTORY_SCANS:]
    scans=[(r["scan_utc_ms"],unpack(r["packed_assets"])) for r in valid]
    by_asset=defaultdict(list)
    for ts,assets in scans:
        for sym,venues in assets.items():
            by_asset[sym].append((ts,venues))
    rows=[];skipped=Counter();last_eligible={};exit_book={}
    for idx,(t,assets) in enumerate(scans):
        for sym,current in sorted(assets.items()):
            # UTC 4h buckets make cohort inclusion deterministic even when
            # a bounded V11 archive window slides forward between runs.
            bucket=t//HORIZON_MS
            if last_eligible.get(sym)==bucket:continue
            own=by_asset[sym]
            available_venues=0
            for venue in SOURCE_ORDER:
                if venue not in current:continue
                available_venues+=1
                z=features(own,t,venue)
                if z is None:
                    # Do not discard a coin just because preferred OKX data is
                    # discontinuous: inspect another venue's *own* prior tape.
                    # Never merge bars, prices or OI between venues.
                    continue
                # Exclude already-running moves BEFORE any future labels.
                if abs(z["price_return_2h_pct"])>3 or abs(z["return_24h_pct"])>15:
                    skipped["ALREADY_MOVING_NOT_PRECURSOR"]+=1
                    break
                if z["turnover_24h_usdt"]<100000:
                    skipped["INSUFFICIENT_ASOF_LIQUIDITY_PROXY"]+=1
                    break
                last_eligible[sym]=bucket
                outcome=forward(scans,idx,sym,venue,current[venue]["p"],exit_book=exit_book,motifs=z["motifs"])
                rows.append({"observed_utc":datetime.fromtimestamp(t/1000,timezone.utc).isoformat(),
                    "symbol":sym,"venue":venue,"features":z,"future":outcome,
                    "case_ascertainment":"FULL_ASOF_COHORT_NOT_SELECTED_BY_POST_EVENT_WINNER",
                    "trade_authorized":False})
                break
            else:
                if available_venues:
                    skipped["NO_2H_ASOF_HISTORY_ON_ANY_VENUE"]+=1
    eligible=[r for r in rows if r["future"]["status"]=="OBSERVED_FUTURE_ONLY_NOT_EXECUTION"]
    # Report full-universe denominators and matched contemporaneous controls
    # in frozen as-of liquidity + 24h return bands.
    bystratum=defaultdict(list)
    for r in eligible:
        # Controls must coexist at the exact SAME observation timestamp.
        bystratum[(r["observed_utc"],r["features"]["stratum"])].append(r)
    stats=[]
    for direction in ("UPSIDE_EXTREME","DOWNSIDE_EXTREME"):
        for motif in MOTIFS:
            cases=[];controls=[]
            for cohort in bystratum.values():
                yes=[r for r in cohort if r["future"]["label"]==direction]
                no=[r for r in cohort if r["future"]["label"]=="NO_EXTREME_MOVE"]
                if not yes or not no:continue
                cases.extend(yes);controls.extend(no)
            # Null OI is *missing*, never an absence of the risk motif.
            available_cases=[r for r in cases if r["features"]["motifs"][motif] is not None]
            available_controls=[r for r in controls if r["features"]["motifs"][motif] is not None]
            n=len(available_cases);m=len(available_controls)
            a=sum(r["features"]["motifs"][motif] is True for r in available_cases)
            b=sum(r["features"]["motifs"][motif] is True for r in available_controls)
            case_frac=a/n if n else None
            control_frac=b/m if m else None
            stats.append({"target":direction,"motif":motif,
                "all_cases_in_matching_strata":len(cases),
                "all_controls_in_matching_strata":len(controls),
                "cases_with_matched_asof_stratum":n,
                "matched_nonmover_controls":m,
                "cases_with_motif":a,"controls_with_motif":b,
                "case_motif_fraction":round(case_frac,5) if case_frac is not None else None,
                "control_motif_fraction":round(control_frac,5) if control_frac is not None else None,
                "enrichment_ratio_exploratory":round(case_frac/control_frac,4)
                  if case_frac is not None and control_frac else None,
                "status":"NO_PRECURSOR_EVIDENCE" if n<MIN_CASES_PER_DIRECTION or m<MIN_CONTROLS
                   else "EXPLORATORY_ONLY_MUST_PREREGISTER_AND_FORWARD_VALIDATE"})
    # Conditional on a future extreme: descriptive only, never an entry feature.
    paths={}
    for direction,key in (("up","shock_path_up"),("down","shock_path_down")):
        marks=[r["future"][key] for r in eligible if r["future"].get(key) is not None]
        recovered=[x["return_to_baseline_minutes"] for x in marks if not x["right_censored"]]
        paths[direction]={"observed_extremes":len(marks),"recovered":len(recovered),
                          "right_censored":sum(x["right_censored"] for x in marks),
                          "mean_recovered_only_minutes":sum(recovered)/len(recovered) if recovered else None}
    from exit_policy_research import report as exit_report
    result={"schema":"EAR.v9_preimpulse_case_control.v1",
       "exit_reference_study":{"cost_bps":20,"next_snapshot_only":True,"not_execution_or_oos":True,"negative_subset_is_outcome_conditioned":True,"groups":exit_report(exit_book)},
       "post_shock_path_diagnostic":paths,
       "scans_in_window":len(scans),"eligible_asof_cohort_count":len(rows),
       "matured_full_control_population":len(eligible),
       "future_label_counts":dict(Counter(r["future"].get("label",r["future"]["status"]) for r in rows)),
       "skipped_asof_reasons":dict(skipped),
       "case_control_stats":stats,"recent_examples":rows[-40:],
       "constraints":{"decision_timestamp":"BEFORE_SUBSEQUENT_4H_OUTCOME",
          "event_definition":">=12pct observed up/down move within 4h from frozen earlier asof price",
          "prior_motion_screen":"ABS_PREVIOUS_2H_RETURN<=3pct_AND_ABS_24H_RETURN<=15pct",
          "control_selection":"EXACT_SAME_ASOF_SCAN_TIME_24H_TURNOVER_AND_PRICE_MOVE_BANDS_NOT_POST_HOC_WINNER_LIST",
          "one_sample_per_symbol_per_4h":True,
          "underlying_future_extrema_are_SAMPLED_not_actual_high_low":True,
          "zero_backfill_before_first_v8_observation":True,
          "historical_asof_features_only":True,
          "rolling_24h_turnover_changes_not_true_1h_buy_volume":True,
          "OI_on_OKX_only_from_FIRST_V9_asof_snapshot_no_historical_backfill":True,
          "funding_and_signed_taker_flow_NOT_AVAILABLE":True,
          "multiple_hypotheses_not_corrected":True,
          "pristine_holdout":False},
       "significant_common_metric_discovered":False,
       "proven_profitable_strategy":False,
       "paper_approved":False,"trade_authorized":False}
    if include_rows:
        # Only observed and matured, strictly chronological case and control
        # rows; never write this large dataset to the regular V9 artifact.
        result["matured_cohort_rows"]=eligible
    return result

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--ledger",required=True)
    parser.add_argument("--out",default="out/v9_preimpulse")
    args=parser.parse_args()
    report=study(read(args.ledger))
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True)+"\n")
    lines=["# V9 pre-event commonality vs controls",
       "All cases are defined from future observations ONLY AFTER their as-of features were frozen.",
       f"Snapshots: {report['scans_in_window']}; as-of cohort: {report['eligible_asof_cohort_count']}; matured: {report['matured_full_control_population']}.",
       "Outcome counts: "+json.dumps(report["future_label_counts"],sort_keys=True),
       "No common pre-event metric validated without enough independent cases and same-period nonmovers.",
       "| Direction | Pre-event metric | Cases with controls | Nonmover controls | Observed case fraction | Control fraction | Status |",
       "|---|---|---:|---:|---:|---:|---|"]
    for r in report["case_control_stats"]:
        lines.append("| "+" | ".join(str(r[k]) for k in ("target","motif","cases_with_matched_asof_stratum",
           "matched_nonmover_controls","case_motif_fraction","control_motif_fraction","status"))+" |")
    lines+=["","No continuous OI/funding/delta collection in V8. Historical PIPPIN rise cannot be claimed as anticipated; the first V8 scan is after its move.",
            "No trade, no short fill, no PAPER, no validated alpha."]
    (out/"report.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    print("V9_PREIMPULSE",report["eligible_asof_cohort_count"],"asof",
          report["matured_full_control_population"],"matured",report["future_label_counts"])

if __name__=="__main__":main()
