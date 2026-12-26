"""Positive-only CWA CAP product qualification, not a complete warning inventory."""
from datetime import timedelta, timezone
from urllib.parse import urlsplit
import re
from xml.etree.ElementTree import ParseError
from qualify_ncdr_wra import ACTIVE, ATOM, CAP, EVENT, HOST, TAIPEI_DISTRICT_CODES, clock, xml, named

SOURCE_KEY = "ncdr/cwa_weather_active_relay"
SENDER = "weather@cwa.gov.tw"
PRODUCTS = {
    ("coldSurge", "cold-surge"): ("coldSurge", "低溫特報", {
        "低溫黃色燈號": "黃色", "低溫橙色燈號1": "橙色",
        "低溫橙色燈號2": "橙色", "低溫紅色燈號": "紅色"}),
    ("Weather_warnings_WIND", "strong-wind"): ("strongWind", "陸上強風特報", {
        "強風黃色燈號": "黃色", "強風橙色燈號": "橙色", "強風紅色燈號": "紅色"}),
    ("Weather_warnings_RAIN", "extremely-rain"): ("rainfall", None, {
        "大雨": "黃色", "豪雨": "橙色", "大豪雨": "紅色", "超大豪雨": "紅色"})
}
# See NCDR publisher CAP specs CapDocument_CS.pdf, CapDocument_SW.pdf, CapDocument_RA.pdf.
# Only independently witnessed URL families are admitted; other hazards remain unassessed.
PATH = re.compile(r"/Capstorage/CWA/(\d{4})/([^/]+)/fifows_([a-z-]+)_(\d{12})\.cap")
MAX_BYTES = 100_000
MAX_CAPS = 6
DISTRICT = {v: k for k, v in TAIPEI_DISTRICT_CODES.items()}
ATOM_CAP = "{urn:oasis:names:tc:emergency:cap:1.1}"


def cap_url(url):
    p = urlsplit(url)
    match = PATH.fullmatch(p.path)
    if (p.scheme != "https" or p.netloc != HOST or p.query or p.fragment
            or not match or (match[2], match[3]) not in PRODUCTS
            or match[1] != match[4][:4]):
        return None
    return match


def index(feed, fetched):
    root = xml(feed, ATOM + "feed")
    updated = clock(root.findtext(ATOM + "updated", ""))
    if not -timedelta(minutes=5) <= fetched - updated <= timedelta(hours=1):
        raise ValueError("CWA active feed freshness outside window")
    urls = {link.get("href", "") for entry in root.findall(ATOM + "entry")
            for link in entry.findall(ATOM + "link")
            if link.get("rel") == "alternate" and cap_url(link.get("href", ""))}
    if len(urls) > MAX_CAPS:
        raise ValueError("CWA active CAP limit exceeded")
    return updated, urls


def unique_parameters(node, tag):
    pairs = named(node, tag)
    values = dict(pairs)
    if len(pairs) != len(values):
        raise ValueError("duplicate CWA CAP parameter")
    return values


