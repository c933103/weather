# WNP handoff: reciprocal data-branch contention replay

This is local repository evidence, not a workflow change. At exact Weather main
35375bd3b385dfe4e7e249d1978ec35dcdcd85bf, restore
.github/workflows/wnp-watch-sources.yml to workflow.yaml (blob
e45bbcd1bfb47ad4e48f063871c0837dfa5de208), and
scripts/wnp_watch_handoff.py alongside this verifier (blob
6819c694a3d0e8639491858fd207e7da4b6928b4). Run python3 replay_wnp.py.
Requires Git, Python 3 and a worktree-capable temporary directory. No hosted
token, provider call, workflow dispatch or VM state is needed.

The replay extracts the actual publish step; its temporary path is
parameterized for isolation, and a second ordinary Git client writes to a
bare local remote immediately before the first publisher's final push.
Collector evidence is fixture input, with an independently copied artifact
analogue: it is not proof of hosted upload behavior. JSON and gzip readback
at the same ref bind compressed and raw sizes/hashes and the originating
run ID/attempt to that collected evidence. Archive existence alone does not
advance the dated WNP handoff.

One bounded probe reuses the already packed bytes on the verified forward
head if the prior WNP subtree is unchanged. A different WNP subtree is not
overwritten. Existing forecast and dated recovery paths are preserved. Four
tests cover no contention, original WNP rejection, forward retry and a
newer competing WNP pair; no production collision is alleged. JMA writes
data-kikikuru separately and is outside this race. The distinct 05:00 JST
dispatcher failure remains unresolved, and this WNP counterpart is not
included in the forecast-only implementation PR.
