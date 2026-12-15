# Weather #21: exact 05:05 guard diagnostic and 05:06/06:00 shadow handoff

Evidence only. No hosted workflow, production Git ref, timetable, reporting
route or publication was changed. Every transport fixture is a disposable
file:// bare Git repository, every weather byte is synthetic, and no provider
or credentials are used. The mock report returns verified product bytes; it
does not assert native image rendering. Replays are deliberately zoned.

Run: python -m unittest -v test_edition_visibility test_receipt_ledger test_remote_ledger test_shadow_handoff test_published_guard_core
The candidate is for comparison only. backup_guard.py, publish_data.py,
dated_recovery.py and read_bundle.py are copied from Weather main
366fe88e146486d736932ff45f2b1b307ca4a2e9, with exact blobs:
backup_guard.py 6c7fd1a5bda8df1a13bd3ac72a66c44c5ef92717;
publish_data.py 30ac721c6ce57ea92bb70ba5bf23d3f2ca96910f;
dated_recovery.py b8c4503813178222def21a56ff9d82c514e92e62;
read_bundle.py b79994c98de6c5d62487254cc60218e51c568731.
collect.py is a fixture-only shim (JST, UTC, names, ISO parsing); it is not
the collector. The earlier diagnostic read_bundle_candidate adapter adds only
a per-read transport parameter. Prior evidence remote 8a321083ecc2ebc5e8388379f7c637ca197c13e7.

## Exact hosted guard reproduction and minimal policy control

The existing 05:05 backup checks the report date, window, plausibility,
manifest, byte integrity, JSON/provenance and advertised products before
it suppresses collection. It only checks the type of quality.ready; a
byte-valid bundle with core_24h_ready=false still suppresses the backup.
The collector explicitly distinguishes a numerical shortfall from incomplete
optional sources. Its workflow retains and can publish partial files even
when collection ultimately fails. With an actual isolated remote/readback,
the minimal change keeps backup available on false/missing core readiness
without rerunning merely because overall quality is false with core ready.
This is not proof this caused a specific missed edition. Before shipping,
test canonical no-downgrade on same-edition retries; current hosted publish
does not apply the local same-date older-collection check and it cannot
use this guard change alone as protection against replacing better data.
Also determine the current policy for independently sufficient dated recovery.

## Existing Dot entry-point shadow comparison

A verified 05:06 capture can inform that decision, but no receipt observed
after that capture can be retroactively used to suppress required fallback.
An active eligible run and an existing independently confirmed sufficiently
complete publication are independent duplicate controls. A missing or broken
experimental receipt does not veto a decisive legacy check. Unknown
production state is not silently relabelled missing. The dry guard merely
classifies eligibility before the report cutoff; no action calls.

At 06:00, a verified canonical bundle wins; otherwise the unchanged dated
parser re-verifies the exact candidate's manifest, date, window and attachment
bytes and keeps explicitly unassessed hazard status. Late capture, late
preparation relative to capture, or wrong chart bytes are not on-time
evidence. Existing rescue remains available. This strict evidence mode is
not an instruction to suppress live delivery or recovery when checkpoint
observability is unavailable.

The next integration must bind the data and ledger refs to the intended
authenticated remotes, capture actual read completion and retain a separately
observed cutoff snapshot. Existing production publisher and 05:06/06:00
tasks still use their current settings. Also exercise concurrent same-day
writer precedence and replay fixed deadlines with the official runner.
