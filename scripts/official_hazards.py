"""Normalize official warnings at GitHub collection time, without inferring safety.

Each provider keeps its native area, level, issuance and valid times.  A
downloaded page is not an active warning until it is parsed and its exact
municipality applicability and validity have been checked.
"""
import ast
import datetime as dt
import re
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
TPE = ZoneInfo("Asia/Taipei")
CWA_MUNICIPAL_NS = "urn:cwa:gov:tw:cwacommon:0.1"
CWA_PUBLIC_MUNICIPAL_SOURCE = "cwa/official_warning_bucket"
CWA_PUBLIC_MUNICIPAL_MAX_AGE_HOURS = 6
JMA_AREAS = {"tokyo_minato": ("tokyo", "1310300"),
             "takamatsu": ("kagawa", "3720100")}
# Codes below are verified against the current municipal warning XML.
# Unmapped R8 codes are retained as codes, never given a guessed level.
JMA_NAMES = {"14": "雷注意報", "15": "強風注意報", "16": "波浪注意報"}

TAIWAN_AREAS = ("臺北市", "新北市", "基隆市", "桃園市", "新竹市", "新竹縣",
                "苗栗縣", "臺中市", "彰化縣", "南投縣", "雲林縣",
                "嘉義市", "嘉義縣", "臺南市", "高雄市", "屏東縣",
                "宜蘭縣", "花蓮縣", "臺東縣", "澎湖縣", "金門縣", "連江縣")


def _time(value, zone=UTC):
    if not value:
        return None
    try:
        x = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        try:
            x = dt.datetime.strptime(str(value), "%Y/%m/%d %H:%M")
        except ValueError:
            try:
                x = dt.datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return None
    return (x.replace(tzinfo=zone) if x.tzinfo is None else x).astimezone(UTC)


def _instant(source):
    return _time(source.get("issued_at_utc") or source.get("fetched_at_utc"))


def _source_ok(s):
    return isinstance(s, dict) and s.get("ok") is True and (
        (s.get("freshness") or {}).get("status") != "stale")


def _jma_item(kind):
    status = kind.findtext("./{*}Status") or ""
    code = kind.findtext("./{*}Code") or ""
    return {"code": code, "name": kind.findtext("./{*}Name") or JMA_NAMES.get(code, code),
            "status": status}


def parse_jma_xml(source, code, as_of):
    """Exact municipality, never the prefecture's 'FullStatus: 一部'."""
    result = {"status": "missing", "source": "jma_xml", "active": [],
              "cancelled": [], "issued_at_utc": None}
    if not isinstance(source, dict) or not source.get("ok") or not isinstance(source.get("response"), str):
        return result
    try:
        root = ET.fromstring(source["response"])
    except ET.ParseError:
        return {**result, "status": "invalid", "reason": "invalid XML"}
    head = root.find(".//{*}Head")
    issued = _time(head.findtext("./{*}ReportDateTime") if head is not None else None)
    if issued is None:
        return {**result, "status": "invalid", "reason": "no issue time"}
    result["issued_at_utc"] = issued.isoformat()
    if issued > as_of + dt.timedelta(minutes=5):
        return {**result, "status": "invalid", "reason": "future-dated warning issue"}
    # JMA warnings are event-driven. A live endpoint's older issue time
    # does NOT automatically cancel an active warning: retain its exact
    # municipality statuses, but require newer R8 corroboration when old.
    old_issuance = as_of - issued > dt.timedelta(hours=12)
    if head is not None and head.findtext("./{*}InfoType") in ("取消", "取消し"):
        return {**result, "status": "caution", "reason": "report cancellation; need latest full state"}
    items = [item for item in root.findall(".//{*}Item")
             if item.findtext("./{*}Area/{*}Code") == code]
    if not items:
        return {**result, "status": "unassessed",
                "reason": "municipal area absent; parent-region alerts do not apply automatically"}
    for item in items:
        for kind in item.findall("./{*}Kind"):
            entry = _jma_item(kind)
            if entry["status"] in ("解除", "無効", "取消"):
                result["cancelled"].append(entry)
            elif entry["name"] and entry["status"] not in ("発表警報・注意報はなし",):
                result["active"].append(entry)
    result["status"] = "caution" if old_issuance else "ready"
    if old_issuance:
        result["reason"] = "old event issuance; downloaded now but corroboration with recent R8 state required"
    result["area_code"] = code
    return result


