"""Replay dated 06:00 JST report windows against one official district issuance."""
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from continuity import HOUR, passes, read

DAY = timedelta(days=1)
LIMIT = 12 * HOUR  # exploratory, not a production threshold

def qualify(events, start, stop, lower, upper, sent):
    if not lower <= start < stop <= upper:
        return "outside_validity", []
    if sent > start:
        return "issued_after_edition_start", []
    effective = [e for e in events if lower <= e[0] < upper]
    before = next((e for e in reversed(effective) if e[0] < start), None)
    after = next((e for e in effective if e[0] >= stop), None)
    within = [e for e in effective if start <= e[0] < stop]
    if before is None or after is None:
        return "unbracketed", []
    chain = [before, *within, after]
    if len({e[1] for e in within}) < 2 or any(
        not (a[0] < b[0] <= a[0] + LIMIT) or a[1] == b[1]
        for a, b in zip(chain, chain[1:])
    ):
        return "broken_sequence", []
    return "qualified", within

def main():
    events, metadata = read(Path(__file__).with_name("district-65000100.xml"),
                            "F-A0021-001", "LocationId", "65000100")
    lower, upper, sent = (datetime.fromisoformat(metadata[k]) for k in ("start","end","sent"))
    valid = [e for e in events if lower <= e[0] < upper]
    models = {
        "hourly_start_24h": [lower + i * HOUR for i in range(int((upper-lower-DAY)/HOUR)+1)],
        "scheduled_0600_JST_24h": [lower + 5 * HOUR + i * DAY for i in range(31)],
    }
    result = {}
    for mode, starts in models.items():
        stats = Counter()
        clean_unqualified = []
        old_edge_slips = Counter()
        for start in starts:
            stop = start + DAY
            disposition, expected = qualify(events, start, stop, lower, upper, sent)
            stats["clean_" + disposition] += 1
            if disposition != "qualified":
                clean_unqualified.append({"start_local": start.isoformat(), "reason": disposition})
                continue
            assert expected == [e for e in valid if start <= e[0] < stop]
            stats[f"clean_{len(expected)}_extrema"] += 1
            for n in (1,2):
                for i in range(len(valid)-n+1):
                    removed = valid[i:i+n]
                    if not any(start <= e[0] < stop for e in removed):
                        continue
                    modified = valid[:i] + valid[i+n:]
                    outcome, _ = qualify(modified, start, stop, lower, upper, sent)
                    if passes(modified,start,stop,lower,upper):
                        old_edge_slips[str(n)] += 1
                    assert outcome != "qualified", (start,i,n)
                    stats[f"missing_{n}_{outcome}"] += 1
        result[mode] = {"counts": dict(stats), "clean_unqualified": clean_unqualified,
                        "permissive_missing_event_acceptance_in_these_windows": dict(old_edge_slips)}
    # Include the inclusive start / exclusive end extraction semantics explicitly.
    t = valid[1][0]
    finish = valid[5][0]
    kind, bounded = qualify(events, t, finish, lower, upper, sent)
    assert kind == "qualified" and [e[0] for e in bounded] == [e[0] for e in valid[1:5]]
    check = lower + 46 * HOUR
    kind, _ = qualify(events, check, check + DAY, lower, upper, check + timedelta(seconds=1))
    assert kind == "issued_after_edition_start"
    # A row past the publisher validity cannot qualify an otherwise unbracketed edition.
    assert len(events)-len(valid) == 4
    final_start = upper - DAY
    assert qualify(events,final_start,upper,lower,upper,sent)[0] == "unbracketed"
    print(json.dumps({"product":metadata, "candidate_gap_minutes":720,
                      "results":result}, ensure_ascii=False, indent=2))
if __name__ == "__main__":
    main()
