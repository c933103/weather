import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from official_hazards import parse_cwa_api

def stamp(hour):
    return dt.datetime.fromisoformat(f"2023-10-10T{hour}:00:00+08:00").astimezone(dt.timezone.utc)

def city(name, code, hazards):
    return f"<location><locationName>{name}</locationName><geocode>{code}</geocode><hazardConditions>{hazards}</hazardConditions></location>"

def hazard(name, area, end="11:00:00", start="03:45:00"):
    return f"""<hazards><info><phenomena>{name}</phenomena><significance>特報</significance></info>
    <validTime><startTime>2023-10-10T{start}+08:00</startTime><endTime>2023-10-10T{end}+08:00</endTime></validTime>
    <hazard><info><affectedAreas><location><locationName>{area}</locationName></location></affectedAreas></info></hazard></hazards>"""

def product(records, status="Actual", msg="Update"):
    return {"ok": True, "response": f"""<cwaopendata xmlns="urn:cwa:gov:tw:cwacommon:0.1">
    <sent>2023-10-10T03:51:34+08:00</sent><status>{status}</status><scope>Public</scope>
    <msgType>{msg}</msgType><dataset>{records}</dataset></cwaopendata>"""}

class TestCwaDocumentedWarning(unittest.TestCase):
    def test_documented_nested_hazards_keep_municipality_subarea_and_times(self):
        src = product(city("基隆市", "10017", hazard("豪雨", "基隆北海岸")) +
                      city("臺北市", "63", hazard("豪雨", "山區") + hazard("強風", "北投區")))
        got = parse_cwa_api(src, stamp("04"), stamp("06"))
        self.assertEqual(got["status"], "ready")
        self.assertEqual([r["applies_taipei"] for r in got["warnings"]], [False, True, True])
        self.assertEqual([r["affected_subareas"] for r in got["warnings"]], [["基隆北海岸"], ["山區"], ["北投區"]])
        r = got["warnings"][1]
        self.assertEqual(r["issued_at_utc"], "2023-10-09T19:51:34+00:00")
        self.assertEqual(r["valid_from_utc"], "2023-10-09T19:45:00+00:00")

    def test_end_is_exclusive_and_future_outside_window_is_not_current(self):
        src = product(city("臺北市", "63", hazard("大雨", "山區", end="04:00:00") +
                           hazard("大雨", "山區", start="07:00:00")))
        got = parse_cwa_api(src, stamp("04"), stamp("06"))
        self.assertEqual(got["status"], "ready")
        self.assertEqual(got["warnings"], [])

    def test_bad_record_does_not_discard_valid_sibling_or_claim_no_warning(self):
        src = product(city("臺北市", "63", hazard("大雨", "山區", end="bad") + hazard("強風", "山區")))
        got = parse_cwa_api(src, stamp("04"), stamp("06"))
        self.assertEqual(got["status"], "caution")
        self.assertEqual([r["name"] for r in got["warnings"]], ["強風"])

    def test_test_and_cancel_are_not_live(self):
        for status, msg in [("Test", "Update"), ("Actual", "Cancel")]:
            got = parse_cwa_api(product(city("臺北市", "63", hazard("大雨", "山區")), status, msg), stamp("04"), stamp("06"))
            self.assertNotEqual(got["status"], "ready")
            self.assertEqual(got["warnings"], [])

    def test_empty_document_is_not_an_all_clear(self):
        got = parse_cwa_api(product(""), stamp("04"), stamp("06"))
        self.assertNotEqual(got["status"], "ready")

    def test_report_preserves_subarea_instead_of_city_wide_plain_label(self):
        from official_hazards import summarize
        from render_tables import _tokki_floor
        src = product(city("臺北市", "63", hazard("豪雨", "山區")))
        taipei = summarize({"cwa/official_warning_api": src}, stamp("04"), stamp("06"))["cities"]["taipei"]
        self.assertIn("公式豪雨（対象：山區）", _tokki_floor({}, {}, taipei))

    def test_mismatch_between_taipei_name_and_code_is_not_applied(self):
        got = parse_cwa_api(product(city("臺北市", "65", hazard("強風", "山區"))), stamp("04"), stamp("06"))
        self.assertEqual(got["status"], "caution")
        self.assertEqual(got["warnings"], [])
