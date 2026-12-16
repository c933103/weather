"""CWA HTML identity and calendar replay. No network."""
import ast
import datetime as dt
from html.parser import HTMLParser
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

source_path = Path(sys.argv[1])
assert subprocess.check_output(["git", "hash-object", str(source_path)], text=True).strip() == "f6e6f4d71d998c1a0f6e909abd931e838fc373c0"
source = source_path.read_text()
tree = ast.parse(source)
blocks = [ast.get_source_segment(source, n) for n in tree.body
          if getattr(n, "name", None) in ("TableRows", "cwa_tides")]
ns = {"dt": dt, "re": re, "UTC": dt.timezone.utc, "ZoneInfo": ZoneInfo, "HTMLParser": HTMLParser}
exec("\n".join(blocks), ns)
baseline = ns["cwa_tides"]

# Public T500010 first-party values (not the actual HTML markup):
# https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html
rows = (
    ("12/31 (四)", "滿潮", "04:07", 85, 93, 277),
    ("", "乾潮", "10:19", -99, -91, 92),
    ("", "滿潮", "16:35", 99, 107, 291),
    ("", "乾潮", "23:05", -109, -100, 83),
    ("01/01 (五)", "滿潮", "05:25", 84, 92, 276),
    ("", "乾潮", "11:35", -79, -71, 112),
    ("", "滿潮", "17:38", 95, 103, 287),
    ("01/02 (六)", "乾潮", "00:15", -115, -107, 76),
)
start = dt.datetime(2026, 12, 30, 21, tzinfo=dt.timezone.utc)
end = start + dt.timedelta(days=1)
heading = "新北市 淡水 未來 30 天潮汐預報"

def payload(records=rows, title=heading):
    return "<h2>"+title+"</h2><table><caption>"+title+"</caption>" + "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in (row if row[0] else row[1:])) + "</tr>"
        for row in records) + "</table>"

class TideTableProbe(ns["TableRows"]):
    def __init__(self):
        super().__init__()
        self.caption = None
        self.captions = []

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == "caption":
            self.caption = []

    def handle_data(self, text):
        super().handle_data(text)
        if self.caption is not None:
            self.caption.append(text)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "caption" and self.caption is not None:
            self.captions.append(" ".join("".join(self.caption).split()))
            self.caption = None

def identity_and_calendar_ok(body):
    page = TideTableProbe()
    page.feed(body)
    if page.captions != [heading]:
        return False
    local_start = start.astimezone(ZoneInfo("Asia/Taipei")).date()
    prev = None
    for row in page.rows:
        if len(row) == 6:
            tag = re.match(r"^(\d\d)/(\d\d)\s*[（(]([一二三四五六日])[)）]", row[0])
            if not tag:
                return False
            month, day = map(int, tag.groups()[:2])
            dates = []
            for year in (local_start.year-1, local_start.year, local_start.year+1):
                try:
                    dates.append(dt.date(year, month, day))
                except ValueError:
                    pass
            if not dates:
                return False
            date = min(dates, key=lambda d: abs(d-local_start))
            if "一二三四五六日"[date.weekday()] != tag[3] or (prev and date <= prev):
                return False
            prev = date
        if len(row) in (5,6):
            when = row[-4]
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", when):
                return False
    return True

bad_clock = list(rows)
bad_clock[2] = ("", "滿潮", "15:95", 99, 107, 291)
stale_offsets = {"12/31 (四)":"12/31 (三)", "01/01 (五)":"01/01 (四)", "01/02 (六)":"01/02 (五)"}
stale = [(stale_offsets.get(row[0],row[0]), *row[1:]) for row in rows]
cases = {
    "known Dec 31 → Jan 1": (payload(), True),
    "same month/day, preceding-year weekdays": (payload(stale), False),
    "different town with same table schema": (payload(title="新北市 八里 未來 30 天潮汐預報"), False),
    "invalid minutes": (payload(bad_clock), False),
    "missing provider identity": (payload(title="未來 30 天潮汐預報"), False),
}
for name, (body, expected) in cases.items():
    stock = baseline({"ok":True, "response":body}, start, end)
    corrected = identity_and_calendar_ok(body) and stock["ready"]
    assert stock["ready"] and corrected == expected, (name, stock, corrected)
    print(name, len(stock["events"]), corrected)
    if expected:
        assert [row["time"] for row in stock["events"]] == [
            "2026-12-31T02:19:00+00:00", "2026-12-31T08:35:00+00:00",
            "2026-12-31T15:05:00+00:00"
        ], stock

    if expected:
        jan_start = end
        jan = baseline({"ok":True,"response":body}, jan_start, jan_start+dt.timedelta(days=1))
        assert [row["time"] for row in jan["events"]] == [
            "2026-12-31T21:25:00+00:00", "2027-01-01T03:35:00+00:00",
            "2027-01-01T09:38:00+00:00", "2027-01-01T16:15:00+00:00"
        ], jan
