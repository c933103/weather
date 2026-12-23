"""Hong Kong warning states at collection time, including all Table 2 rows."""
import datetime as dt
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from official_hazards import parse_hko_warnings, summarize
from render_tables import render_tables

NOW = dt.datetime(2026, 12, 20, 20, 7, tzinfo=dt.timezone.utc)
END = NOW + dt.timedelta(hours=25)


def source(response, fetched=NOW):
    return {"ok": True, "fetched_at_utc": fetched.isoformat(),
            "response": response, "freshness": {"status": "unverified"}}


def statement(code, action="ISSUE", name="Example warning", issue="2026-12-19T16:30:00+08:00",
              update="2026-12-19T16:30:00+08:00", **fields):
    return {"code": code, "name": name, "actionCode": action,
            "issueTime": issue, "updateTime": update, **fields}


def detail(family, contents, update="2026-12-21T01:45:00+08:00", **fields):
    return {"warningStatementCode": family, "contents": contents, "updateTime": update, **fields}


class HkoWarningTests(unittest.TestCase):
    def test_qualified_empty_is_not_missing_stale_or_malformed(self):
        for record, expected in [
            (source({}), "ready"),
            (None, "missing"),
            (source({}, NOW - dt.timedelta(hours=4)), "stale"),
            (source({}, NOW + dt.timedelta(hours=1)), "invalid"),
            ({**source({}), "freshness": {"status": "stale"}}, "stale"),
            (source([]), "invalid"),
            (source({"error": "failure"}), "caution"),
        ]:
            with self.subTest(expected=expected, record=record):
                got = parse_hko_warnings(record, None, NOW)
                self.assertEqual(got["status"], expected)
                self.assertEqual(got["active"], [])

    def test_fresh_capture_keeps_old_issuance_and_report_window_is_not_snapshot(self):
        summary = source({"WMSGNL": statement("WMSGNL", name="Strong Monsoon Signal")})
        got = summarize({"hko/warning_summary": summary}, NOW.isoformat(), END.isoformat(),
                        report_start_utc=(NOW + dt.timedelta(minutes=53)).isoformat())
        hko = got["cities"]["hong_kong"]
        self.assertEqual(hko["status"], "ready")
        self.assertEqual(hko["active"][0]["code"], "WMSGNL")
        self.assertEqual(hko["fetched_at_utc"], NOW.isoformat())

    def test_reissue_and_both_thunderstorm_actions_allow_hko_older_update(self):
        for action in ("EXTEND", "UPDATE"):
            got = parse_hko_warnings(source({
                "WCOLD": statement("WCOLD", "REISSUE", update="2026-12-21T02:15:00+08:00"),
                "WTS": statement("WTS", action, issue="2026-12-20T11:40:00+08:00",
                                 update="2026-12-20T05:00:00+08:00",
                                 expireTime="2026-12-21T07:30:00+08:00"),
            }), None, NOW)
            self.assertEqual(got["status"], "ready")
            self.assertEqual([x["status"] for x in got["active"]], ["REISSUE", action])

    def test_cancellation_wins_over_detail_and_tc_cancel_subcode_is_allowed(self):
        got = parse_hko_warnings(source({
            "WMSGNL": statement("WMSGNL", "CANCEL", update="2026-12-21T02:15:00+08:00"),
            "WTCSGNL": statement("CANCEL", "CANCEL", update="2026-12-21T02:15:00+08:00"),
        }), source({"details": [detail("WMSGNL", ["Older bulletin remains in feed"]),
                                detail("WTCSGNL", ["Old No. 3"], subtype="TC3")]}), NOW)
        self.assertEqual(got["status"], "ready")
        self.assertEqual(got["active"], [])
        self.assertEqual([row["code"] for row in got["cancelled"]], ["WMSGNL", "CANCEL"])
        self.assertTrue(all("detail" not in row for row in got["cancelled"]))

    def test_qualifies_expiry_and_reports_partial_snapshot(self):
        got = parse_hko_warnings(source({
            "WFROST": statement("WFROST", expireTime=None),
            "WTS": statement("WTS", expireTime=NOW.isoformat()),
            "WCOLD": statement("WCOLD", expireTime="2026-12-18T00:00:00+08:00"),
            "WHOT": statement("WHOT", issue="2026-12-21T02:15:00"),  # timezone absent
            "WFNTSA": statement("WFNTSA", update="2026-12-21T08:00:00+08:00"),
        }), None, NOW)
        self.assertEqual(got["status"], "caution")
        self.assertEqual([row["code"] for row in got["active"]], ["WFROST"])
        self.assertEqual([row["code"] for row in got["expired"]], ["WTS"])
        self.assertEqual(got["unqualified_statement_codes"], ["WCOLD", "WFNTSA", "WHOT"])

    def test_detail_joins_exact_current_family_and_subtype_only(self):
        got = parse_hko_warnings(source({"WRAIN": statement(
            "WRAINR", name="Rainstorm Warning Signal", update="2026-12-21T01:00:00+08:00",
        )}), source({"details": [
            detail("WRAIN", ["Wrong subtype"], subtype="WRAINB"),
            detail("WRAIN", ["Current red bulletin"], subtype="WRAINR"),
            detail("WRAIN", ["Old red bulletin"], update="2026-12-21T00:58:00+08:00", subtype="WRAINR"),
            detail("WRAIN", ["Future red bulletin"], update="2026-12-21T07:59:00+08:00", subtype="WRAINR"),
            detail("WRAIN", ["Subtype missing"]),
            detail("WMSGNL", ["Wrong family"]),
        ]}), NOW)
        row = got["active"][0]
        self.assertEqual(row["name"], "Red Rainstorm Warning Signal")
        self.assertEqual(row["detail"]["contents"], ["Current red bulletin"])

    def test_detail_must_not_predate_either_summary_timestamp(self):
        earlier = "2026-12-20T05:00:00+08:00"
        between = "2026-12-20T06:00:00+08:00"
        later = "2026-12-20T11:40:00+08:00"
        for issued, updated in ((later, earlier), (earlier, later)):
            with self.subTest(issued=issued, updated=updated):
                summary = source({"WTS": statement("WTS", "EXTEND", issue=issued, update=updated)})
                older = detail("WTS", ["Previous bulletin"], update=between)
                got = parse_hko_warnings(summary, source({"details": [older]}), NOW)
                self.assertEqual(got["status"], "ready")
                self.assertEqual(got["active"][0]["status"], "EXTEND")
                self.assertNotIn("detail", got["active"][0])
                current = detail("WTS", ["Current bulletin"], update=later)
                got = parse_hko_warnings(summary, source({"details": [older, current]}), NOW)
                self.assertEqual(got["active"][0]["detail"]["contents"], ["Current bulletin"])

    def test_detail_conflict_cannot_suppress_positive_or_supply_text(self):
        got = parse_hko_warnings(source({"WMSGNL": statement("WMSGNL")}), source({"details": [
            detail("WMSGNL", ["One bulletin"]), detail("WMSGNL", ["Conflicting bulletin"]),
        ]}), NOW)
        self.assertEqual(got["status"], "ready")
        self.assertNotIn("detail", got["active"][0])

    def test_detail_only_cannot_activate_a_warning(self):
        row = source({"details": [detail("WMSGNL", ["Strong winds"])]})
        self.assertEqual(parse_hko_warnings(None, row, NOW)["active"], [])
        self.assertEqual(parse_hko_warnings(source({}), row, NOW)["active"], [])

    def test_rendered_table2_adds_three_official_alerts_and_preserves_other_cells(self):
        # The dated recovery had these exact statement codes/actions. The
        # optional-detail/state cases above are intentionally synthetic.
        summary = source({
            "WFROST": statement("WFROST", name="Frost Warning", issue="2026-12-20T16:30:00+08:00",
                                update="2026-12-20T16:30:00+08:00"),
            "WCOLD": statement("WCOLD", "REISSUE", "Cold Weather Warning",
                               issue="2026-12-19T11:45:00+08:00", update="2026-12-21T02:15:00+08:00"),
            "WMSGNL": statement("WMSGNL", name="Strong Monsoon Signal"),
        })
        official = summarize({"hko/warning_summary": summary}, NOW.isoformat(), END.isoformat())
        c = {"cities": {"Hong Kong": {"report_digest": {"hazard_flags": {"high_pm": True}}}},
             "official_hazards": official}
        t1, t2 = render_tables({}, c)
        without_hko = {**official, "cities": {k: v for k, v in official["cities"].items() if k != "hong_kong"}}
        t1_before, t2_before = render_tables({}, {**c, "official_hazards": without_hko})
        before, after = (t.splitlines() for t in (t2_before, t2))
        self.assertEqual(t1, t1_before)
        self.assertEqual(before[:-1], after[:-1])
        self.assertEqual(before[-1].split("|")[3:], after[-1].split("|")[3:])
        self.assertEqual(after[-1].split("|")[2].strip(),
                         "高PM・公式Frost Warning・公式Cold Weather Warning・公式Strong Monsoon Signal")

    def test_validation_reports_hko_for_older_bundle_without_raw_city_key(self):
        from validate import build_validation

        raw = {"cities": {"Hong Kong": {}}}
        calc = {"cities": {"Hong Kong": {}}}
        absent = build_validation(raw, calc)["cities"]["Hong Kong"]["official_warning"]
        self.assertEqual(absent["status"], "missing")
        summary = source({"WFROST": statement("WFROST", name="Frost Warning")})
        for record, expected, count in [(summary, "ok", 1), (source({}), "ok", 0),
                                        (None, "missing", None),
                                        (source({}, NOW - dt.timedelta(hours=4)), "caution", None)]:
            with self.subTest(expected=expected, count=count):
                hazard = summarize({"hko/warning_summary": record}, NOW.isoformat(), END.isoformat())
                got = build_validation(raw, {**calc, "official_hazards": hazard})["cities"]["Hong Kong"]["official_warning"]
                self.assertEqual(got["status"], expected)
                if count is not None:
                    self.assertIn(f"{count} exact-area official alerts", got["detail"])
                    self.assertIn("not a 24h safety forecast", got["detail"])
