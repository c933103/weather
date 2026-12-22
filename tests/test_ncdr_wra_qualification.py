from datetime import timedelta
from pathlib import Path
import sys
import unittest
from xml.etree.ElementTree import ParseError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from qualify_ncdr_wra import ROOT, SENDER, clock, parse_atom, parse_cap, retry_delay, taipei_as_of, taipei_flood_assessment

PREFIX = "WRA_FloodWarn_202606041"
T = "2026-06-04T"
NS = "urn:oasis:names:tc:emergency:cap:1.2"


def fixture(hour, *, mode="Alert", code="6300600", prior=None, scope="Public", event="Flood", caption=None):
    identifier = f"{PREFIX}{hour - 10}0000_0000"
    url = f"{ROOT}/Capstorage/WRA/2026/Flood/{identifier}.cap"
    reference = (f"<references>{SENDER},{prior[0]},{prior[1].isoformat()}</references>"
                 if prior else "")
    if caption is None:
        caption = {"6300600": "臺北市大同區", "6300800": "臺北市文山區",
                   "6300500": "臺北市中正區", "6300400": "臺北市中山區"
                   }.get(code, "其他縣市")
    data = f"""<alert xmlns="{NS}"><identifier>{identifier}</identifier>
    <sender>{SENDER}</sender><sent>{T}{hour}:00:00+08:00</sent>
    <status>Actual</status><msgType>{mode}</msgType><scope>{scope}</scope>{reference}
    <info><eventCode><valueName>profile:CAP-TWP:Event:1.0</valueName>
    <value>{event}</value></eventCode><certainty>Observed</certainty>
    <effective>{T}{hour}:15:00+08:00</effective><expires>{T}{hour+3}:15:00+08:00</expires>
    <parameter><valueName>severity_level</valueName>
    <value>二級警戒</value></parameter><area><areaDesc>{caption}</areaDesc>
    <geocode><valueName>Taiwan_Geocode_103</valueName><value>{code}</value></geocode>
    </area></info></alert>""".encode()
    return data, url


