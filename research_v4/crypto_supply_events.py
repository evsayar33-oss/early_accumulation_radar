"""Conservative parsers for CoinPaprika's public crypto event and venue APIs."""
from datetime import datetime, timezone
from collections import defaultdict
import math


def _number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if value.tzinfo is None:value=value.replace(tzinfo=timezone.utc)
        return value.timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


_WORDS = {
    "listing": ("listing", "listed", "delisting", "delisted"),
    "tokenomics": ("unlock", "vesting", "airdrop", "tokenomics", "burn", "supply", "staking", "reward"),
    "governance": ("governance", "proposal", "vote", "voting", "dao"),
    "security": ("exploit", "hack", "vulnerability", "security incident", "audit"),
    "legal": ("regulatory", "regulation", "lawsuit", "court", "sec filing", "legal"),
    "partnership": ("partnership", "partner", "integration", "collaboration"),
    "launch_upgrade": ("launch", "mainnet", "testnet", "upgrade", "hard fork", "hardfork", "release", "migration"),
    "funding": ("funding", "investment", "raise", "financing"),
    "conference": ("conference", "summit", "meetup", "ama", "webinar"),
}


def event_values(rows, seen):
    """Return short-window, fetched-now event flags; never backfill publication time."""
    if not isinstance(rows, list):
        raise ValueError("COINPAPRIKA_EVENTS_SCHEMA")
    found = []
    features = {"coinpaprika_event_count_30d": 0}
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _time(row.get("date"))
        end = _time(row.get("date_to")) or start
        if start is None or end is None or end < seen - 7 * 86400 or start > seen + 30 * 86400:
            continue
        title = row.get("name")
        if not isinstance(title, str) or not title.strip():
            continue
        text = (title + " " + str(row.get("description") or "")).lower()
        families = [family for family, words in _WORDS.items() if any(word in text for word in words)]
        if row.get("is_conference") is True and "conference" not in families:families.append("conference")
        family = families[0] if len(families) == 1 else ("multiple" if families else "unclassified")
        if start >= seen and start <= seen + 30 * 86400:
            features["coinpaprika_event_count_30d"] += 1
            features["coinpaprika_event_upcoming_30d"] = 1
            if start <= seen + 7 * 86400:
                features["coinpaprika_event_upcoming_7d"] = 1
            for name in families:
                features["coinpaprika_event_" + name + "_30d"] = 1
        if end < seen and end >= seen - 7 * 86400:
            features["coinpaprika_event_recent_7d"] = 1
            for name in families:
                features["coinpaprika_event_recent_" + name + "_7d"] = 1
        link = row.get("link")
        proof = row.get("proof_image_link")
        found.append({
            "name": title.strip()[:240],
            "date": row.get("date"),
            "date_to": row.get("date_to"),
            "family": family,
            "link": link if isinstance(link, str) and link.startswith("https://") else None,
            "proof_image_link": proof if isinstance(proof, str) and proof.startswith("https://") else None,
            "is_conference": row.get("is_conference") is True,
            "observed_at": seen,
        })
    return features, found[:20]


def market_values(rows, seen):
    """Summarize fresh, non-outlier markets by exact exchange ID."""
    if not isinstance(rows, list):
        raise ValueError("COINPAPRIKA_MARKETS_SCHEMA")
    exchange_volume = defaultdict(float)
    market_count = spot_count = 0
    for row in rows:
        if not isinstance(row, dict) or row.get("outlier") is True:
            continue
        stamp = _time(row.get("last_updated"))
        if stamp is None or not 0 <= seen - stamp <= 86400:
            continue
        eid = row.get("exchange_id")
        quote = row.get("quotes", {}).get("USD", {})
        volume = _number(quote.get("volume_24h"))
        if not isinstance(eid, str) or not eid or volume is None or volume <= 0:
            continue
        market_count += 1
        spot_count += int(str(row.get("category", "")).lower() == "spot")
        exchange_volume[eid] += volume
    total = sum(exchange_volume.values())
    if total <= 0:
        return {}
    shares = [value / total for value in exchange_volume.values()]
    return {
        "coinpaprika_market_count": market_count,
        "coinpaprika_spot_market_count": spot_count,
        "coinpaprika_exchange_count": len(exchange_volume),
        "coinpaprika_market_volume_usd": total,
        "coinpaprika_top_exchange_share": max(shares),
        "coinpaprika_exchange_hhi": sum(value * value for value in shares),
    }