def parse_jma_json(source, code, as_of):
    """R8 JSON holds the latest report of EACH warning phenomenon.

    Do not choose the newest report across the whole array: an earlier
    wave warning can still be active after a later wind report.  For the
    same warning code choose its most recent status, including releases.
    """
    result = {"status": "missing", "source": "jma_json",
              "active": [], "cancelled": [], "issued_at_utc": None}
    if not isinstance(source, dict) or not source.get("ok") or not isinstance(source.get("response"), list):
        return result
    latest_by_code = {}
    report_times = []
    for report in source["response"]:
        if not isinstance(report, dict):
            continue
        stamp = _time(report.get("reportDatetime"))
        if stamp is None:
            continue
        for item in (report.get("warning") or {}).get("class20Items", []):
            if item.get("areaCode") != code:
                continue
            report_times.append(stamp)
            for kind in item.get("kinds", []):
                warning_code = str(kind.get("code") or "")
                if not warning_code or kind.get("status") == "発表警報・注意報はなし":
                    continue
                old = latest_by_code.get(warning_code)
                if old is None or stamp >= old[0]:
                    latest_by_code[warning_code] = (stamp, kind)
    if not report_times:
        return {**result, "status": "unassessed", "reason": "exact municipality absent"}
    issued = max(report_times)
    result["issued_at_utc"] = issued.isoformat()
    if issued > as_of + dt.timedelta(minutes=5):
        return {**result, "status": "invalid", "reason": "future-dated JMA issue"}
    # A product array may retain many old observations and cancellations:
    # don't interpret that as a newly issued all-clear statement.
    for when, kind in latest_by_code.values():
        entry = {"code": str(kind.get("code")), "name": JMA_NAMES.get(str(kind.get("code")),
                  str(kind.get("code"))), "status": kind.get("status")}
        if when > as_of + dt.timedelta(minutes=5):
            continue
        entry["issue_at_utc"] = when.isoformat()
        entry["old_issuance"] = as_of - when > dt.timedelta(hours=12)
        if entry["status"] in ("解除", "無効", "取消"):
            result["cancelled"].append(entry)
        elif entry["status"] in ("発表", "継続"):
            result["active"].append(entry)
    result["area_code"] = code
    result["status"] = "caution"
    result["reason"] = (
        "R8 JSON is per-phenomenon latest history, not a current full municipal "
        "snapshot; issue times can be old for ongoing event-driven warnings")
    return result


def _js_value(text, var):
    """Parse a bounded JS object/array literal as data, never execute JS."""
    if not isinstance(text, str) or len(text) > 1_000_000:
        return None
    hit = re.search(r"\bvar\s+" + re.escape(var) + r"\s*=\s*", text)
    if not hit:
        return None
    start = hit.end()
    if start >= len(text) or text[start] not in "[{":
        return None
    opening, closing = text[start], ("]" if text[start] == "[" else "}")
    depth, quote, escaped = 0, None, False
    for j in range(start, len(text)):
        ch = text[j]
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == opening:
            depth += 1
        elif ch == closing:
            depth -= 1
            if depth == 0:
                try:
                    return ast.literal_eval(text[start:j + 1])
                except (SyntaxError, ValueError, MemoryError, RecursionError):
                    return None
    return None


def _canonical_area(text):
    return (text or "").replace("台", "臺")


def _cwa_regions(warn):
    body = _canonical_area(warn.get("content_web") or "")
    if "特報區域" not in body:
        return None
    area_text = body.split("特報區域", 1)[1].split("三、", 1)[0]
    return [area for area in TAIWAN_AREAS if area in area_text]


