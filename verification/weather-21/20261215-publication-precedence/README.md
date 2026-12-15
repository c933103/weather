# Weather #21 exact-source shadow precedence and release test delta

This is a bounded only-read test adapter to the repository, not the active
publisher nor the 05:06/06:00 tasks. Use the Weather repository at exact main
366fe88e146486d736932ff45f2b1b307ca4a2e9 with its scripts on PYTHONPATH.
Run `PYTHONPATH=/path/to/weather/scripts python -m unittest -v test_publication_precedence`
and strip wall time before comparing policy-replay.log. Every dataset is
synthetic, and each simulated concurrent writer pushes to a disposable Git
remote. No provider or real edition is contacted.

Twelve new parity/control tests verify the shadow decisions. In particular:
- Two current prepared snapshots with different charts or usable warning
  coverage can be incomparable. Same-edition recency alone does not authorize
  a downgrade. Preserve alternatives as noncanonical if and when production
  handoff storage asks for this.
- Verified physical product shape and bytes matter separately. A correctly
  hashed fake chart does not confer a complete artifact.
- A real rejected fast-forward attempt is reconciled against the actual
  competing Git branch. The previous 'publish' decision can become 'retain'
  after the concurrent signer/writer published richer verified content.
- A separately timed immutable readback, not the Git author/committer time,
  is necessary to claim an on-time observed snapshot.

This shadow warning comparison uses only validated prepared status fields,
not independent confirmation of official hazard validity beyond what the
calculation carries. It neither changes nor substitutes for live reporting.

Separate production candidate, PR #65 head
fb698c42685512c32349bacc4b8e88ad26a96614: narrows the fix to an intact complete
numerical core versus a same-edition incomplete replacement. The 31 actual
publisher/guard tests passed locally. The identical 332-test suite was tried
for exact-main code + the same updated tests and the PR candidate; listed
remaining failures/errors are the same (7+22; host missing ecCodes/Rscript),
and the four difference controls fail only on baseline. Hosted CI and exact
Codex review required. No optional-policy or scheduler edits are in that PR.
