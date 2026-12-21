import datetime as dt
from unittest.mock import patch

from collect import build_jobs, source_freshness
from official_hazards import summarize
from render_tables import _tokki_floor
from test_cwa_documented_warning import city, hazard, product, stamp
import unittest


BUCKET = "cwa/official_warning_bucket"
KEYED = "cwa/official_warning_api"
WEB = "cwa/warnings"


def web(area=None, issue="03:50:00", expiry="11:00:00"):
    row = {"C": {"title": "大雨特報", "issued": "2023-10-10T" + issue + "+08:00",
                 "validto": "2023-10-10T" + expiry + "+08:00",
                 "content_web": f"特報區域 {area} 三、" if area else "範圍待查"}}
    return {"ok": True, "response": 'var WarnAll = ["W26"]; var WarnContent = ' + repr({"W26": row})}


def rain(city_name="臺北市", code="63", part="山區", **timing):
    return product(city(city_name, code, hazard("大雨", part, **timing)))


def read(sources, now=None):
    return summarize(sources, now or stamp("04"), stamp("06"))["cities"]["taipei"]


class PublicMunicipalMirrorTests(unittest.TestCase):
    def test_collector_schedules_exact_unsigned_xml_without_credentials(self):
        with patch.dict("os.environ", {"CWA_API_KEY": ""}):
            jobs = build_jobs(dt.date(2026, 12, 21))
        self.assertNotIn(KEYED, jobs)
        self.assertEqual(jobs[BUCKET], ("https://cwaopendata.s3.ap-northeast-1.amazonaws.com/Warning/W-C0033-001.xml", None, False))

    def test_freshness_uses_embedded_issue_not_the_transfer_clock(self):
        doc = rain()
        doc["response"] = '<?xml version="1.0"?>' + doc["response"]
        stamped = source_freshness(doc, stamp("04"), 6)
        self.assertEqual(stamped["issued_at_utc"], "2023-10-09T19:51:34+00:00")
        self.assertEqual(stamped["freshness"]["status"], "current")
        self.assertEqual(source_freshness(doc, stamp("10"), 6)["freshness"]["status"], "stale")

    def test_live_positive_with_other_routes_missing_reaches_table(self):
        out = read({BUCKET: rain()})
        self.assertEqual(out["status"], "caution")
        self.assertEqual(out["supplemental_sources"], [BUCKET])
        self.assertEqual(out["active"][0]["source"], BUCKET)
        self.assertIn("公式大雨（対象：山區）", _tokki_floor({}, {}, out))
        self.assertIn("淹水情報未検証", _tokki_floor({}, {}, out))

    def test_mirror_can_scope_matching_active_unscoped_web_warning(self):
        out = read({BUCKET: rain(), WEB: web()})
        self.assertEqual(out["source"], WEB)
        self.assertEqual(len(out["active"]), 1)
        self.assertEqual(out["active"][0]["affected_subareas"], ["山區"])

    def test_does_not_override_explicit_area_newer_update_different_event_or_removal(self):
        for existing in (web("新北市"), web(issue="03:55:00"), web(expiry="10:30:00"),
                         {"ok": True, "response": "var WarnAll = []; var WarnContent = {};"}):
            with self.subTest(existing=existing):
                self.assertEqual(read({BUCKET: rain(), WEB: existing})["active"], [])

    def test_no_double_count_when_keyed_or_web_already_marks_taipei(self):
        keyed = rain(part="平地")
        self.assertEqual(read({BUCKET: rain(), KEYED: keyed})["active"][0]["affected_subareas"], ["平地"])
        result = read({BUCKET: rain(), WEB: web("臺北市")})
        self.assertEqual(len(result["active"]), 1)
        self.assertNotIn("supplemental_sources", result)

    def test_no_promotion_for_stale_future_wrong_scope_cancel_expired_or_quiet(self):
        cancelled = rain()
        cancelled["response"] = cancelled["response"].replace("<msgType>Update", "<msgType>Cancel")
        future = rain()
        future["response"] = future["response"].replace("T03:51:34", "T04:01:00")
        cases = [rain("新北市", "65"), rain(code="65"), rain(end="04:00:00"),
                 rain(start="04:01:00"), cancelled, future, product(""),
                 {**rain(), "freshness": {"status": "stale"}},
                 {"ok": True, "response": "<not-municipal/>"}]
        for x in cases:
            with self.subTest(x=x):
                got = read({BUCKET: x})
                self.assertEqual(got["active"], [])
                self.assertNotEqual(got["status"], "ready")
        stale = rain(end="11:00:00")
        self.assertEqual(read({BUCKET: stale}, stamp("10"))["active"], [])

    def test_distinct_subareas_of_same_phenomenon_survive(self):
        x = hazard("大雨", "山區")
        src = product(city("臺北市", "63", x + x + hazard("大雨", "平地")))
        got = read({BUCKET: src})
        self.assertEqual([x["affected_subareas"] for x in got["active"]], [["山區"], ["平地"]])