def parse_cwa_js(source, as_of, window_end):
    """Read only currently listed warning IDs and explicitly listed areas."""
    out = {"status": "missing", "source": "cwa/warnings", "warnings": []}
    if not _source_ok(source):
        return out
    text = source.get("response")
    ids, data = _js_value(text, "WarnAll"), _js_value(text, "WarnContent")
    if not isinstance(ids, list) or not isinstance(data, dict):
        return {**out, "status": "invalid", "reason": "CWA warning JS not parseable"}
    # FIFOWS is the website's display group, not a warning record.  Its
    # members appear separately as Wxx IDs in both WarnAll and WarnContent.
    ids = [key for key in ids if key != "FIFOWS"]
    partial = False
    for key in ids:
        rec = data.get(key) or {}
        zh = rec.get("C") or {}
        if not zh:
            partial = True
            continue
        issue = _time(zh.get("issued"), TPE)
        expiry = _time(zh.get("validto"), TPE)
        areas = _cwa_regions(zh)
        if issue is None or expiry is None or areas is None:
            partial = True
        if expiry is not None and expiry <= as_of:
            continue
        if issue is not None and issue > window_end:
            continue
        out["warnings"].append({
            "id": str(key), "name": zh.get("title"), "issued_at_utc": issue.isoformat() if issue else None,
            "valid_to_utc": expiry.isoformat() if expiry else None,
            "areas": areas, "area_verified": areas is not None,
            "applies_taipei": ("臺北市" in areas) if areas is not None else None})
    out["status"] = "caution" if partial else "ready"
    if partial:
        out["reason"] = "some active warnings have missing issue, expiry or exact area"
    return out


def _parse_cwa_warning_xml(root, out, as_of, window_end):
    """Read the municipality rows in CWA W-C0033-001 §2.1, not nested subareas as cities."""
    ns = {"c": CWA_MUNICIPAL_NS}
    def val(node, path):
        return (node.findtext(path, default="", namespaces=ns) or "").strip()

    issued = _time(val(root, "c:sent"), TPE)
    if (val(root, "c:status") != "Actual" or val(root, "c:scope") != "Public" or
            val(root, "c:msgType") not in {"Alert", "Update"} or
            issued is None or issued > as_of):
        return {**out, "status": "unassessed", "reason": "CWA message is not a current public Alert/Update"}
    out["issued_at_utc"] = issued.isoformat()
    rows = root.findall("c:dataset/c:location", ns)
    if not rows:
        return {**out, "status": "unassessed", "reason": "no confirmed municipal coverage in CWA message"}
    partial, count = False, 0
    for city in rows:
        name = _canonical_area(val(city, "c:locationName"))
        for event in city.findall("c:hazardConditions/c:hazards", ns):
            count += 1
            title = val(event, "c:info/c:phenomena")
            level = val(event, "c:info/c:significance")
            start = _time(val(event, "c:validTime/c:startTime"), TPE)
            end = _time(val(event, "c:validTime/c:endTime"), TPE)
            geocode = val(city, "c:geocode")
            if (name not in TAIWAN_AREAS or (geocode == "63") != (name == "臺北市") or
                    not title or not level or not start or not end or end <= start):
                partial = True
                continue
            if end <= as_of or start >= window_end:
                continue
            subareas = list(dict.fromkeys(
                text for loc in event.findall("c:hazard/c:info/c:affectedAreas/c:location", ns)
                if (text := val(loc, "c:locationName"))))
            out["warnings"].append({
                "name": title, "level": level, "issued_at_utc": issued.isoformat(),
                "valid_from_utc": start.isoformat(), "valid_to_utc": end.isoformat(),
                "areas": [name], "affected_subareas": subareas, "geocode": geocode or None,
                "area_verified": True, "applies_taipei": name == "臺北市"})
    if not count:
        return {**out, "status": "unassessed", "reason": "no municipal warning records in CWA message"}
    out["status"] = "caution" if partial else "ready"
    if partial:
        out["reason"] = "some CWA records have invalid municipality, warning type or validity"
    return out


def parse_cwa_api(source, as_of, window_end):
    """Prefer the CWA municipality-specific W-C0033-001 source when present."""
    out = {"status": "missing", "source": "cwa/official_warning_api", "warnings": []}
    if not _source_ok(source):
        return out
    body = source.get("response")
    areas = []
    if isinstance(body, str) and body.lstrip().startswith("<"):
        try:
            tree = ET.fromstring(body)
            if tree.tag == f"{{{CWA_MUNICIPAL_NS}}}cwaopendata":
                return _parse_cwa_warning_xml(tree, out, as_of, window_end)
            for loc in tree.findall(".//{*}location"):
                area = loc.findtext("./{*}locationName")
                if area:
                    areas.append({"area": area, "name": loc.findtext("./{*}phenomena"),
                                  "level": loc.findtext("./{*}significance"),
                                  "start": loc.findtext("./{*}startTime"),
                                  "end": loc.findtext("./{*}endTime")})
        except ET.ParseError:
            return {**out, "status": "invalid", "reason": "invalid CWA XML"}
    elif isinstance(body, dict):
        records = body.get("records") or {}
        locations = records.get("location") or records.get("locations") or []
        if isinstance(locations, list):
            for loc in locations:
                if isinstance(loc, dict) and loc.get("locationName"):
                    areas.append({"area": loc["locationName"], "name": loc.get("phenomena"),
                                  "level": loc.get("significance"),
                                  "start": loc.get("startTime"), "end": loc.get("endTime")})
    else:
        return {**out, "status": "invalid", "reason": "unknown CWA response"}
    if not areas:
        return {**out, "status": "unassessed", "reason": "no municipal warning records parsed"}
    for area in areas:
        start, end = _time(area["start"], TPE), _time(area["end"], TPE)
        if not start or not end:
            return {**out, "status": "caution", "reason": "CWA warning validity unparsed"}
        if end > as_of and start < window_end:
            out["warnings"].append({
                "name": area["name"], "level": area["level"],
                "issued_at_utc": start.isoformat(), "valid_to_utc": end.isoformat(),
                "areas": [_canonical_area(area["area"])], "area_verified": True,
                "applies_taipei": _canonical_area(area["area"]) == "臺北市"})
    out["status"] = "ready"
    return out


