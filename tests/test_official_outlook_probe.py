"""Temporary provider discovery and live smoke; removed before merge."""
import datetime as dt
import json
import re
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request,urlopen
from official_outlook import normalize, render, collect_hko_graphic, JMA_GUIDANCE
def get(url):
    with urlopen(Request(url,headers={"User-Agent":"EastAsiaWeatherDaily/3.0"}),timeout=12) as r:
        return r.read(2000000).decode("utf-8-sig")
class TestLiveOfficial(unittest.TestCase):
    def test_live(self):
        now=dt.datetime.now(dt.timezone.utc)
        day=now.astimezone(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
        sources={}
        for key,url in {
          "hko/forecast":"https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=fnd&lang=en",
          "jma/tokyo_forecast":"https://www.jma.go.jp/bosai/forecast/data/forecast/130000.json",
          "jma/kagawa_forecast":"https://www.jma.go.jp/bosai/forecast/data/forecast/370000.json",
          "jma/tokyo_twoweek_guidance":JMA_GUIDANCE.format(station="47662"),
          "jma/takamatsu_twoweek_guidance":JMA_GUIDANCE.format(station="47891"),
        }.items():
            try:
                s=get(url)
                sources[key]={"ok":True,"response":s if "guidance" in key else json.loads(s),"url":url}
            except Exception as e: print("LIVE SOURCE ERROR",key,str(e),flush=True)
        for k in ("min","max"): sources["hko/extended_"+k]=collect_hko_graphic(k,now)
        o=normalize(sources,day,now.isoformat())
        print("LIVE COVERAGE",json.dumps({k:{"daily":len(v["daily"]),"guidance":len(v.get("plot_5day",[])),"extended":v.get("extended_ready")} for k,v in [("hko",o["hko"]),*o["jma"].items()]}),flush=True)
        with tempfile.TemporaryDirectory() as t:
            print("LIVE RENDER",render(o,Path(t)/"chart.png"),flush=True)
        s=get("https://www.data.jma.go.jp/cpd/twoweek/top/js/bundle.js")
        at=s.find('"/data_"')
        print("JMA_JS_TAIL",s[-22000:],flush=True)
        # First inspect the website's inline date settings, not guess field values.
        html=get("https://www.data.jma.go.jp/cpd/twoweek/")
        print("JMA_HTML_TAIL",html[-10000:],flush=True)
