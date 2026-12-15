# Weather #21: confirm a same-edition hosted retry can make the result worse

The exact main publisher (blob 30ac721c6ce57ea92bb70ba5bf23d3f2ca96910f)
accepted a new hosted bundle with failed core quality and moved synthetic data
from the intact earlier bundle with complete core to that partial bundle.
This uses the publisher CLI, real Git commits/worktree/fetch/push and fresh
readback against a disposable file:// bare remote. No live providers, reporting
or credentials were used. The source retains real partial data as useful;
the fault reproduced is replacing a more usable canonical bundle, not saving
partials. Existing raw Actions artifact retention is not changed, by this
evidence or by the prototype.

The separate probe keeps the verified older core when the new hosted bundle
is partial, does not defend an older corrupt bundle merely because its
manifest says ready, and accepts a core-ready replacement for older incomplete
core. This is not sufficient for deployment. It does not compare prepared or
visible time, ancillary product tradeoffs, or missing/expired staged output,
and does not prescribe how to persist partial hosted output as dated recovery.
Before proposing a production PR, cover concurrent hosted/local publishers,
a newer core-ready candidate with less optional coverage, and a quality claim
whose exact chart/table bytes cannot be read. Reuse the normal existing
approval, exact-head review and hosted test path. Neither the 05:05 guard
nor publisher/main was modified.