def parse_wra_kml(source, kind):
    """WRA active-event KML, never the index KML or unchecked GloFAS grids."""
    out = {"status": "missing", "kind": kind, "warnings": [], "taipei_applicability": None}
    if not _source_ok(source) or not isinstance(source.get("response"), str):
        return out
    try:
        tree = ET.fromstring(source["response"])
    except ET.ParseError:
        return {**out, "status": "invalid", "reason": "invalid KML"}
    folders = [t.strip() for x in tree.findall(".//{*}Folder")
               if (t := (x.findtext("./{*}name") or "").strip())]
    placemarks = tree.findall(".//{*}Placemark")
    no_mark = ("目前無淹水警示" if kind == "urban_inundation" else
               "目前無水位警示")
    if not placemarks and any(no_mark in name or
                              (kind == "river_level" and "目前無河川水位警戒" in name)
                              for name in folders):
        # The provider's empty template carries no snapshot issue time.
        # HTTP response time only proves retrieval, not warning coverage.
        return {**out, "status": "unassessed",
                "reason": "WRA no-warning template has no producer snapshot time"}
    if not placemarks:
        return {**out, "status": "unassessed", "reason": "no recognized no-alert marker or alerts"}
    observations = []
    for mark in placemarks:
        name = mark.findtext("./{*}name") or ""
        detail = " ".join([name, mark.findtext("./{*}description") or ""] +
                          [x.text or "" for x in mark.findall(".//{*}SimpleData")])
        level = re.search(r"(?:淹水|河川水位|水位)?[第]?([一二三123])級(?:警戒|警示)", detail)
        observations.append({
            "name": name, "level": level.group(1) if level else None,
            "detail": detail[:500], "mentions_taipei": "臺北市" in _canonical_area(detail)})
    # Text in a Placemark does not establish the producer's issue time,
    # validity window, or effective warning area. Keep it for inspection;
    # never let it enter the active warnings or displace a qualified CAP.
    return {**out, "status": "unassessed", "unverified_observations": observations,
            "reason": "WRA placemark does not establish current scoped warning validity"}


def _supplement_partial_cwa(cwa, fallback, now):
    """Keep qualified XML and add only scoped, timed, distinct JS coverage."""
    if fallback["status"] not in ("ready", "caution"):
        return cwa

    def label(item):
        return re.sub(r"[\s　]+", "", item.get("name") or "").removesuffix("特報")

    additional = []
    for warning in fallback["warnings"]:
        issued = _time(warning.get("issued_at_utc"))
        expiry = _time(warning.get("valid_to_utc"))
        if (not warning.get("area_verified") or not warning.get("areas") or not label(warning) or
                issued is None or expiry is None or not issued <= now < expiry):
            continue
        # Use the expiry to identify the same event when the two products call its
        # issuance/validity start different things. A new expiry is not assumed
        # to be equivalent. Preserve XML scope/details wherever both agree.
        overlap = {area for primary in cwa["warnings"]
                   if label(primary) == label(warning)
                   and _time(primary.get("valid_to_utc")) == expiry
                   for area in primary.get("areas") or []}
        areas = [area for area in warning["areas"] if area not in overlap]
        if areas:
            additional.append({**warning, "areas": areas, "applies_taipei": "臺北市" in areas,
                               "source": fallback["source"]})
    if not additional:
        return cwa
    return {**cwa, "warnings": [*cwa["warnings"], *additional],
            "supplemental_source": fallback["source"]}


