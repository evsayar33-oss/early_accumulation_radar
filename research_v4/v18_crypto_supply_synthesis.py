"""Prospective synthesis of V18 crypto setups with crypto supply conditions."""
from collections import defaultdict
import math
from research_v4.crypto_supply import catalog as supply_catalog
from research_v4.crypto_supply import VERSION as SUPPLY_VERSION
from research_v4.crypto_supply import digest
from radar.ledger import digest as ledger_digest

VERSION = "EAR.v18-crypto-supply-synthesis.v1"
SOURCES = ("COINGECKO", "COINPAPRIKA", "DEXSCREENER")
MAX_AGE_MS = 2 * 60 * 60 * 1000
CONDITIONS_PER_SOURCE = 2
QUOTES = ("USDT", "USDC", "BUSD", "FDUSD", "TUSD", "USD", "BTC", "ETH", "EUR")


def _condition_id(conditions):
    return digest([SUPPLY_VERSION, conditions])


def feature_key(source, conditions):
    return "crypto_supply_" + source.lower() + "_" + _condition_id(conditions)


def all_conditions():
    singles, pairs = supply_catalog()
    return singles + pairs


def select_conditions(cycle):
    catalog = all_conditions()
    selected = {}
    if not catalog:
        return selected
    for i, source in enumerate(SOURCES):
        start = (max(0, cycle) * CONDITIONS_PER_SOURCE + i * CONDITIONS_PER_SOURCE) % len(catalog)
        selected[source] = [catalog[(start + j) % len(catalog)]
                            for j in range(CONDITIONS_PER_SOURCE)]
    return selected


def base_ticker(symbol):
    value = str(symbol).upper()
    for quote in QUOTES:
        if value.endswith(quote) and len(value) > len(quote):
            base = value[:-len(quote)]
            return base if base.isalnum() else None
    return None


def contexts(state, asof):
    """Return fresh, unique-by-source ticker context; ambiguous tickers are excluded."""
    chosen = select_conditions(asof // MAX_AGE_MS)
    grouped = defaultdict(lambda: defaultdict(dict))
    snapshots = state.get("snapshots", {}) if isinstance(state, dict) else {}
    # Source V1 writes Unix seconds; V18 clocks are integer milliseconds.
    # An explicit unit is mandatory for a projected state. Legacy source V1
    # has a documented seconds clock; schema-less fixtures may use ms.
    unit=state.get("time_unit","s" if state.get("schema")==SUPPLY_VERSION else "ms")
    if unit not in ("s","ms"):
        raise ValueError("SUPPLY_CONTEXT_CLOCK_UNIT")
    def millis(value):
        return math.ceil(value*(1000 if unit=="s" else 1))
    projection=state.get("projection_asof")
    if projection is not None and (type(projection) not in (int,float) or not math.isfinite(projection)
                                   or millis(projection)>asof):
        snapshots={}
    for snap in snapshots.values():
        if not isinstance(snap, dict):
            continue
        source, ticker, asset = snap.get("source"), str(snap.get("symbol", "")).upper(), snap.get("asset")
        seen = snap.get("seen")
        if source not in SOURCES or not ticker.isalnum() or not 2 <= len(ticker) <= 20 or not isinstance(asset, str) or type(seen) not in (int, float):
            continue
        if not math.isfinite(seen) or not 0 <= asof - millis(seen) <= MAX_AGE_MS:
            continue
        old = grouped[source][ticker].get(asset)
        if old is None or seen > old.get("seen", 0):
            grouped[source][ticker][asset] = snap

    result = {}
    ambiguous = 0
    eligible = 0
    for source in SOURCES:
        for ticker, assets in grouped[source].items():
            if len(assets) != 1:
                ambiguous += 1
                continue
            snap = next(iter(assets.values()))
            raw, derived = snap.get("features", {}), snap.get("derived_features", {})
            if not isinstance(raw, dict) or not isinstance(derived, dict):
                continue
            vals = dict(raw)
            vals.update(derived)
            flags, times = {}, {}
            for conditions in chosen[source]:
                if not all(type(vals.get(k)) in (int, float, bool) for k, _ in conditions):
                    continue
                name = feature_key(source, conditions)
                flags[name] = all(vals[k] >= threshold for k, threshold in conditions)
                times[name] = millis(snap["seen"])
            if flags:
                eligible += 1
                entry = result.setdefault(ticker, {"features": {}, "times": {}})
                entry["features"].update(flags)
                entry["times"].update(times)
    return result, {
        "source_lane": SUPPLY_VERSION, "join_policy": "unique_provider_asset_per_ticker",
        "ambiguous_ticker_source_pairs": ambiguous, "eligible_ticker_source_pairs": eligible,
        "active_conditions_per_source": CONDITIONS_PER_SOURCE,
        "condition_catalog": len(all_conditions()), "cycle": asof // MAX_AGE_MS,
        "asof": asof,
    }


def plans(specs, available_features, cohort, *, make_rule, rule_id, cycle):
    """Pair a fair rotating sample of supply conditions with every base V18 setup."""
    tf = "15m"
    selected = select_conditions(cycle)
    for source, conditions_list in selected.items():
        for conditions in conditions_list:
            feature = feature_key(source, conditions)
            if feature not in available_features:
                continue
            for direction, close, reaction, operator, threshold in (
                ("UP", "upper_close", "compression_release_up", "above", .02),
                ("DOWN", "lower_close", "compression_release_down", "below", -.02),
            ):
                setups = {
                    "quiet_volume_z": [("quiet", True), ("volume_z2", True), (close, True)],
                    "compression_release": [(reaction, True)],
                }
                for key, spec in sorted(specs.items()):
                    if (spec.get("family"), spec.get("frame"), spec.get("window"),
                        spec.get("operator"), spec.get("threshold")) == (
                            "rolling_vwap_distance", tf, 20, operator, threshold):
                        setups["compression_vwap20"] = [(reaction, True), (key, True)]
                        break
                for setup, terms in setups.items():
                    rule = make_rule("CRYPTO", direction, terms + [(feature, True)])
                    yield {
                        "rule_id": rule_id(rule), "rule": rule, "cohort": cohort,
                        "dataset": ledger_digest([VERSION, source, conditions, setup, rule]),
                        "stats": {}, "setup": "crypto_supply_" + setup,
                        "arm": source + ":" + _condition_id(conditions),
                        "proxy": "CRYPTO_SUPPLY", "synthesis_source": source,
                        "supply_condition_id": _condition_id(conditions),
                    }
