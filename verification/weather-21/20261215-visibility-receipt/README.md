# Weather #21: immutable canonical visibility receipt prototype

This is isolated evidence, not a deployed producer, receipt ledger, backup guard, or report entry-point change. No provider or hosted workflow was contacted. The test readiness predicate is synthetic, not a replacement for the separately developed numerical/core-product policy.

## Reproduce

1. Obtain exact `scripts/read_bundle.py` from main collector commit `366fe88e146486d736932ff45f2b1b307ca4a2e9`, blob `b79994c98de6c5d62487254cc60218e51c568731`, in an otherwise empty directory with these files. The included minimal collect module matches the exact reader imports, not the production collector.
2. Run `python3 adapt-reader.py` to verify the baseline blob and generate a reader that accepts an optional byte loader. Its default behavior is unchanged. 
3. Run `python3 test_edition_visibility.py`. It makes real disposable Git commits and materializes exact immutable commit files for independent file-URL readback, without using the writer's worktree. The clock is injected in tests, not evidence about a live edition. All 15 cases should pass.

## Result and limits

A qualifying observation requires matching exact manifest bytes, nondecreasing collection/preparation/observation timestamps inside the three-hour JST edition window, and a successful read of every advertised canonical file before stamping observation completion. Selection verifies the pinned bytes again and invokes a separate readiness policy, allowing a previously qualified complete candidate to survive a newer late, incomplete, or unreadable head. Cases cover a timestamp carried by an unrelated head, a backdated authored commit, exact cutoff/lower boundaries, source read crossing the cutoff, altered receipt and corrupt companion. A match does not prove first publication; it proves availability at an observation from a trusted independent collector. Candidate observes an already-specified SHA and does not itself prove it was reachable from the approved publication ref, supply data behind unchanged historical no-receipt runs, or certify provider completeness.

Still open: trusted writer and storage/lookup for edition receipts, accepted branch lineage, atomic concurrent publication reconciliation, compatibility and freshness of the protected dated-recovery path, and actual backup/06:00 report integration. A source read finishing after cutoff must never be backdated even if manifest, commit or Actions artifact timestamps are earlier.
