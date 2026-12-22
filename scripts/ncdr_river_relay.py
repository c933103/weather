"""Positive-only fallback for WRA river alerts, without asserting feed coverage."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from xml.etree.ElementTree import ParseError

from qualify_ncdr_wra import ACTIVE, clock, get, parse_atom, parse_cap, taipei_as_of

SOURCE_KEY = "ncdr/wra_river_active_relay"
MAX_CAPS = 4
MAX_CAP_SIZE = 100_000
MAX_FEED_SIZE = 500_000
LEVELS = {"一級警戒": "一", "二級警戒": "二", "三級警戒": "三"}


def collect_wra_river_relay():
    """Fetch public official XML only; cap the number, size and backoff of reads."""
    stamp = datetime.now(timezone.utc).isoformat()
    out = {"ok": False, "http_status": None, "url": ACTIVE,
           "fetched_at_utc": stamp, "response": None, "error": None}
    try:
        feed, info = get(ACTIVE, high_water=True, socket_timeout=8, max_backoff=10)
        out.update(http_status=200, fetched_at_utc=info["fetched_utc"])
        # Transport timestamps are evidence only, not authorization to relax
        # the existing publication-time or complete-CAP acceptance gates.
        out["transport_receipt"] = {key: info[key] for key in
                                    ("http_date_utc", "http_last_modified_utc", "http_age_seconds")
                                    if key in info}
        if len(feed) > MAX_FEED_SIZE:
            raise ValueError("active Atom payload too large")
        seen = parse_atom(feed, clock(out["fetched_at_utc"]), high_water=True)
        urls = list(seen["wra_urls"].values())
        # Both rejections remain fail-closed, but retain the exact signal
        # that distinguishes stale upstream data from a bounded fan-out.
        rejected = []
        if not seen["fresh"]:
            rejected.append("active feed freshness outside window")
        if len(urls) > MAX_CAPS:
            rejected.append("high-water retrieval limit exceeded")
        if rejected:
            raise ValueError("; ".join(rejected) +
                             f"; updated={seen['updated']}; age_seconds={seen['age_seconds']}"
                             f"; entries={seen['entries']}; high_water_caps={len(urls)}; limit={MAX_CAPS}")

        def fetch(url):
            data, _ = get(url, high_water=True, is_cap=True, socket_timeout=8, max_backoff=10)
            if len(data) > MAX_CAP_SIZE:
                raise ValueError("CAP payload too large")
            return url, data.decode("utf-8")

        with ThreadPoolExecutor(max_workers=MAX_CAPS) as pool:
            caps = dict(pool.map(fetch, urls))
        out.update(ok=True, response={"feed_xml": feed.decode("utf-8"), "caps": caps})
    except (OSError, HTTPException, RuntimeError, ValueError, TypeError, ParseError) as exc:
        out["error"] = {"code": "NCDR_RIVER_NOT_QUALIFIED", "message": str(exc)[:300]}
    return out


def positive_taipei_warnings(source, as_of, *, collection_as_of=None):
    """Check positive evidence at its report time, keeping acquisition bounds separate."""
    if not isinstance(source, dict) or not source.get("ok") or source.get("url") != ACTIVE:
        return []
    try:
        fetched = clock(source["fetched_at_utc"])
        acquisition_start = as_of if collection_as_of is None else collection_as_of
        if not -timedelta(minutes=5) <= fetched - acquisition_start <= timedelta(hours=2):
            return []
        data = source["response"]
        feed, caps = data["feed_xml"].encode("utf-8"), data["caps"]
        if len(feed) > MAX_FEED_SIZE or not isinstance(caps, dict):
            return []
        summary = parse_atom(feed, fetched, high_water=True)
        expected = set(summary["wra_urls"].values())
        if not summary["fresh"] or not 0 < len(expected) <= MAX_CAPS or set(caps) != expected:
            return []
        review_time = as_of
        if collection_as_of is not None:
            # A late edition cannot assert what was known before its capture.
            review_time = max(as_of, fetched)
            if review_time - clock(summary["updated"]) > timedelta(hours=1):
                return []
        messages = []
        for url in sorted(expected):
            payload = caps[url].encode("utf-8")
            if len(payload) > MAX_CAP_SIZE:
                return []
            messages.append(parse_cap(payload, url, high_water=True))
        return [{
            "name": row["district"], "level": LEVELS[row["level"]],
            "detail": row["meaning"], "applies_taipei": True,
            "source": SOURCE_KEY, "source_url": row["source_url"],
            "effective_utc": row["effective"].astimezone(timezone.utc).isoformat(),
            "valid_to_utc": row["expires"].astimezone(timezone.utc).isoformat(),
            **({"valid_at_utc": review_time.astimezone(timezone.utc).isoformat(),
                "source_fetched_at_utc": fetched.astimezone(timezone.utc).isoformat()}
               if collection_as_of is not None else {}),
        } for row in taipei_as_of(messages, review_time)]
    except (AttributeError, KeyError, TypeError, ValueError, ParseError):
        return []
