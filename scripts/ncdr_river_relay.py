"""Positive-only WRA relays. An active Atom sample never establishes coverage."""
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from time import monotonic
from xml.etree.ElementTree import ParseError

from qualify_ncdr_wra import (ACTIVE, clock, get, parse_atom, parse_cap,
                             taipei_as_of, taipei_flood_assessment)

from ncdr_cwa_relay import SOURCE_KEY as CWA_KEY, MAX_CAPS as MAX_CWA_CAPS, index as cwa_index, parse_cap as parse_cwa_cap

SOURCE_KEY = "ncdr/wra_river_active_relay"
DISTRICT_KEY = "ncdr/wra_inundation_active_relay"
# #23: change only after a same-window live Taipei WRA dashboard / active
# Atom / Flood CAP match, including district, level, validity and lifecycle.
# No environment, command-line or bundle override.
DISTRICT_QUALIFIED = False
MAX_CAPS = 4
MAX_DISTRICT_CAPS = 4
CAP_WORKERS = 4
# Two waves per busy lane, each allowing two 8s attempts and a 10s backoff.
CAP_BUDGET_SECONDS = 55
MAX_CAP_SIZE = 100_000
MAX_FEED_SIZE = 500_000
LEVELS = {"一級警戒": "一", "二級警戒": "二", "三級警戒": "三"}
INVALID = (AttributeError, LookupError, TypeError, ValueError, OverflowError, ParseError)
FAILURES = INVALID + (OSError, HTTPException, RuntimeError)


def _reject(out, key, exc):
    product = "RIVER" if key == SOURCE_KEY else "CWA" if key == CWA_KEY else "DISTRICT"
    out.update(ok=False, response=None,
               error={"code": f"NCDR_{product}_NOT_QUALIFIED", "message": str(exc)[:300]})


def _index(feed, fetched, key):
    high = key == SOURCE_KEY
    seen = parse_atom(feed, fetched, high_water=high)
    count = len(seen["wra_urls"])
    limit = MAX_CAPS if high else MAX_DISTRICT_CAPS
    product, field = ("high-water", "high_water_caps") if high else ("district", "district_caps")
    rejected = []
    if not seen["fresh"]:
        rejected.append("active feed freshness outside window")
    if count > limit:
        rejected.append(f"{product} retrieval limit exceeded")
    if rejected:
        raise ValueError("; ".join(rejected) +
                         f"; updated={seen['updated']}; age_seconds={seen['age_seconds']}"
                         f"; entries={seen['entries']}; {field}={count}; limit={limit}")
    return seen


def _fetch_cap(url, high, deadline, cwa=False):
    if monotonic() >= deadline:
        raise TimeoutError("CAP deadline exceeded")
    data, info = get(url, high_water=high, is_cap=True, socket_timeout=8, max_backoff=10,
                     max_bytes=MAX_CAP_SIZE, deadline=deadline, **({"cwa": True} if cwa else {}))
    if len(data) > MAX_CAP_SIZE:
        raise ValueError("CAP payload too large")
    if cwa:
        parse_cwa_cap(data, url)
    elif not high:
        parse_cap(data, url, high_water=False)
    if monotonic() >= deadline:
        raise TimeoutError("CAP deadline exceeded")
    return data.decode("utf-8"), (None if high else info["fetched_utc"])