class TestNcdr(unittest.TestCase):
    def test_effective_expiry_level_and_county(self):
        alert = parse_cap(*fixture(11))
        other = parse_cap(*fixture(12, code="1000212"))
        wenshan = parse_cap(*fixture(13, code="6300800"))
        self.assertFalse(taipei_as_of([alert], clock(T + "11:14:59+08:00")))
        row, = taipei_as_of([alert, other], clock(T + "11:15:00+08:00"))
        self.assertEqual((row["level"], row["geocode"]), ("二級警戒", "6300600"))
        self.assertEqual(row["meaning"], "conditional inundation warning")
        self.assertEqual(row["expires"]-row["effective"], timedelta(hours=3))
        self.assertFalse(taipei_as_of([alert, other], clock(T + "14:15:00+08:00")))
        self.assertEqual(wenshan["rows"][0]["geocode"], "6300800")

    def test_cancel_is_applied_by_issue_time_in_any_input_order(self):
        original = parse_cap(*fixture(11))
        update = parse_cap(*fixture(12, mode="Update", prior=original["key"]))
        cancel = parse_cap(*fixture(13, mode="Cancel", prior=update["key"]))
        unordered = [cancel, update, original]
        row, = taipei_as_of(unordered, clock(T + "12:59:59+08:00"))
        self.assertEqual(row["effective"], clock(T + "12:15:00+08:00"))
        self.assertFalse(taipei_as_of(unordered, clock(T + "13:00:00+08:00")))

    def test_crossed_district_code_is_unassessed_until_exact_cancel(self):
        # Equivalent fields to the June 8 Taipei WRA pair: Zhongzheng text,
        # Zhongshan code, exact public issuer reference on the cancellation.
        ambiguous = parse_cap(*fixture(11, code="6300400", caption="臺北市中正區"))
        clean = parse_cap(*fixture(12, code="6300800"))
        cancel = parse_cap(*fixture(13, mode="Cancel", prior=ambiguous["key"],
                                    code="6300400", caption="臺北市中正區"))
        before = taipei_flood_assessment([cancel, clean, ambiguous], clock(T + "12:59:59+08:00"),
                                         complete_sample=True)
        self.assertEqual(before["state"], "unassessed_geography")
        self.assertEqual([r["geocode"] for r in before["rows"]], ["6300800"])
        self.assertEqual(before["district_conflicts"][0]["expected"], "6300500")
        after = taipei_flood_assessment([cancel, clean, ambiguous], clock(T + "13:00:00+08:00"),
                                        complete_sample=True)
        self.assertEqual(after["state"], "taipei_warning_verified")
        self.assertEqual([r["geocode"] for r in after["rows"]], ["6300800"])
        self.assertFalse(after["district_conflicts"])

    def test_geography_guard_is_not_an_exception_for_one_district(self):
        for code, caption in (("6300500", "臺北市中山區"), ("6300800", "臺北市大同區"),
                              ("1000212", "臺北市中正區"), ("6300600", "未知行政區")):
            with self.subTest(code=code, caption=caption):
                notice = parse_cap(*fixture(11, code=code, caption=caption))
                self.assertFalse(notice["rows"])
                self.assertEqual(len(notice["district_conflicts"]), 1)
        for code, caption in (("6300500", "台北市中正區"), ("6300400", "中山區"),
                              ("6300800", "臺北市文山區")):
            with self.subTest(code=code, caption=caption):
                notice = parse_cap(*fixture(11, code=code, caption=caption))
                self.assertEqual(notice["rows"][0]["geocode"], code)
                self.assertFalse(notice["district_conflicts"])

    def test_unassessed_scope_cannot_become_an_all_clear(self):
        notice = parse_cap(*fixture(11, code="6300400", caption="臺北市中正區"))
        at = clock(T + "12:00:00+08:00")
        self.assertEqual(taipei_flood_assessment([notice], at, complete_sample=True)["state"],
                         "unassessed_geography")
        self.assertEqual(taipei_flood_assessment([notice], at, complete_sample=False)["state"],
                         "unassessed")
        self.assertEqual(taipei_flood_assessment([], at, complete_sample=True)["state"],
                         "no_taipei_warning_in_sample")

    def test_invalid_cap_and_outside_source(self):
        payload, url = fixture(11)
        for bad in (b"<alert/>", payload.replace(b"Actual", b"Test"),
                    fixture(11, event="Other")[0], fixture(11, mode="Cancel")[0],
                    fixture(11, scope="Private")[0], b"<!DOCTYPE alert>" + payload):
            with self.assertRaises((ValueError, ParseError)):
                parse_cap(bad, url)
        with self.assertRaises(ValueError):
            parse_cap(payload, url.replace(ROOT, ROOT + ".invalid"))

    def test_atom_distinguishes_recent_empty_and_stale_archive(self):
        now = clock(T + "13:00:00+08:00")
        _, url = fixture(11)
        empty = b'<feed xmlns="http://www.w3.org/2005/Atom"><updated>2026-06-04T12:55:00+08:00</updated></feed>'
        stale = empty.decode().replace("12:55", "11:00").replace("</feed>", f"""
          <entry><link rel="alternate" href="{url}" /><link rel="alternate" href="{url.replace(ROOT, ROOT + ".invalid")}" /></entry></feed>""").encode()
        self.assertTrue(parse_atom(empty, now)["fresh"])
        self.assertEqual(parse_atom(empty, now)["entries"], 0)
        self.assertFalse(parse_atom(stale, now)["fresh"])
        self.assertEqual(list(parse_atom(stale, now)["wra_urls"].values()), [url])
        with self.assertRaises(ValueError):
            parse_atom(b"<feed/>", now)


    def test_http_backoff_is_bounded_and_respects_server(self):
        now = clock("2026-11-27T03:00:00Z")
        self.assertEqual(retry_delay("45", now), 45)
        self.assertEqual(retry_delay("Fri, 27 Nov 2026 03:00:13 GMT", now), 13)
        self.assertEqual(retry_delay(None, now), 20)
        self.assertIsNone(retry_delay("120", now))
        self.assertIsNone(retry_delay("invalid", now))


