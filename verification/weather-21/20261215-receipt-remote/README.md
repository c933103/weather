# Weather #21: real remote push races and pinned reader controls

Evidence only. Run beside the exact files carried in evidence directories
`20261215-visibility-receipt` and `20261215-receipt-ledger`: restore the pinned main
reader and run the prior adapter. Then run
`python -m unittest -v test_edition_visibility test_receipt_ledger test_remote_ledger`.
All Git transport here is confined to fresh `file://` bare remotes and multiple
independent local clients; no GitHub rule, publisher, guard, dispatch, report,
provider or live data was changed in the experiment.

A bounded reconciling writer pins the configured remote ledger tip to a supplied
trusted checkpoint, accepts only linear history of add-only, content-addressed
receipt entries, and sends an ordinary non-forced push. After a conflict, it
fetches and confirms an extension before retrying. A dropped acknowledgement
is simulated after a real successful push; a fresh readback confirms the commit
without sending the same action a second time. A missing ref or rejection
without progress fails closed instead of becoming a green report. The reader
selects among valid immutable receipts; an incomplete later bundle does not
displace an earlier qualified one. The same remote physically denies a rewrite
and deletion using receive settings in disposable test storage only.

The production gap remains real: a ledger hash does not authenticate its writer;
deployment still needs an independently authenticated remote/ref, authorized
observer and verified protection on the intended storage, safe checkpoint
advancement, bounded publish/retry/read timings, and integration with the
existing publisher/05:06 guard/06:00 edition and dated fallback. Capturing the
data tip, observing its immutable contents by cutoff and committing a receipt
are distinct operations. It is not enough to infer on-time publication from a
later successful read or solely a Git commit timestamp.