def _supplement_public_municipal_cwa(cwa, web, source, now, end):
    """Recover confirmed Taipei positives, not coverage or cancellations, from the public mirror."""
    # The unsigned route is documented as an XML file, not an alternate JSON schema.
    if not _source_ok(source) or not isinstance(source.get("response"), str):
        return cwa
    mirror = parse_cwa_api(source, now, end)
    issue = _time(mirror.get("issued_at_utc"))
    # A lagged mirror must not resurface an advisory that was already cancelled.
    if not issue or not dt.timedelta(0) <= now - issue <= dt.timedelta(hours=CWA_PUBLIC_MUNICIPAL_MAX_AGE_HOURS):
        return cwa

    def key(item):
        name = re.sub(r"[\s　]+", "", item.get("name") or "").removesuffix("特報")
        return name, _time(item.get("valid_to_utc"))

    website_read = web["status"] in ("ready", "caution")
    covered = {key(item) for item in cwa["warnings"] if item.get("applies_taipei") is True}
    additions, seen_records = [], set()
    for item in mirror["warnings"]:
        tag = key(item)
        start = _time(item.get("valid_from_utc"))
        if (item.get("applies_taipei") is not True or tag in covered or
                not tag[0] or not tag[1] or not start or not start <= now < tag[1]):
            continue
        # When the web source is usable, only resolve the area of the same
        # still-listed event. An explicit area or a newer update takes precedence.
        if website_read:
            candidates = [seen for seen in web["warnings"] if key(seen) == tag]
            if not candidates or any(
                seen.get("area_verified") or not (when := _time(seen.get("issued_at_utc"))) or when > issue
                for seen in candidates
            ):
                continue
        record = tag, start, item.get("level"), tuple(item.get("affected_subareas", []))
        if record not in seen_records:
            additions.append({**item, "source": CWA_PUBLIC_MUNICIPAL_SOURCE})
            seen_records.add(record)
    if not additions:
        return cwa
    return {**cwa, "status": "caution", "reason": "public CWA mirror supplied verified Taipei alerts; complete coverage not established",
            "supplemental_sources": list(dict.fromkeys([*cwa.get("supplemental_sources", []),
                                                       CWA_PUBLIC_MUNICIPAL_SOURCE])),
            "warnings": [*cwa["warnings"], *additions]}


HKO_WARNING_SUMMARY = "hko/warning_summary"
HKO_WARNING_DETAIL = "hko/warnings"
# Use capture time, not issueTime, for the age of an event-driven snapshot.
# The collector takes its batch clock before sending requests.
HKO_SNAPSHOT_SKEW = dt.timedelta(minutes=5)
HKO_ACTIVE_ACTIONS = frozenset(("ISSUE", "REISSUE", "EXTEND", "UPDATE"))
HKO_SIMPLE_CODES = frozenset(("WFROST", "WHOT", "WCOLD", "WMSGNL", "WFNTSA",
                              "WL", "WTMW", "WTS"))
HKO_SUBTYPES = {
    "WFIRE": {"WFIREY": "Yellow Fire Danger Warning", "WFIRER": "Red Fire Danger Warning"},
    "WRAIN": {"WRAINA": "Amber Rainstorm Warning Signal", "WRAINR": "Red Rainstorm Warning Signal",
              "WRAINB": "Black Rainstorm Warning Signal"},
    "WTCSGNL": {"TC1": "Standby Signal No. 1", "TC3": "Strong Wind Signal No. 3",
                "TC8NE": "No. 8 Northeast Gale or Storm Signal",
                "TC8SE": "No. 8 Southeast Gale or Storm Signal",
                "TC8NW": "No. 8 Northwest Gale or Storm Signal",
                "TC8SW": "No. 8 Southwest Gale or Storm Signal",
                "TC9": "Increasing Gale or Storm Signal No. 9", "TC10": "Hurricane Signal No. 10"},
}


def _hko_time(value):
    # HKO documents offset-qualified timestamps. A naive date must not be
    # silently interpreted in UTC with the generic provider helper.
    if not isinstance(value, str):
        return None
    try:
        stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp.astimezone(UTC) if stamp.tzinfo is not None else None