def _collect(keys):
    stamp = datetime.now(timezone.utc).isoformat()
    results = {key: {"ok": False, "http_status": None, "url": ACTIVE,
                     "fetched_at_utc": stamp, "response": None, "error": None}
               for key in keys}
    try:
        feed, info = get(ACTIVE, high_water=True, socket_timeout=8, max_backoff=10,
                         max_bytes=MAX_FEED_SIZE)
        for out in results.values():
            out.update(http_status=200, fetched_at_utc=info["fetched_utc"])
            out["transport_receipt"] = {k: info[k] for k in
                                        ("http_date_utc", "http_last_modified_utc", "http_age_seconds")
                                        if k in info}
        if len(feed) > MAX_FEED_SIZE:
            raise ValueError("active Atom payload too large")
        # Immutable bytes, text and clock shared by both products. Retain the
        # same text in successful receipts so either can be replayed alone.
        feed = bytes(feed)
        text = feed.decode("utf-8")
        fetched = clock(info["fetched_utc"])
    except FAILURES as exc:
        for key, out in results.items():
            _reject(out, key, exc)
        return results

    plans = {}
    for key, out in results.items():
        try:
            if key == CWA_KEY:
                _, candidate_urls = cwa_index(feed, fetched)
                urls = tuple(sorted(candidate_urls))
            else:
                index = _index(feed, fetched, key)
                urls = tuple(index["wra_urls"].values())
            if urls:
                plans[key] = urls
            else:
                out.update(ok=True, response={"feed_xml": text, "caps": {}})
        except FAILURES as exc:
            _reject(out, key, exc)

    # Reserve workers for each busy product so stalled reads cannot starve
    # its sibling. All CAP tasks share one monotonic cutoff. Never use a
    # prefix of a list: a skipped CAP could be a cancellation.
    pools, jobs = [], {}
    deadline = monotonic() + CAP_BUDGET_SECONDS
    try:
        for key, urls in plans.items():
            try:
                # CWA has a separate bounded pool so a warning product cannot
                # consume the WRA lanes' existing worker allocation.
                wra_plans = sum(k != CWA_KEY for k in plans)
                workers = min(len(urls), MAX_CWA_CAPS) if key == CWA_KEY else max(1, CAP_WORKERS // wra_plans)
                pool = ThreadPoolExecutor(max_workers=workers)
                pools.append(pool)
                jobs[key] = {url: pool.submit(_fetch_cap, url, key == SOURCE_KEY, deadline, *([True] if key == CWA_KEY else []))
                             for url in urls}
            except (RuntimeError, OSError) as exc:
                _reject(results[key], key, exc)
        done, _ = wait([f for group in jobs.values() for f in group.values()],
                       timeout=max(0, deadline - monotonic()))
        for key, group in jobs.items():
            out = results[key]
            if key == CWA_KEY:
                # A cap error quarantines its product, not all CWA products.
                # Never classify a skipped cancellation as an absence.
                pairs, errors = {}, {}
                for url, future in group.items():
                    if future not in done:
                        errors[url] = "CAP deadline exceeded"
                    else:
                        try:
                            pairs[url] = future.result()
                        except Exception as exc:
                            errors[url] = type(exc).__name__
                out.update(ok=True, response={"feed_xml": text,
                           "caps": {u:p[0] for u,p in pairs.items()},
                           "cap_fetched_utc": {u:p[1] for u,p in pairs.items()},
                           "cap_errors": errors})
                continue
            try:
                if not done.issuperset(group.values()):
                    raise TimeoutError("CAP deadline exceeded")
                pairs = {url: future.result() for url, future in group.items()}
                response = {"feed_xml": text, "caps": {u: p[0] for u, p in pairs.items()}}
                if key in (DISTRICT_KEY, CWA_KEY):
                    response["cap_fetched_utc"] = {u: p[1] for u, p in pairs.items()}
                out.update(ok=True, response=response)
            except FAILURES as exc:
                _reject(out, key, exc)
            except Exception as exc:
                # Worker exceptions must not discard a completed sibling.
                _reject(out, key, f"CAP worker failed ({type(exc).__name__})")
    finally:
        for pool in pools:
            pool.shutdown(wait=False, cancel_futures=True)
    return results


def collect_wra_river_relay():
    """Retain the single-product API and receipt for existing callers."""
    return _collect((SOURCE_KEY,))[SOURCE_KEY]


def collect_wra_relays():
    if not DISTRICT_QUALIFIED:
        return {SOURCE_KEY: collect_wra_river_relay()}
    return _collect((SOURCE_KEY, DISTRICT_KEY))


def collect_warning_relays():
    keys = (SOURCE_KEY, DISTRICT_KEY, CWA_KEY) if DISTRICT_QUALIFIED else (SOURCE_KEY, CWA_KEY)
    return _collect(keys)


def _sample(source, key, as_of, collection_as_of):
    """Recheck even persisted snapshots. Separate acquisition and report clocks."""
    if not isinstance(source, dict) or source.get("ok") is not True or source.get("url") != ACTIVE:
        raise ValueError("unavailable relay")
    fetched = clock(source["fetched_at_utc"])
    start = as_of if collection_as_of is None else collection_as_of
    if not -timedelta(minutes=5) <= fetched - start <= timedelta(hours=2):
        raise ValueError("outside collection window")
    data = source["response"]
    feed, caps = data["feed_xml"].encode("utf-8"), data["caps"]
    if len(feed) > MAX_FEED_SIZE or not isinstance(caps, dict):
        raise ValueError("invalid relay payload")
    summary = _index(feed, fetched, key)
    expected = set(summary["wra_urls"].values())
    if set(caps) != expected:
        raise ValueError("incomplete CAP set")
    review = max(as_of, fetched) if collection_as_of is not None else as_of
    cap_times = {}
    if key == DISTRICT_KEY:
        times = data.get("cap_fetched_utc", {})
        if not isinstance(times, dict) or set(times) != expected:
            raise ValueError("incomplete district receipts")
        review = max(review, fetched)
        for url, value in times.items():
            stamp = clock(value)
            if not fetched <= stamp <= start + timedelta(hours=2):
                raise ValueError("invalid CAP capture time")
            cap_times[url] = stamp
            review = max(review, stamp)
    updated = clock(summary["updated"])
    if (collection_as_of is not None or key == DISTRICT_KEY) and review - updated > timedelta(hours=1):
        raise ValueError("feed expired by review")
    messages = []
    for url in sorted(expected):
        payload = caps[url].encode("utf-8")
        if len(payload) > MAX_CAP_SIZE:
            raise ValueError("CAP payload too large")
        messages.append(parse_cap(payload, url, high_water=key == SOURCE_KEY))
    return messages, review, fetched, updated, cap_times


def _utc(stamp):
    return stamp.astimezone(timezone.utc).isoformat()


def _warning(row, key):
    return {"name": row["district"], "level": LEVELS[row["level"]],
            "detail": row["meaning"], "applies_taipei": True,
            "source": key, "source_url": row["source_url"],
            "effective_utc": _utc(row["effective"]), "valid_to_utc": _utc(row["expires"])}


def positive_taipei_warnings(source, as_of, *, collection_as_of=None):
    try:
        messages, review, fetched, _, _ = _sample(source, SOURCE_KEY, as_of, collection_as_of)
        timing = ({"valid_at_utc": _utc(review), "source_fetched_at_utc": _utc(fetched)}
                  if collection_as_of is not None else {})
        return [{**_warning(row, SOURCE_KEY), **timing} for row in taipei_as_of(messages, review)]
    except INVALID:
        return []


def district_assessment(source, as_of, *, collection_as_of=None):
    """Scope a complete Flood sample without inferring a city-wide negative."""
    if not DISTRICT_QUALIFIED:
        return {"state": "disabled", "warnings": []}
    try:
        messages, review, fetched, updated, times = _sample(
            source, DISTRICT_KEY, as_of, collection_as_of)
        sample = taipei_flood_assessment(messages, review, complete_sample=True)
        warnings = [{**_warning(row, DISTRICT_KEY), "geocode": row["geocode"],
                     "valid_at_utc": _utc(review), "atom_updated_utc": _utc(updated),
                     "atom_fetched_at_utc": _utc(fetched),
                     "source_fetched_at_utc": _utc(times[row["source_url"]])}
                    for row in sample["rows"]]
        return {"state": sample["state"], "warnings": warnings,
                "district_conflict_count": len(sample["district_conflicts"])}
    except INVALID:
        return {"state": "unassessed", "warnings": []}
    except Exception as exc:
        # The outer compute fallback would otherwise discard all four cities.
        return {"state": "unassessed", "warnings": [], "adapter_error": type(exc).__name__}
