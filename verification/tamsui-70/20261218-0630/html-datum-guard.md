# Weather #70: bind the tide values to their source columns

Evidence candidate only. The open production draft is not modified. Tested exact base `a3a1dac8a2e3e5136a9d08b1175126a5a949c8bd` (`collect.py` Git blob `d04144bc4372883bfd513a0d13dd3a52d03e4c5a`). The underlying regression is documented in [the PR](https://github.com/c933103/weather/pull/70#issuecomment-7832352892).

The candidate selects a single table with matching identity, centimetre declaration and unique named datum columns, normalizes column order, then reuses the exact draft's date/window checks. Reconstructed HTML uses displayed CWA labels and actual Dec 18–19 values; it is **not** a raw provider HTML capture. Direct browser request returned HTTP 404; web index presented the [official rows](https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html). Do not assume this candidate accepts all healthy live markup variants; do not ship the selector before exercising raw captures. The fallback supplied in the test is an authentic, separately qualified, archived single-district XML excerpt, not a hosted network run.

**Results:** 12 cases, each with and without XML; real-datum output −81, +107, −94 cm. Normal, reordered, heading-only and wrong-table-before-valid still used primary HTML; wrong identity, missing/wrong units, duplicate datum, ambiguous/unclosed tables and 404 fell through. In those fallback cases missing XML left no qualifying tide. The old code reproduces +102, +291, +89 cm after the swap and accepts the wrong heading. Neither collection transport nor cutoff changed in this candidate. The product-file network/absolute-deadline gate remains open. No live report, release or deployment changed.

To replay, save the Python block as `replay.py`, fetch `scripts/collect.py` from the pinned draft and `district-65000100.xml.gz` from [the archived CWA issuance](https://github.com/c933103/weather/tree/48df70d67f57dc909323c909c42ece173c7a801f/verification/tamsui-70/20261217-2230). Run `python replay.py collect.py district-65000100.xml.gz`. The script verifies both input Git blobs before executing the isolated collector functions.

```python
GUARD = "def tide_header_key(value):\n    return re.sub(r\"\\s+\", \"\", value)\n\n\nclass QualifiedCwaTideTables(HTMLParser):\n    \"\"\"Candidate, verified on reconstructed markup, not CWA raw bytes.\"\"\"\n\n    LOCATION = re.compile(r\"(?:新北市)?淡水(?:區)?未來30天潮汐預報\")\n    UNITS = \"潮高單位：公分(cm)\"\n    HEADER_PREFIX = (\"日期\", \"潮汐\", \"時間\")\n    DATUMS = (\"相對臺灣高程系統\", \"相對當地平均海平面\", \"相對海圖\")\n\n    def __init__(self):\n        super().__init__()\n        self.tables = []\n        self.context = \"\"\n        self.headings = []\n        self.heading = None\n        self.depth = 0\n        self.caption = None\n        self.caption_parts = []\n        self.table = None\n        self.nested = False\n\n    def handle_starttag(self, tag, attrs):\n        if not self.depth and tag in {\"h1\", \"h2\", \"h3\", \"h4\", \"h5\", \"h6\"}:\n            self.heading = (tag, [])\n        if tag == \"table\":\n            if self.depth == 0:\n                self.table = TableRows()\n                self.caption_parts = []\n                self.nested = False\n            else:\n                self.nested = True\n            self.depth += 1\n        if self.depth == 1 and tag == \"caption\":\n            self.caption = []\n        if self.depth == 1:\n            self.table.handle_starttag(tag, attrs)\n\n    def handle_data(self, data):\n        if self.depth == 0:\n            self.context += data\n            if self.heading is not None:\n                self.heading[1].append(data)\n        if self.depth == 1:\n            self.table.handle_data(data)\n            if self.caption is not None:\n                self.caption.append(data)\n\n    def handle_endtag(self, tag):\n        if self.depth == 0 and self.heading is not None and self.heading[0] == tag:\n            self.headings.append(tide_header_key(\"\".join(self.heading[1])))\n            self.heading = None\n        if self.depth == 1:\n            self.table.handle_endtag(tag)\n            if tag == \"caption\" and self.caption is not None:\n                self.caption_parts.append(tide_header_key(\"\".join(self.caption)))\n                self.caption = None\n            if tag == \"table\":\n                if not self.nested and not self.table.row and self.table.cell is None:\n                    self.tables.append((self.table.rows, self.headings[-1:],\n                                        self.caption_parts, tide_header_key(self.context)))\n                # A later table needs its own location/unit evidence.\n                self.context = \"\"\n                self.headings = []\n        if self.depth and tag == \"table\":\n            self.depth -= 1\n\n    def qualified_rows(self):\n        valid = []\n        for rows, heading, captions, preamble in self.tables:\n            identity = captions or heading\n            if len(identity) != 1 or not self.LOCATION.fullmatch(identity[0]):\n                continue\n            if heading and not self.LOCATION.fullmatch(heading[0]):\n                continue\n            if self.UNITS not in preamble:\n                continue\n            headers = [(i, tuple(map(tide_header_key, row))) for i, row in enumerate(rows)\n                       if tuple(map(tide_header_key, row[:3])) == self.HEADER_PREFIX]\n            if len(headers) != 1:\n                continue\n            i, columns = headers[0]\n            if len(columns) != 6 or set(columns[3:]) != set(self.DATUMS):\n                continue\n            order = [columns[3:].index(name) for name in self.DATUMS]\n            selected = []\n            for row in rows[i + 1:]:\n                if len(row) in (5, 6):\n                    row = row[:-3] + [row[-3 + n] for n in order]\n                selected.append(row)\n            valid.append(selected)\n        return valid[0] if len(valid) == 1 else []\n"
BEFORE = "    parser = TableRows()\n    if source['ok'] and isinstance(source.get('response'), str):\n        parser.feed(source['response'])\n    day = None\n    events = []\n    for row in parser.rows:"
AFTER = "    parser = QualifiedCwaTideTables()\n    if source['ok'] and isinstance(source.get('response'), str):\n        parser.feed(source['response'])\n        parser.close()\n    day = None\n    events = []\n    for row in parser.qualified_rows():"
"""Evidence only. Usage: python replay.py BASE_COLLECT.py DISTRICT.xml.gz"""
import ast, datetime as dt, gzip, hashlib, html, json, re, sys, xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_BLOB = "d04144bc4372883bfd513a0d13dd3a52d03e4c5a"
DISTRICT_BLOB = "e1213748742e8d865339c535fcd4e90a1cf266a0"
UTC = dt.timezone.utc
start = dt.datetime(2026,12,17,21,tzinfo=UTC)
end = start+dt.timedelta(days=1)
title = "新北市 淡水 未來 30 天潮汐預報"
units = "潮高單位：公分(cm)"
heads = ["日期","潮汐","時間","相對臺灣<br>高程系統","相對當地<br>平均海平面","相對海圖"]
rows = [
    ["12/18 (五)","滿潮","04:52",77,85,269],
    ["乾潮","10:57",-90,-81,102],
    ["滿潮","17:20",99,107,291],
    ["乾潮","23:46",-103,-94,89],
    ["12/19 (六)","滿潮","06:03",85,93,277]
]

def blob(raw):
    return hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()

def fixture(*, swap=False, heading=title, caption=title, unit_text=units, duplicate_column=False):
    h = heads[:]
    rr = rows
    if swap:
        h[-2:]=h[-2:][::-1]
        rr=[r[:-2]+r[-2:][::-1] for r in rr]
    if duplicate_column:
        h[-1]=h[-2]
    built = []
    for row in rr:
        parts = list(map(str,row))
        if len(parts)==6 and parts[0].startswith("12/18"):
            first='<td rowspan="4">'+parts.pop(0)+"<br>農曆 11/10</td>"
        elif len(parts)==6:
            first='<td rowspan="3">'+parts.pop(0)+"<br>農曆 11/11</td>"
        else:
            first=""
        built.append("<tr>"+first+"".join("<td>"+x+"</td>" for x in parts)+"</tr>")
    return ("<h2>"+heading+"</h2><div>"+unit_text+"</div><table>"
            + ("<caption>"+caption+"</caption>" if caption else "")
            + "<thead><tr>"+"".join("<th scope='col'>"+x+"</th>" for x in h)
            + "</tr></thead><tbody>"+"".join(built)+"</tbody></table>")

def read(path):
    data=Path(path).read_bytes()
    return data

def extract(code):
    tree=ast.parse(code)
    wanted={"TableRows","_qualified_tamsui_window","cwa_tides","CWA_TIDE_NAMESPACE","CWA_TAMSUI_LOCATION_ID","CWA_TIDE_DATUM_FIELDS",
            "cwa_tide_datastore","tamsui_extrema","tide_header_key","QualifiedCwaTideTables"}
    keep=[]
    for node in tree.body:
        if getattr(node,"name",None) in wanted or isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id in wanted for t in node.targets):
            keep.append(node)
    nd=dict(globals())
    exec(compile(ast.Module(body=keep,type_ignores=[]),"<pinned collector>","exec"),nd)
    return nd["tamsui_extrema"]

def main():
    base=read(sys.argv[1])
    raw=read(sys.argv[2])
    assert blob(base)==BASE_BLOB and blob(raw)==DISTRICT_BLOB
    archive=gzip.decompress(raw).decode()
    orig=extract(base.decode())
    patched=extract(base.decode().replace("def cwa_tides(source, start, end):", GUARD+"\n\ndef cwa_tides(source, start, end):").replace(BEFORE,AFTER))
    old_expected = [-81,107,-94]
    cases={
      "normal": (fixture(),True),
      "reordered": (fixture(swap=True),True),
      "heading_only": (fixture(caption=""),True),
      "wrong_heading": (fixture(heading=title.replace("淡水","基隆")),False),
      "wrong_caption": (fixture(caption=title.replace("淡水","基隆")),False),
      "missing_units": (fixture(unit_text=""),False),
      "wrong_units": (fixture(unit_text="潮高單位：公尺(m)"),False),
      "duplicate_datum": (fixture(duplicate_column=True),False),
      "ambiguous_tables": (fixture()+fixture(swap=True),False),
      "unclosed_table": (fixture().removesuffix("</table>"),False),
      "http_not_found": (None,False),
      "wrong_table_before_valid": (fixture(heading=title.replace("淡水","基隆"),caption=title.replace("淡水","基隆"))+fixture(),True),
    }
    def run(entry,doc,xml):
        return entry({"cwa/tamsui_tides":{"ok":doc is not None,"response":doc},"cwa/tide_api":{"ok":bool(xml),"response":xml}},start,end)
    def msl(result): return [x["height_local_msl"] for x in result["events"]]
    assert msl(run(orig,cases["reordered"][0],archive))==[102,291,89]
    assert msl(run(orig,cases["wrong_heading"][0],archive))==old_expected
    for name,(doc,good_html) in cases.items():
        r=run(patched,doc,archive)
        assert r["ready"] and msl(r)==old_expected,(name,r)
        assert r["event_source"]==("cwa/tamsui_tides" if good_html else "cwa/tide_api"),(name,r)
        without=run(patched,doc,None)
        assert without["ready"]==good_html,(name,without)
        print(name,r["event_source"],msl(r))
if __name__=="__main__":
    main()

```