def _hko_capture(source, as_of):
    if not isinstance(source, dict) or source.get("ok") is not True:
        return None, "missing"
    fetched = _hko_time(source.get("fetched_at_utc"))
    if fetched is None or fetched > as_of + HKO_SNAPSHOT_SKEW:
        return None, "invalid"
    freshness = source.get("freshness")
    if ((isinstance(freshness, dict) and freshness.get("status") == "stale") or
            fetched < as_of - HKO_SNAPSHOT_SKEW):
        return fetched, "stale"
    return fetched, "ready"


def _hko_detail(source, as_of, family, code, earliest):
    fetched, status = _hko_capture(source, as_of)
    payload = source.get("response") if status == "ready" else None
    rows = payload.get("details") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return {}
    by_time = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("warningStatementCode") != family:
            continue
        if family in HKO_SUBTYPES and row.get("subtype") != code:
            continue
        if family not in HKO_SUBTYPES and row.get("subtype") not in (None, "", code):
            continue
        stamp = _hko_time(row.get("updateTime"))
        contents = row.get("contents")
        if (stamp is None or not earliest <= stamp <= fetched or
                not isinstance(contents, list) or
                not contents or not all(isinstance(text, str) and text.strip() for text in contents)):
            continue
        by_time.setdefault(stamp, set()).add(tuple(contents))
    if not by_time:
        return {}
    stamp = max(by_time)
    if len(by_time[stamp]) != 1:
        return {}
    return {"detail": {"source": HKO_WARNING_DETAIL, "updated_at_utc": stamp.isoformat(),
                       "contents": list(next(iter(by_time[stamp])))}}


def parse_hko_warnings(summary, detail, as_of):
    """Read HKO's contemporaneous summary once; detail only supplies wording."""
    fetched, status = _hko_capture(summary, as_of)
    out = {"status": status, "source": HKO_WARNING_SUMMARY, "active": [], "cancelled": [],
           "expired": [], "issued_at_utc": None, "fetched_at_utc": fetched.isoformat() if fetched else None}
    if status != "ready":
        return {**out, "reason": "HKO summary capture unavailable or outside the collection window"}
    payload = summary.get("response")
    if not isinstance(payload, dict):
        return {**out, "status": "invalid", "reason": "HKO summary must be a JSON object"}
    invalid = []
    issues = []
    for family, row in payload.items():
        if not isinstance(family, str) or not isinstance(row, dict):
            invalid.append(str(family))
            continue
        code, action, name = (row.get(k) for k in ("code", "actionCode", "name"))
        if not isinstance(code, str) or not isinstance(action, str) or not isinstance(name, str) or not name.strip():
            invalid.append(family)
            continue
        allowed = HKO_SUBTYPES.get(family)
        code_ok = code in allowed if allowed is not None else family in HKO_SIMPLE_CODES and code == family
        # TC cancellations may use a distinct code per the HKO specification.
        if family == "WTCSGNL" and code == "CANCEL":
            code_ok = action == "CANCEL"
        issued, updated = (_hko_time(row.get(k)) for k in ("issueTime", "updateTime"))
        expiry = _hko_time(row.get("expireTime"))
        invalid_expiry = row.get("expireTime") is not None and (expiry is None or (issued and expiry < issued))
        if (not code_ok or (action not in HKO_ACTIVE_ACTIONS and action != "CANCEL") or
                issued is None or updated is None or max(issued, updated) > fetched or invalid_expiry):
            invalid.append(family)
            continue
        issues.append(issued)
        entry = {"statement_code": family, "code": code,
                 "name": (allowed or {}).get(code, name.strip()), "status": action,
                 "issued_at_utc": issued.isoformat(), "updated_at_utc": updated.isoformat(),
                 "expires_at_utc": expiry.isoformat() if expiry else None,
                 "source": HKO_WARNING_SUMMARY}
        if action == "CANCEL":
            out["cancelled"].append(entry)
        elif expiry is not None and expiry <= fetched:
            out["expired"].append(entry)
        else:
            # HKO can report updateTime earlier than issueTime. Detail must
            # not belong to an earlier warning episode in either ordering.
            out["active"].append({**entry, **_hko_detail(detail, as_of, family, code, max(issued, updated))})
    if issues:
        out["issued_at_utc"] = max(issues).isoformat()
    if invalid:
        out.update(status="caution", reason="HKO summary has unqualified statements",
                   unqualified_statement_codes=sorted(invalid))
    return out