def parse_cap(data, url):
    m = cap_url(url)
    if not m or len(data) > MAX_BYTES:
        raise ValueError("unexpected CWA CAP URL or size")
    event, title, levels = PRODUCTS[(m[2], m[3])]
    root = xml(data, CAP + "alert")
    def field(k):
        return root.findtext(CAP + k, "").strip()
    ident = field("identifier")
    # Identifier suffix is a sequence number, not host-assigned time.
    if (not re.fullmatch(rf"CWA-Weather_{re.escape(m[3])}_{m[4]}\d{{3}}", ident)
            or field("sender") != SENDER or field("status") != "Actual"
            or field("scope") != "Public"):
        raise ValueError("CWA CAP identity or publication status")
    sent, mode = clock(field("sent")), field("msgType")
    if mode not in {"Alert", "Update", "Cancel"}:
        raise ValueError("CWA CAP message type")
    refs = set()
    for ref in field("references").split():
        sender, ref_id, issued = ref.split(",", 2)
        issued = clock(issued)
        if (sender != SENDER or not re.fullmatch(
                rf"CWA-Weather_{re.escape(m[3])}_\d{{15}}", ref_id) or issued >= sent):
            raise ValueError("CWA CAP lifecycle reference")
        refs.add((ref_id, issued))
    if mode in {"Update", "Cancel"} and not refs:
        raise ValueError("CWA CAP update/cancel missing reference")
    rows, recognized = [], False
    for inf in root.findall(CAP + "info"):
        if inf.findtext(CAP + "language") != "zh-TW":
            continue
        if (EVENT, event) not in named(inf, "eventCode"):
            raise ValueError("CWA CAP event code does not match URL")
        recognized = True
        if mode == "Cancel":
            continue
        start, end = (clock(inf.findtext(CAP + k, "")) for k in ("effective", "expires"))
        p = unique_parameters(inf, "parameter")
        # The rain profile documents capital S, while witnessed messages
        # use lower-case. Both are equivalent only if not contradictory.
        if "Severity_level" in p:
            if "severity_level" in p and p["severity_level"] != p["Severity_level"]:
                raise ValueError("conflicting CWA severity parameter")
            p["severity_level"] = p["Severity_level"]
        level, color, label = (p.get(k) for k in ("severity_level", "alert_color", "alert_title"))
        if (end <= start or level not in levels or levels[level] != color
                or not label or (title and title != label)
                or (event == "rainfall" and label != ("大雨特報" if level == "大雨" else "豪雨特報"))
                or (p.get("website_color") is not None and p["website_color"] != {"黃色":"255,255,0","橙色":"255,128,0","紅色":"255,0,0"}.get(color))):
            raise ValueError("CWA CAP level, color, title or validity conflict")
        for area in inf.findall(CAP + "area"):
            caption = area.findtext(CAP + "areaDesc", "").strip().replace("台", "臺")
            codes = {v for k, v in named(area, "geocode") if k == "Taiwan_Geocode_103"}
            name = caption.removeprefix("臺北市")
            expected = TAIPEI_DISTRICT_CODES.get(name)
            if caption.startswith("臺北市") or codes & DISTRICT.keys():
                if not caption.startswith("臺北市") or not expected or codes != {expected}:
                    raise ValueError("CWA CAP Taipei geocode/caption conflict")
                rows.append(dict(name=label + "：" + level, event=event, level=level,
                                 color=color, district=name, geocode=expected,
                                 start=start, end=end, source_url=url, issued=sent,
                                 criteria=p.get("alert_criteria")))
    if not recognized and mode != "Cancel":
        raise ValueError("missing CWA CAP event")
    return dict(key=(ident, sent), event=event, mode=mode, refs=refs, rows=rows)


def assess(feed, caps, fetched, now, *, errors=None):
    """Require a complete set *within* each product; independent positives survive."""
    updated, expected = index(feed, fetched)
    partial = errors is not None
    errors = {} if errors is None else errors
    if (not isinstance(errors, dict) or set(caps) & set(errors) or
            set(caps) | set(errors) != expected or not fetched <= now
            or now - updated > timedelta(hours=1)):
        raise ValueError("incomplete, expired or time-inconsistent CWA sample")
    root = xml(feed, ATOM + "feed")
    entries = {}
    for entry in root.findall(ATOM+"entry"):
        for link in entry.findall(ATOM+"link"):
            url = link.get("href","")
            if link.get("rel")!="alternate" or url not in expected:
                continue
            record=(entry.findtext(ATOM+"id"),entry.findtext(ATOM+"updated"),
                    entry.findtext(ATOM+"author/"+ATOM+"name"),
                    entry.findtext(ATOM_CAP+"status"),entry.findtext(ATOM_CAP+"msgType"))
            entries.setdefault(url, set()).add(record)
    groups, states = [], {}
    for event in sorted({v[0] for v in PRODUCTS.values()}):
        urls = sorted(u for u in expected if PRODUCTS[(cap_url(u)[2], cap_url(u)[3])][0] == event)
        if not urls:
            states[event] = "unassessed"
            continue
        if any(url in errors for url in urls):
            states[event] = "unqualified"
            continue
        try:
            messages=[]
            for u in urls:
                m=parse_cap(caps[u],u)
                if len(entries[u]) != 1:
                    raise ValueError("conflicting CWA Atom entry identity")
                ident, issued, author, status, mode=next(iter(entries[u]))
                if ((ident,clock(issued))!=m["key"] or author!="中央氣象署"
                        or status!="Actual" or mode!=m["mode"]):
                    raise ValueError("CWA Atom identity does not match CAP")
                messages.append(m)
            warnings = _assess_product(messages, now)
            states[event] = "positive_only" if warnings else "unassessed"
            groups.extend(warnings)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, ParseError):
            if not partial:
                raise
            states[event] = "unqualified"
    return {"state":"positive_only" if groups else "unassessed", "warnings":groups,
            "coverage":"not_complete", "product_states":states, "feed_updated":updated.isoformat()}


