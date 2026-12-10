"""One-off live probe of the provider's actual extended-outlook formats."""
import hashlib
import io
import re
import unittest
from urllib.request import Request, urlopen
from PIL import Image

def fetch(url):
    with urlopen(Request(url, headers={"User-Agent":"EastAsiaWeatherDaily/3.0 (github.com/c933103/weather)","Cache-Control":"no-cache"}),timeout=15) as r:
        return r.headers, r.read(2000000)

class TestOfficialSourceDiscovery(unittest.TestCase):
    def test_live_public_source_layout(self):
        for field in ("ttmax","ttmin"):
            try:
                url=f"https://www.hko.gov.hk/probfcst/{field}_HKO_plume.png"
                h,b=fetch(url)
                with Image.open(io.BytesIO(b)) as im:
                    print("OUTLOOK PNG",field,im.size,im.mode,im.info,h.get("Last-Modified"),len(b),hashlib.sha256(b).hexdigest(),flush=True)
                    im.verify()
            except Exception as exc: print("OUTLOOK PNG ERROR",field,str(exc),flush=True)
        try:
            _,b=fetch("https://www.data.jma.go.jp/cpd/twoweek/top/js/bundle.js")
            s=b.decode("utf-8")
            for pat in [r'\.json',r'\.csv',r'\.xml',r'\.txt',r'\.php',r'getJSON',r'fetch\(',r'ajax\(',r'XMLHttpRequest',r'Fuk:81',r'Name:"香川県"']:
                for m in list(re.finditer(pat,s,re.I))[:18]:
                    print("OUTLOOK JMA PATH",pat,s[max(0,m.start()-160):m.end()+160],flush=True)
        except Exception as exc: print("OUTLOOK JMA ERROR",str(exc),flush=True)