class TestHighWater(unittest.TestCase):
    def river(self, hour, **kwargs):
        raw, url = fixture(hour, event="highWater", **kwargs)
        return (raw.replace(b"WRA_FloodWarn_", b"WRA_WaterLevelWarn_")
                .replace("二級警戒".encode(), "三級警戒".encode()),
                url.replace("/Flood/", "/highWater/").replace("WRA_FloodWarn_", "WRA_WaterLevelWarn_"))

    def test_high_water_does_not_mix_with_flood_or_out_of_area(self):
        payload, url = self.river(11)
        alert = parse_cap(payload, url, high_water=True)
        other = parse_cap(*self.river(12, code="6500600"), high_water=True)
        self.assertEqual(other["rows"], [])
        self.assertEqual(alert["rows"][0]["level"], "三級警戒")
        self.assertEqual(alert["rows"][0]["meaning"], "river high-water warning")
        with self.assertRaises(ValueError):
            parse_cap(payload, url)
        with self.assertRaises(ValueError):
            parse_cap(payload.replace(b"highWater", b"Flood"), url, high_water=True)

    def test_high_water_lifecycle_validity(self):
        alert = parse_cap(*self.river(11), high_water=True)
        update = parse_cap(*self.river(12, mode="Update", prior=alert["key"]), high_water=True)
        cancel = parse_cap(*self.river(13, mode="Cancel", prior=update["key"]), high_water=True)
        unordered = [cancel, alert, update]
        row, = taipei_as_of(unordered, clock(T + "12:59:59+08:00"))
        self.assertEqual(row["geocode"], "6300600")
        self.assertFalse(taipei_as_of(unordered, clock(T + "13:00:00+08:00")))

    def test_selects_separate_archive_links_and_reports_stale_timestamp(self):
        _, url = self.river(11)
        _, urban = fixture(11)
        data = f"""<feed xmlns="http://www.w3.org/2005/Atom">
          <updated>{T}11:00:00+08:00</updated>
          <entry><link rel="alternate" href="{url}"/></entry>
          <entry><link rel="alternate" href="{urban}"/></entry></feed>""".encode()
        now = clock(T + "13:00:00+08:00")
        summary = parse_atom(data, now, high_water=True)
        self.assertFalse(summary["fresh"])
        self.assertEqual(list(summary["wra_urls"].values()), [url])
        self.assertEqual(list(parse_atom(data, now)["wra_urls"].values()), [urban])

class TestPublicTransportReceipt(unittest.TestCase):
    def test_only_bounded_public_cache_timestamp_headers_are_retained(self):
        from email.message import Message
        from unittest.mock import MagicMock, patch
        from qualify_ncdr_wra import get, ACTIVE
        response = MagicMock()
        response.status = 200
        response.read.return_value = b"<feed/>"
        for age, expected in (("0", 0), ("42", 42), ("-1", None), ("99999999999999", None)):
            headers = Message()
            headers["Content-Type"] = "application/atom+xml"
            headers["Date"] = "Tue, 22 Dec 2026 20:09:59 GMT"
            headers["Last-Modified"] = "bad-date"
            headers["Age"] = age
            headers["Set-Cookie"] = "test-only"
            response.headers = headers
            opener = MagicMock()
            opener.open.return_value.__enter__.return_value = response
            with patch("qualify_ncdr_wra.build_opener", return_value=opener):
                data, meta = get(ACTIVE, high_water=True)
            self.assertEqual(data, b"<feed/>")
            self.assertEqual(meta["http_date_utc"], "2026-12-22T20:09:59+00:00")
            self.assertEqual(meta.get("http_age_seconds"), expected)
            self.assertNotIn("http_last_modified_utc", meta)
            self.assertNotIn("Set-Cookie", meta)
