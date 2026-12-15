from datetime import timedelta
from pathlib import Path
from unittest import TestCase

import test_edition_visibility as f
from shadow_handoff import View, canonical, dated_snapshot, guard, report, RunState
from receipt_ledger import Ledger
import test_remote_ledger as remote
from dated_recovery import SCHEMA

DAY, CUTOFF = f.DAY, f.CUTOFF
REPO = "example/weather"
REV = "b"*40
GUARD = CUTOFF-timedelta(minutes=54)


class Handoff(TestCase):
    def setUp(self):
        self.r = remote.RemotePublication()
        self.r.setUp()
        self.addCleanup(self.r.doCleanups)
        self.reader = self.r.client("handoff-reader")
        self.root = self.r.f.snapshots.as_uri()
        self.guard_view = View(self.reader.checked_tip(), GUARD)

    def c(self, view):
        return lambda at: canonical(DAY, view, self.reader.repo.rows, self.root, f.qualifies, at)

    def dated(self, prepared_minutes=-12):
        to = lambda n: (CUTOFF+timedelta(minutes=n)).isoformat()
        collect = to(-53)
        run = (CUTOFF-timedelta(minutes=53)).strftime("%Y%m%dT%H%M%SZ-dot-0506")
        rel = f"recovery/{DAY}/{run}"
        identity = dict(target_date_jst=DAY, collection_utc=collect,
                        window_start_utc=to(0), window_end_utc=to(1440),
                        collector_commit="c"*40, workflow_run_id=None)
        hazard = dict(status="partial",cities={"tokyo_minato":{"status":"unassessed"}})
        data = {"calculated.json":f.encode(dict(identity,
                    schema="east_asia_weather_calculated_v1",
                    source_raw_sha256="a"*64, official_hazards=hazard))}
        for i in range(1,5):
            data[f"table{i}.md"] = f"dated table {i}".encode()
        data.update({name+".png":f.PNG for name in ("chart","chart_aifs","chart_official")})
        products=dict(prepared_at_utc=to(prepared_minutes),
                      chart_ready=True, chart_aifs_ready=True, chart_official_ready=True)
        products.update({Path(k).stem:f.entry("latest/"+k,v) for k,v in data.items() if k!="calculated.json"})
        man = dict(identity, schema=SCHEMA, run_id=run, source_raw_original={"sha256":"a"*64},
                   files={k:f.entry(rel+"/"+k,v) for k,v in data.items()},
                   products=products, quality={"ready":False,"core_24h_ready":True},
                   source_status={"official_hazard":{"status":"partial"}})
        data["manifest.json"]=f.encode(man)
        def read(url, expected_size=None):
            if url == f"https://api.github.com/repos/{REPO}/contents/recovery/{DAY}?ref={REV}":
                return f.encode([{"type":"dir","name":run,"path":rel}])
            prefix=f"https://raw.githubusercontent.com/{REPO}/{REV}/{rel}/"
            if not url.startswith(prefix) or url.removeprefix(prefix) not in data:
                raise OSError("not in immutable fixture")
            b=data[url.removeprefix(prefix)]
            if expected_size is not None and len(b)>expected_size:
                raise ValueError("oversize")
            return b
        def candidate(at, read_finished=CUTOFF-timedelta(seconds=5)):
            return dated_snapshot(DAY,View(REV,read_finished),REPO,read,at,
                 lambda b,o:b["quality"]["core_24h_ready"] and len(o)==7)
        return candidate,data

    def test_current_active_run_independent_of_receipts(self):
        fails=lambda _:self.fail("publication need not be consulted for active run")
        self.assertEqual(guard(DAY,GUARD,RunState.ACTIVE,fails,fails),"existing_run")

    def test_future_observation_on_pinned_tip_cannot_suppress_guard(self):
        read=self.c(self.guard_view)
        self.assertEqual(guard(DAY,GUARD,RunState.MISSING_OR_FAILED,
                              lambda at: self.found(read,at),lambda _:False),
                         "eligible_to_attempt_existing_dispatch")

    @staticmethod
    def found(read,at):
        try:
            return bool(read(at))
        except ValueError as e:
            if str(e)!="no independently observed eligible canonical edition":
                raise
            return False

    def test_guard_uses_existing_independently_verified_bundle(self):
        self.assertEqual(guard(DAY,GUARD,RunState.MISSING_OR_FAILED,lambda _:False,lambda _:True),
                         "verified_publication")

    def test_unknown_read_does_not_turn_into_missing(self):
        def unavailable(at):
            raise OSError("source disabled")
        self.assertEqual(guard(DAY,GUARD,RunState.MISSING_OR_FAILED,lambda _:False,unavailable),
                         "reconcile_before_dispatch")
        self.assertEqual(guard(DAY,GUARD,RunState.MISSING_OR_FAILED,unavailable,lambda _:False),
                         "eligible_to_attempt_existing_dispatch")
        self.assertEqual(guard(DAY,GUARD,RunState.UNKNOWN,lambda _:False,lambda _:False),
                         "reconcile_before_dispatch")

    def test_guard_never_dispatches_expired_edition(self):
        self.assertEqual(guard(DAY,CUTOFF,RunState.MISSING_OR_FAILED,lambda _:False,lambda _:False),
                         "outside_scheduled_dispatch_window")

    def test_guard_only_suppressed_by_ready_evidence_that_existed_then(self):
        tip,d=self.r.f.put(-70,-60)
        self.r.a.publish(self.r.f.observe(tip,d,-55))
        view=View(self.reader.checked_tip(),GUARD)
        self.assertEqual(guard(DAY,GUARD,RunState.MISSING_OR_FAILED,
                              lambda at:self.found(self.c(view),at),lambda _:False),
                         "verified_publication")

    def test_valid_canonical_remains_preferred_over_dated(self):
        view=View(self.reader.checked_tip(),CUTOFF-timedelta(seconds=1))
        picked=report(DAY,CUTOFF,self.c(view),lambda _:self.fail("do not replace good canonical"))
        self.assertEqual((picked[0],picked[1][0]["data_commit"]),("canonical",self.r.c0["commit"]))

    def test_dated_fallback_keeps_all_four_tables_three_pngs_and_partial_warning(self):
        dated,_=self.dated()
        kind,result,reasons=report(DAY,CUTOFF,self.c(self.guard_view),dated)
        self.assertEqual(kind,"dated")
        self.assertEqual(reasons,(("canonical","ValueError"),))
        data,assets=result
        self.assertEqual(data["calculated"]["official_hazards"]["cities"]["tokyo_minato"]["status"],"unassessed")
        self.assertEqual(data["source_status"]["official_hazard"]["status"],"partial")
        self.assertCountEqual([x[0] for x in assets],
                [f"table{i}" for i in range(1,5)]+["chart","chart_aifs","chart_official"])
        self.assertTrue(all(x[3]==f.PNG for x in assets if x[0].startswith("chart")))

    def test_late_dated_publication_and_corrupt_chart_cannot_yield_payload(self):
        dated, data=self.dated()
        self.assertEqual(report(DAY,CUTOFF,lambda _:None,
                     lambda at:dated(at,CUTOFF+timedelta(seconds=1)))[0],"existing_rescue")
        data["chart_official.png"]=b"corrupt"
        self.assertEqual(report(DAY,CUTOFF,lambda _:None,dated)[0],"existing_rescue")

    def test_early_report_never_reads_late_snapshot(self):
        fails=lambda _:self.fail("report not due")
        self.assertEqual(report(DAY,GUARD,fails,fails)[0],"not_due")
        view=View(self.reader.checked_tip(),CUTOFF+timedelta(seconds=1))
        self.assertEqual(report(DAY,CUTOFF+timedelta(seconds=9),self.c(view),
                     lambda _:None)[0],"existing_rescue")

    def test_dated_prepare_after_snapshot_time_is_not_accepted(self):
        dated,_=self.dated(-2)
        self.assertEqual(report(DAY,CUTOFF,lambda _:None,
                                lambda at:dated(at,CUTOFF-timedelta(minutes=6)))[0],
                         "existing_rescue")
