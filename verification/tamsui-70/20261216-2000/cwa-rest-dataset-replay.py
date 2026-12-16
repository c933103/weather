"""Weather #70: actual CWA REST envelope with exact relevant tide fields.

Source catalogue: https://data.gov.tw/dataset/7038, followed its official
public API link on 2026-12-16 ~20:02 UTC. Parameters: format=XML,
LocationName=新北市淡水區. No token or unrelated records retained.
Five selected data days only; LunarDate, TideRange and result field metadata
are elided from the replay. Forecast-table control comes from the indexed CWA
table at https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html.
No attributable issue timestamp found in the REST XML. Do not use as a
recovery input or write forecast output. Usage: python3 this_file collect.py.
"""
import ast
import datetime as dt
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo

source = Path(sys.argv[1]).read_text()
astroot = ast.parse(source)
names = {"CWA_TIDE_NAMESPACE", "CWA_TAMSUI_LOCATION_ID", "CWA_TIDE_DATUM_FIELDS"}
nodes = [n for n in astroot.body if
         isinstance(n, ast.Assign) and any(getattr(t, "id", None) in names for t in n.targets)
         or isinstance(n, ast.FunctionDef) and n.name == "cwa_tide_datastore"]
env = dict(dt=dt, ZoneInfo=ZoneInfo, ET=ET, UTC=dt.timezone.utc)
exec(compile(ast.Module(body=nodes, type_ignores=[]), sys.argv[1], "exec"), env)

# API order in the response was not chronological. Heights in reported datum order.
official = {
 "2026-12-17": [("03:47", "滿潮", 77,85,269),("09:56","乾潮",-101,-92,91),("16:25","滿潮",102,109,293),("22:48","乾潮",-89,-81,102)],
 "2027-01-01": [("05:25","滿潮",84,92,276),("11:35","乾潮",-79,-71,112),("17:38","滿潮",95,103,287)],
 "2026-12-19": [("06:03","滿潮",85,93,277),("12:05","乾潮",-82,-74,109),("18:18","滿潮",99,107,291)],
 "2026-12-18": [("04:52","滿潮",77,85,269),("10:57","乾潮",-90,-81,102),("17:20","滿潮",99,107,291),("23:46","乾潮",-103,-94,89)],
 "2026-12-31": [("04:07","滿潮",85,93,277),("10:19","乾潮",-99,-91,92),("16:35","滿潮",99,107,291),("23:05","乾潮",-109,-100,83)]
}
table = """2026-12-17 03:47 H 77 85 269
2026-12-17 09:56 L -101 -92 91
2026-12-17 16:25 H 102 109 293
2026-12-17 22:48 L -89 -81 102
2026-12-18 04:52 H 77 85 269
2026-12-18 10:57 L -90 -81 102
2026-12-18 17:20 H 99 107 291
2026-12-18 23:46 L -103 -94 89
2026-12-19 06:03 H 85 93 277
2026-12-19 12:05 L -82 -74 109
2026-12-19 18:18 H 99 107 291
2026-12-31 04:07 H 85 93 277
2026-12-31 10:19 L -99 -91 92
2026-12-31 16:35 H 99 107 291
2026-12-31 23:05 L -109 -100 83
2027-01-01 05:25 H 84 92 276
2027-01-01 11:35 L -79 -71 112
2027-01-01 17:38 H 95 103 287"""
fields = ("AboveTWVD", "AboveLocalMSL", "AboveChartDatum")
root = ET.fromstring("<dataset><success>true</success><result><resource_id>F-A0021-001</resource_id></result><records><dataid>F-A0021-001</dataid><TideForecasts><Location><LocationId>65000100</LocationId><LocationName>新北市淡水區</LocationName><Latitude>25.19150</Latitude><Longitude>121.41400</Longitude><TimePeriods/></Location></TideForecasts></records></dataset>")
periods = root.find("./records/TideForecasts/Location/TimePeriods")
for date, events in official.items():
    daily = ET.SubElement(periods, "Daily")
    ET.SubElement(daily, "Date").text = date
    for clock, kind, *heights in events:
        event = ET.SubElement(daily, "Time")
        ET.SubElement(event, "DateTime").text = f"{date}T{clock}+08:00"
        ET.SubElement(event, "Tide").text = kind
        node = ET.SubElement(event, "TideHeights")
        for name, value in zip(fields, heights):
            ET.SubElement(node, name).text = str(value)

def tableau():
    rows = []
    for e in root.findall("./records/TideForecasts/Location/TimePeriods/Daily/Time"):
        stamp = dt.datetime.fromisoformat(e.findtext("DateTime"))
        kind = {"滿潮": "H", "乾潮": "L"}[e.findtext("Tide")]
        rows.append(" ".join((stamp.strftime("%Y-%m-%d %H:%M"),kind,*(e.findtext("TideHeights/"+f) for f in fields))))
    return "\n".join(sorted(rows))

assert tableau() == table
assert root.find(".//Sent") is None
for date in official:
    begin = dt.datetime.fromisoformat(date+"T00:00+08:00")
    assert env["cwa_tide_datastore"]({"ok":True,"response":ET.tostring(root,encoding="unicode")}, begin, begin+dt.timedelta(days=1)) is None
print("18/18 exact time/kind/triple-datum comparisons passed; current draft rejected real REST envelope in 5/5 covered days; no publication timestamp available.")