def _merge_cwa_cap_taipei(primary, cap, now):
    """Prefer exact district CAP for matching event windows, not duplicate
    city-level summaries. Do not let a clearly newer conflicting positive
    become an obsolete district assertion. An unmatched absence is not a
    cancellation. Keep source records separately in the regional summary.
    """
    def event(item):
        name = (item.get("name") or "").replace(" ", "").removesuffix("特報")
        if name in ("大雨", "豪雨", "大豪雨", "超大豪雨"):
            return "rainfall"
        if name in ("陸上強風", "強風"):
            return "strongWind"
        return None
    def normal_district(value):
        return value.replace("台","臺").removeprefix("臺北市")
    def start(item):
        return _time(item.get("effective_utc") or item.get("valid_from_utc"))
    def expiry(item):
        return _time(item.get("valid_to_utc"))
    def issue(item):
        return _time(item.get("issued_at_utc"))
    def same_window(a,b):
        return (start(a) and start(b) and expiry(a) and expiry(a)==expiry(b)
                and abs(start(a)-start(b))<=dt.timedelta(minutes=15))
    def same_event(a,b):
        return event(a)==b.get("event") and (event(a)!="rainfall" or
            (a.get("name") or "").removesuffix("特報")==b.get("level"))
    # A newer positive with both a new effective start and a new expiry
    # supersedes older overlapping district claims even if still in Atom.
    additions, disagreements = [], []
    for item in cap:
        covered = set(item.get("affected_subareas",[]))
        stale = set()
        for p in primary:
            if (event(p)!=item.get("event") or not p.get("area_verified")
                    or not all((issue(p),issue(item),start(p),start(item),expiry(p),expiry(item)))
                    or not start(p)<=now<expiry(p)):
                continue
            if (issue(p)>issue(item) and start(p)>start(item) and not same_window(p,item)):
                p_areas = {normal_district(x) for x in p.get("affected_subareas",[])}
                # Unknown subareas imply an overlapping city assertion, not
                # affirmative information about the unlisted districts.
                overlap = covered & p_areas if p_areas else covered
                if overlap:
                    stale.update(overlap)
                    disagreements.append({"event":item["event"],"districts":sorted(overlap),
                                          "state":"newer_municipal_positive"})
        remaining=[x for x in item.get("affected_subareas",[]) if x not in stale]
        if remaining:
            additions.append({**item,"affected_subareas":remaining,
                              "district_codes":[code for name,code in zip(item.get("affected_subareas",[]),
                                  item.get("district_codes",[])) if name in remaining]})
    reduced=[]
    for p in primary:
        matching=[x for x in additions if same_event(p,x) and same_window(p,x)
                  and p.get("area_verified")]
        if not matching:
            reduced.append(p)
            continue
        covered={d for x in matching for d in x.get("affected_subareas",[])}
        # A city-level headline with no subareas is represented by the
        # matching CAP's district-specific warning; regional original retained.
        areas=p.get("affected_subareas",[])
        leftover=[x for x in areas if normal_district(x) not in covered]
        if leftover:
            reduced.append({**p,"affected_subareas":leftover})
    return reduced+additions, disagreements


