"""Evidence-only NCDR/WRA adapter qualification; never publishes a forecast."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import argparse
import math
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

HOST = "alerts.ncdr.nat.gov.tw"
ROOT = f"https://{HOST}"
ACTIVE = f"{ROOT}/webapi/RssAtomFeeds.ashx"
ARCHIVE = f"{ROOT}/webapi/RssAtomFeed.ashx?AlertType=8"
TAIPEI = f"{ROOT}/webapi/RssAtomFeed.ashx?County={quote('臺北市')}"
CAP_PATH = re.compile(r"/Capstorage/WRA/(\d{4})/Flood/(WRA_FloodWarn_\d{14}_\d{4})\.cap")
HIGH_WATER_CAP_PATH = re.compile(r"/Capstorage/WRA/(\d{4})/highWater/(WRA_WaterLevelWarn_\d{14}_\d{4})\.cap")
HIGH_WATER_ARCHIVE = f"{ROOT}/webapi/RssAtomFeed.ashx?AlertType=11"
HIGH_WATER_FIXED = (
    "WRA_WaterLevelWarn_20261023220900_0000",  # Taipei Datong, L3
    "WRA_WaterLevelWarn_20261023222900_0000",  # cancellation of the above
    "WRA_WaterLevelWarn_20261023232900_0000",  # New Taipei, not Taipei City
)
ATOM = "{http://www.w3.org/2005/Atom}"
CAP = "{urn:oasis:names:tc:emergency:cap:1.2}"
MAX_BYTES = 2_000_000
# DGBAS / MOI administrative crosswalk (Taiwan_Geocode_103, Taipei).
# Keep the issuing authority's caption separately; neither field wins a conflict.
TAIPEI_DISTRICT_CODES = {
    name: f"630{index:02d}00"
    for index, name in enumerate(
        ("松山區", "信義區", "大安區", "中山區", "中正區", "大同區",
         "萬華區", "文山區", "南港區", "內湖區", "士林區", "北投區"), 1
    )
}
DISTRICTS = set(TAIPEI_DISTRICT_CODES.values())
EVENT = "profile:CAP-TWP:Event:1.0"
SENDER = "ddmt01@wra.gov.tw"
FIXED = [
    "2026/Flood/WRA_FloodWarn_20260604183730_0003.cap",
    "2026/Flood/WRA_FloodWarn_20260626045730_0000.cap",
    "2026/Flood/WRA_FloodWarn_20261023113730_0000.cap",
    "2026/Flood/WRA_FloodWarn_20261023120730_0000.cap",
]


def clock(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("timestamp must include an offset")
    return parsed


def cap_url(url, *, high_water=False):
    p = urlsplit(url)
    path = HIGH_WATER_CAP_PATH if high_water else CAP_PATH
    return path.fullmatch(p.path) if (
        p.scheme == "https" and p.netloc == HOST and not p.query and not p.fragment
    ) else None


def xml(data, root_tag):
    if len(data) > MAX_BYTES or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.I):
        raise ValueError("XML size or declaration rejected")
    root = ET.fromstring(data)
    if root.tag != root_tag:
        raise ValueError("unexpected XML root/namespace")
    return root


def parse_atom(data, now, *, high_water=False):
    root = xml(data, ATOM + "feed")
    updated = clock(root.findtext(ATOM + "updated", ""))
    wra_urls = {}
    entries = root.findall(ATOM + "entry")
    for entry in entries:
        for link in entry.findall(ATOM + "link"):
            url = link.get("href", "")
            match = cap_url(url, high_water=high_water)
            if link.get("rel") == "alternate" and match:
                wra_urls[match[2]] = url
    age = now - updated
    return {"updated": updated.isoformat(), "age_seconds": int(age.total_seconds()),
            "fresh": timedelta(minutes=-5) <= age <= timedelta(hours=1),
            "entries": len(entries), "wra_urls": wra_urls}


def named(node, tag):
    return [(p.findtext(CAP + "valueName"), p.findtext(CAP + "value"))
            for p in node.findall(CAP + tag)]


def parse_cap(data, url, *, high_water=False):
    match = cap_url(url, high_water=high_water)
    event_code = "highWater" if high_water else "Flood"
    id_prefix = "WRA_WaterLevelWarn" if high_water else "WRA_FloodWarn"
    levels = {"一級警戒", "二級警戒", "三級警戒"} if high_water else {"一級警戒", "二級警戒"}
    if not match:
        raise ValueError("unexpected WRA CAP URL")
    root = xml(data, CAP + "alert")
    def field(key):
        return root.findtext(CAP + key, "").strip()
    if (field("identifier") != match[2] or field("sender") != SENDER or
            field("status") != "Actual" or field("scope") != "Public"):
        raise ValueError("unexpected CAP identity, issuer, or publication status")
    mode = field("msgType")
    if mode not in {"Alert", "Update", "Cancel"}:
        raise ValueError("unexpected WRA CAP message type")
    sent = clock(field("sent"))
    refs = set()
    for ref in field("references").split():
        sender, identifier, issued = ref.split(",", 2)
        issued = clock(issued)
        if sender != SENDER or not re.fullmatch(rf"{id_prefix}_\d{{14}}_\d{{4}}", identifier) or issued >= sent:
            raise ValueError("invalid CAP reference")
        refs.add((identifier, issued))
    if mode in {"Update", "Cancel"} and not refs:
        raise ValueError("missing CAP lifecycle reference")
    rows, conflicts, recognized = [], [], False
    for info in root.findall(CAP + "info"):
        if (EVENT, event_code) not in named(info, "eventCode"):
            continue
        recognized = True
        if mode == "Cancel":
            continue
        start = clock(info.findtext(CAP + "effective", ""))
        end = clock(info.findtext(CAP + "expires", ""))
        level = dict(named(info, "parameter")).get("severity_level")
        if end <= start or level not in levels:
            raise ValueError("invalid WRA validity interval or severity")
        for area in info.findall(CAP + "area"):
            caption = area.findtext(CAP + "areaDesc", "")
            codes = {code for key, code in named(area, "geocode")
                     if key == "Taiwan_Geocode_103" and code is not None}
            if not high_water:
                normalized = caption.strip().replace("台", "臺")
                district = normalized.removeprefix("臺北市")
                expected = TAIPEI_DISTRICT_CODES.get(district)
                # This is a district product. A cross-city label, conflicting
                # code or unknown Taipei scope cannot be counted as a positive
                # for either district, nor as evidence of no warning.
                if (expected or codes & DISTRICTS or normalized.startswith("臺北市")) and (
                    not expected or codes != {expected}
                ):
                    conflicts.append({
                        "district": caption, "geocodes": sorted(codes), "expected": expected,
                        "effective": start, "expires": end, "source_url": url,
                    })
                    continue
            for code in sorted(codes & DISTRICTS):
                rows.append({"district": caption, "geocode": code, "level": level,
                             "effective": start, "expires": end,
                             "meaning": ("river high-water warning" if high_water else
                                         "conditional inundation warning"), "source_url": url})
    if not recognized:
        raise ValueError(f"missing WRA {event_code} event code")
    return {"key": (field("identifier"), sent), "type": mode, "refs": refs,
            "rows": rows, "district_conflicts": conflicts}


def _taipei_current_items(messages, as_of, field):
    messages = {m["key"]: m for m in messages if m["key"][1] <= as_of}
    superseded = {k for m in messages.values() for k in m["refs"]}
    return [row for key, msg in sorted(messages.items()) if key not in superseded
            for row in msg.get(field, []) if row["effective"] <= as_of < row["expires"]]


def taipei_as_of(messages, as_of):
    return _taipei_current_items(messages, as_of, "rows")


def taipei_flood_assessment(messages, as_of, *, complete_sample):
    """Preserve verified positives without mistaking unresolved geography for no warning."""
    rows = taipei_as_of(messages, as_of)
    conflicts = _taipei_current_items(messages, as_of, "district_conflicts")
    state = ("unassessed" if not complete_sample else
             "unassessed_geography" if conflicts else
             "taipei_warning_verified" if rows else "no_taipei_warning_in_sample")
    return {"rows": rows, "district_conflicts": conflicts, "state": state}


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def retry_delay(value, now):
    """Honor server backoff without keeping the qualification runner idle indefinitely."""
    try:
        if value is None:
            delay = 20
        elif value.isdigit():
            delay = int(value)
        else:
            delay = math.ceil((parsedate_to_datetime(value) - now).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None
    return max(1, delay) if delay <= 60 else None


def get(url, *, is_cap=False, high_water=False, socket_timeout=10, max_backoff=60,
        max_bytes=MAX_BYTES, deadline=None, cwa=False):
    feeds = {ACTIVE, HIGH_WATER_ARCHIVE} if high_water else {ACTIVE, ARCHIVE, TAIPEI}
    if cwa:
        from ncdr_cwa_relay import cap_url as cwa_cap_url
        permitted = is_cap and cwa_cap_url(url)
    else:
        permitted = cap_url(url, high_water=high_water) if is_cap else url in feeds
    if not permitted:
        raise ValueError("unexpected source URL")
    limit = min(max_bytes, MAX_BYTES)
    if limit <= 0:
        raise ValueError("invalid payload limit")

    def backoff(delay):
        if deadline is not None and time.monotonic() + delay >= deadline:
            raise TimeoutError("CAP retry outside deadline")
        time.sleep(delay)

    for attempt in range(2):
        timeout = socket_timeout
        if deadline is not None:
            timeout = min(timeout, deadline - time.monotonic())
            if timeout <= 0:
                raise TimeoutError("CAP deadline exceeded")
        try:
            with build_opener(NoRedirects()).open(Request(url, headers={
                    "User-Agent": "Weather NCDR qualification / c933103/weather",
                    "Accept": "application/atom+xml,application/cap+xml,application/xml,text/xml",
            }), timeout=timeout) as response:
                mime = response.headers.get_content_type()
                allowed = {"application/xml", "text/xml",
                           "application/cap+xml" if is_cap else "application/atom+xml"}
                if response.status != 200 or mime not in allowed:
                    raise ValueError(f"unexpected HTTP status or XML MIME: {response.status} {mime}")
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("payload too large")
                # A CAP publication time does not prove when the current
                # Atom index was last refreshed. Retain only bounded public
                # HTTP cache/timestamp metadata, never cookies or other headers.
                metadata = {"mime": mime, "fetched_utc": datetime.now(timezone.utc).isoformat()}
                for header, key in (("Date", "http_date_utc"), ("Last-Modified", "http_last_modified_utc")):
                    try:
                        stamp = parsedate_to_datetime(response.headers.get(header, ""))
                        if stamp.utcoffset() is not None:
                            metadata[key] = stamp.astimezone(timezone.utc).isoformat()
                    except (ValueError, TypeError, OverflowError):
                        pass
                age = response.headers.get("Age", "")
                if re.fullmatch(r"[0-9]{1,10}", age):
                    metadata["http_age_seconds"] = int(age)
                return data, metadata
        except HTTPError as error:
            with error:
                delay = retry_delay(error.headers.get("Retry-After"), datetime.now(timezone.utc))
                if error.code not in {429, 503} or attempt or delay is None or delay > max_backoff:
                    raise RuntimeError(f"NCDR HTTP {error.code}: {url}") from None
                print(f"NCDR HTTP {error.code} for {url}; retrying once after {delay}s", flush=True)
            backoff(delay)
        except (URLError, TimeoutError) as error:
            if attempt:
                raise RuntimeError(f"NCDR transport failure: {url}") from error
            backoff(1)


def main():
    feeds, messages = {}, []
    for label, url in [("active", ACTIVE), ("flood_archive", ARCHIVE), ("taipei_archive", TAIPEI)]:
        data, transport = get(url)
        feeds[label] = {**transport, **parse_atom(data, clock(transport["fetched_utc"]))}
    # Fixed historical positives and lifecycle examples are independent of
    # whether there are active warnings when the qualification runs.
    for path in FIXED:
        url = f"{ROOT}/Capstorage/WRA/{path}"
        data, _ = get(url, is_cap=True)
        messages.append(parse_cap(data, url))
    positives = {r["geocode"] for m in messages for r in m["rows"]}
    if positives != {"6300600", "6300800"} or [m["type"] for m in messages] != ["Alert", "Alert", "Update", "Cancel"]:
        raise ValueError("historical positives or lifecycle examples did not verify")
    active_urls = list(feeds["active"]["wra_urls"].values())
    # Bounded qualification, not a complete active-alert collection service.
    def fetch_cap(url):
        data, _ = get(url, is_cap=True)
        return parse_cap(data, url)
    sampled_urls = active_urls[:12] if feeds["active"]["fresh"] else []
    with ThreadPoolExecutor(max_workers=4) as pool:
        active_messages = list(pool.map(fetch_cap, sampled_urls))
    complete_sample = len(sampled_urls) == len(active_urls) and feeds["active"]["fresh"]
    live = taipei_flood_assessment(active_messages, datetime.now(timezone.utc),
                                   complete_sample=complete_sample)
    # A quiet feed doesn't complete live positive qualification.
    result = {"feeds": {k: {**v, "wra_urls": list(v["wra_urls"].values())}
                        for k, v in feeds.items()},
              "verified_historical_taipei_geocodes": sorted(positives),
              "historical_cancel_links_to_update": messages[-2]["key"] in messages[-1]["refs"],
              "active_wra_cap_link_count": len(active_urls),
              "active_wra_cap_validated_count": len(active_messages),
              "active_feed_qualification": live["state"],
              "active_taipei_warned_district_codes": sorted({row["geocode"] for row in live["rows"]}),
              "active_taipei_district_conflict_count": len(live["district_conflicts"]),
              "status": "runner_evidence_only", "forecast_reporting_enabled": False}
    if not result["historical_cancel_links_to_update"]:
        raise ValueError("historical cancellation reference changed")
    print(json.dumps(result, ensure_ascii=False, indent=2))


def qualify_high_water():
    """Check real published warnings, not gauge observations or production coverage."""
    feeds = {}
    for label, url in (("active", ACTIVE), ("high_water_archive", HIGH_WATER_ARCHIVE)):
        data, transport = get(url, high_water=True)
        summary = parse_atom(data, clock(transport["fetched_utc"]), high_water=True)
        feeds[label] = {**transport, **summary}

    def fetch_cap(url):
        payload, _ = get(url, is_cap=True, high_water=True)
        return parse_cap(payload, url, high_water=True)

    fixed_urls = [f"{ROOT}/Capstorage/WRA/2026/highWater/{key}.cap" for key in HIGH_WATER_FIXED]
    alert, cancel, other = map(fetch_cap, fixed_urls)
    before = taipei_as_of([cancel, other, alert], clock("2026-10-23T22:28:59+08:00"))
    after = taipei_as_of([cancel, other, alert], clock("2026-10-23T22:29:00+08:00"))
    if ([m["type"] for m in (alert, cancel, other)] != ["Alert", "Cancel", "Alert"] or
            alert["key"] not in cancel["refs"] or other["rows"] or len(before) != 1 or after or
            before[0]["geocode"] != "6300600" or before[0]["level"] != "三級警戒" or
            before[0]["expires"] - before[0]["effective"] != timedelta(hours=3)):
        raise ValueError("historical high-water jurisdiction or lifecycle did not verify")

    live = feeds["active"]
    active_urls = list(live["wra_urls"].values())
    sampled = active_urls[:4] if live["fresh"] else []
    validated = list(map(fetch_cap, sampled))
    current_rows = taipei_as_of(validated, datetime.now(timezone.utc))
    print(json.dumps({
        "rule": "issuer CAP highWater, never station gauge or urban Flood",
        "historical_taipei_level": before[0]["level"],
        "historical_cancellation_verified": True,
        "historical_outside_taipei_excluded": True,
        "feeds": feeds,
        "active_sample_validated": len(validated),
        "active_sample_taipei_districts": sorted({row["geocode"] for row in current_rows}),
        "qualification": "evidence_only_not_live_coverage",
        "forecast_reporting_enabled": False,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--high-water", action="store_true", help="qualify the separate river CAP source")
    args = parser.parse_args()
    (qualify_high_water if args.high_water else main)()
