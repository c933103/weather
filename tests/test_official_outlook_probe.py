"""One-off live public-source discovery for the extended-outlook adapter."""
import re
import unittest
from urllib.request import Request, urlopen
from urllib.parse import urljoin, urlparse

def fetch(url):
    with urlopen(Request(url, headers={"User-Agent":"Mozilla/5.0 (compatible; EastAsiaWeather/1.0)"}), timeout=12) as r:
        return r.geturl(), r.headers.get("Content-Type"), r.read(2000000)

class TestOfficialSourceDiscovery(unittest.TestCase):
    def test_live_public_source_layout(self):
        pages = [
            "https://www.hko.gov.hk/en/probfcst/tempfcst.htm",
            "https://www.weather.gov.hk/en/probfcst/tempfcst.htm",
            "https://www.data.jma.go.jp/cpd/twoweek/?fuk=44",
            "https://www.data.jma.go.jp/risk/probability/guidance/download2w.php?2week_t_47662.csv",
            "https://www.data.jma.go.jp/risk/probability/guidance/download2w.php?2week_t_47891.csv",
        ]
        for url in pages:
            try:
                final, ct, b = fetch(url)
                print("OUTLOOK PROBE", final, ct, len(b), flush=True)
                s = b.decode("utf-8", errors="replace")
                if "csv" in url:
                    for l in s.splitlines()[:3]:
                        print("OUTLOOK CSV", l[:180], "...", l[-130:], flush=True)
                    continue
                for l in s.splitlines():
                    if re.search(r'probfcst|tmax|tmin|mintemp|maxtemp|<script|<img|twoweek|\.json|\.csv', l, re.I):
                        print("OUTLOOK HTML", l.strip()[:400], flush=True)
                scripts = re.findall(r'<script[^>]+src=["\']([^"\']+)',s,re.I)
                for src in scripts:
                    u = urljoin(final, src)
                    if urlparse(u).hostname not in ("www.hko.gov.hk","www.weather.gov.hk","www.data.jma.go.jp","ds.data.jma.go.jp"): continue
                    if not re.search(r'prob|temp|twoweek|index|forecast|main|data',u,re.I): continue
                    try:
                        _, _, js = fetch(u)
                        print("OUTLOOK JS", u, len(js), flush=True)
                        for line in js.decode("utf-8",errors="replace").splitlines():
                            if re.search(r'\.png|\.gif|\.json|\.csv|\.xml|probfcst|tmax|tmin|\.php|\.txt|ajax',line,re.I):
                                print("OUTLOOK JSLINE",line.strip()[:700],flush=True)
                    except Exception as e: print("OUTLOOK JS ERROR",u,str(e),flush=True)
            except Exception as e: print("OUTLOOK ERROR",url,str(e),flush=True)