def summarize(sources, as_of_utc, window_end_utc, *, report_start_utc=None):
    from ncdr_river_relay import (DISTRICT_KEY, DISTRICT_QUALIFIED, SOURCE_KEY,
                                  district_assessment, positive_taipei_warnings)
    now, end = _time(as_of_utc), _time(window_end_utc)
    if now is None or end is None:
        raise ValueError("official hazard clock/window missing")
    cities = {"hong_kong": parse_hko_warnings(
        sources.get(HKO_WARNING_SUMMARY), sources.get(HKO_WARNING_DETAIL), now)}
    for city, (name, code) in JMA_AREAS.items():
        current = parse_jma_xml(sources.get(f"jma/{name}_warning_xml"), code, now)
        fallback = parse_jma_json(sources.get(f"jma/{name}_warnings"), code, now)
        # XML is the full municipal snapshot when recent. A newer R8
        # per-phenomenon history is preferable to an older XML event,
        # but remains explicitly labelled caution/incomplete.
        if fallback["status"] in ("ready", "caution"):
            x_time = _time(current.get("issued_at_utc"))
            j_time = _time(fallback.get("issued_at_utc"))
            if current["status"] not in ("ready", "caution") or (
                    x_time and j_time and j_time > x_time):
                current = fallback
        cities[city] = current
    cwa = parse_cwa_api(sources.get("cwa/official_warning_api"), now, end)
    if cwa["status"] != "ready":
        fallback = parse_cwa_js(sources.get("cwa/warnings"), now, end)
        if cwa["warnings"]:
            cwa = _supplement_partial_cwa(cwa, fallback, now)
        elif fallback["status"] in ("ready", "caution"):
            cwa = fallback
        cwa = _supplement_public_municipal_cwa(
            cwa, fallback, sources.get(CWA_PUBLIC_MUNICIPAL_SOURCE), now, end)
    urban = parse_wra_kml(sources.get("wra/inundation_warning"), "urban_inundation")
    river = parse_wra_kml(sources.get("wra/river_level_warning"), "river_level")
    report = _time(report_start_utc)
    relayed = positive_taipei_warnings(
        sources.get(SOURCE_KEY), max(now, report) if report else now,
        collection_as_of=now if report else None)
    if relayed:
        river = {**river, "primary_status": river["status"], "status": "caution",
                 "source": SOURCE_KEY, "warnings": relayed, "taipei_applicability": True,
                 "reason": "verified NCDR CAP positives only; primary coverage is still unavailable"}
    if DISTRICT_QUALIFIED:
        district = district_assessment(
            sources.get(DISTRICT_KEY), max(now, report) if report else now,
            collection_as_of=now if report else None)
        urban["relay_state"] = district["state"]
        if "district_conflict_count" in district:
            urban["district_conflict_count"] = district["district_conflict_count"]
        if "adapter_error" in district:
            urban["relay_error"] = district["adapter_error"]
        if district["warnings"]:
            urban = {**urban, "primary_status": urban["status"], "status": "caution",
                     "source": DISTRICT_KEY, "warnings": district["warnings"],
                     "taipei_applicability": True,
                     "reason": "conditional WRA warnings only; citywide coverage unverified"}
    from ncdr_cwa_relay import SOURCE_KEY as CWA_CAP_KEY, review_source
    cwa_cap = review_source(sources.get(CWA_CAP_KEY), max(now, report) if report else now,
                            collection_as_of=now if report else None)
    cwa_city = [x for x in cwa["warnings"] if x.get("applies_taipei")]
    if cwa_cap["warnings"]:
        cwa_city, disagreements = _merge_cwa_cap_taipei(cwa_city, cwa_cap["warnings"],
                                                    max(now, report) if report else now)
        cwa["cap_relay_reconciliation"] = disagreements
    if CWA_CAP_KEY in sources:
        cwa["status"] = "caution"
        cwa["cap_relay_state"] = cwa_cap["state"]
        cwa["cap_relay_coverage"] = cwa_cap["coverage"]
        cwa["cap_relay_product_states"] = cwa_cap.get("product_states", {})
        cwa["reason"] = "CWA municipality and positive-only CAP coverage does not establish all-hazard coverage"

    cities["taipei"] = {
        "status": cwa["status"], "source": cwa["source"], "active": cwa_city,
        **({k: cwa[k] for k in ("cap_relay_state", "cap_relay_coverage", "cap_relay_product_states")} if CWA_CAP_KEY in sources else {}),
        **({"supplemental_sources": cwa["supplemental_sources"]} if cwa.get("supplemental_sources") else {}),
        "unknown_area_warnings": sum(x.get("applies_taipei") is None for x in cwa["warnings"]),
        **({"cap_relay_reconciliation":cwa["cap_relay_reconciliation"]} if cwa.get("cap_relay_reconciliation") else {}),
        "urban_inundation": {"status": urban["status"], "warnings": [
            x for x in urban["warnings"] if x.get("applies_taipei")],
            **{k: urban[k] for k in ("source", "relay_state", "district_conflict_count") if k in urban}},
        "river_level": {"status": river["status"], "warnings": [
            x for x in river["warnings"] if x.get("applies_taipei")],
            **({"source": river["source"]} if river.get("source") else {})}}
    return {"schema": "east_asia_official_hazards_v1",
            "as_of_utc": now.isoformat(), "window_end_utc": end.isoformat(),
            "cities": cities, "regional": {"cwa": cwa,
            "wra_urban_inundation": urban, "wra_river_level": river},
            "note": "Exact warning areas, validity and current-state coverage only. "
                    "Missing or outdated notices never mean no risk."}