def _assess_product(messages, now):
    if any(m["key"][1] > now for m in messages):
        raise ValueError("future CAP publication")
    retired = set().union(*(m["refs"] for m in messages)) if messages else set()
    active = [m for m in messages if m["key"] not in retired and m["mode"] != "Cancel"]
    rows = {}
    for m in active:
        for r in m["rows"]:
            if not r["start"] <= now < r["end"]:
                continue
            key = (r["event"], r["district"])
            if key in rows and rows[key] != r:
                raise ValueError("conflicting CWA district/event claims")
            rows[key] = r
    groups = {}
    for row in rows.values():
        key = tuple(row[x] for x in ("event", "level", "source_url", "start", "end"))
        if key not in groups:
            groups[key] = {k: row[k] for k in ("name", "event", "level", "color", "source_url", "criteria")}
            groups[key].update(issued_at_utc=row["issued"].astimezone(timezone.utc).isoformat(),
                               effective_utc=row["start"].astimezone(timezone.utc).isoformat(), valid_to_utc=row["end"].astimezone(timezone.utc).isoformat(),
                               source=SOURCE_KEY, applies_taipei=True, affected_subareas=[], district_codes=[])
        groups[key]["affected_subareas"].append(row["district"])
        groups[key]["district_codes"].append(row["geocode"])
    return [{**row,"valid_at_utc":now.astimezone(timezone.utc).isoformat()} for row in groups.values()]


def review_source(source, now, collection_as_of=None):
    if not isinstance(source, dict) or source.get("ok") is not True or source.get("url") != ACTIVE:
        return {"state":"unassessed", "warnings":[], "coverage":"not_complete"}
    try:
        fetched = clock(source["fetched_at_utc"])
        start = collection_as_of or now
        if not -timedelta(minutes=5) <= fetched - start <= timedelta(hours=2):
            raise ValueError("CWA relay outside collection window")
        data = source["response"]
        feed = data["feed_xml"].encode("utf-8")
        if len(feed) > 500_000:
            raise ValueError("oversized CWA feed")
        caps = {k:v.encode("utf-8") for k,v in data["caps"].items()}
        times = data.get("cap_fetched_utc", {})
        errors = dict(data.get("cap_errors", {}))
        if set(times) != set(caps) or set(errors) & set(caps):
            raise ValueError("incomplete CWA capture receipts")
        review = max(fetched, now)
        for url, value in times.items():
            try:
                stamp = clock(value)
                if not fetched <= stamp <= start + timedelta(hours=2):
                    raise ValueError("CWA CAP capture outside collection window")
                if parse_cap(caps[url], url)["key"][1] > stamp:
                    raise ValueError("CWA CAP published after capture")
                review = max(review, stamp)
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError, ParseError):
                errors[url] = "unqualified capture or payload"
                caps.pop(url)
        return assess(feed, caps, fetched, review, errors=errors)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, ParseError):
        return {"state":"unassessed", "warnings":[], "coverage":"not_complete"}
