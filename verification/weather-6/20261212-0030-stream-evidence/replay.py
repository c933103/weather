"""Offline readback of the public ECMWF 18 UTC stream-divergence evidence."""
import collections
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).parent
DATE = (2026, 12, 11, 18, 0)
PATTERN = re.compile(r"\d{2}[A-Z]")
def decode(stream):
    path = ROOT / f"20261211180000-144h-{stream}-tf.bufr"
    raw = path.read_bytes()
    frames = 0
    i = 0
    while i < len(raw):
        assert raw[i:i+4] == b"BUFR" and raw[i+7] == 4
        end = i + int.from_bytes(raw[i+4:i+7], "big")
        assert i+12 <= end <= len(raw) and raw[end-4:end] == b"7777"
        frames += 1
        i = end
    dump = subprocess.check_output(["bufr_dump", "-j", "f", str(path)])
    seq = json.loads(dump)["messages"]
    starts = [i for i, record in enumerate(seq)
              if record["key"] == "stormIdentifier" and
              PATTERN.fullmatch(str(record.get("value") or ""))]
    records = {}
    for left, right in zip(starts, starts[1:] + [len(seq)]):
        group = seq[left:right]
        h = {x["key"]: x["value"] for x in group[:10]}
        name = h["longStormName"].strip()
        sid = h["stormIdentifier"]
        assert tuple(h[k] for k in ("year", "month", "day", "hour", "minute")) == DATE
        assert sid not in records
        member = h["ensembleMemberNumber"]
        members = member if isinstance(member, list) else [member]
        assert len(set(members)) == len(members)
        def values(v):
            if isinstance(v, list):
                assert len(v) == len(members)
                return v
            return [v] * len(members)
        horizon = 0
        centres = collections.defaultdict(set)
        analyses = collections.defaultdict(set)
        for i, x in enumerate(group):
            if x["key"] == "timePeriod":
                horizon = x["value"]
            if x["key"] != "meteorologicalAttributeSignificance":
                continue
            lat, lon = group[i+1:i+3]
            assert lat["key"] == "latitude" and lon["key"] == "longitude"
            for m, code, a, b in zip(members, values(x["value"]), values(lat["value"]), values(lon["value"]), strict=True):
                if a is None or b is None:
                    continue
                if horizon and code == 1:
                    centres[horizon].add(m)
                if not horizon and code in (1,4,5):
                    analyses[code].add((a,b))
        records[sid] = dict(name=name, member_count=len(members),
                            first_6h_centres=len(centres.get(6, ())), forecast_hours=sorted(centres), last_centre_hour=max(centres, default=None),
                            initial_reference=sorted(analyses[1]) if 1 in analyses else [],
                            control_analysis=sorted(analyses[5]) if 5 in analyses else [])
    return dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(), message_frames=frames, tracks=records)

def main():
    result = {s: decode(s) for s in ("oper", "enfo")}
    for s in ("oper", "enfo"):
        assert result[s]["tracks"]["04S"]["first_6h_centres"] > 0
        assert result[s]["tracks"]["06B"]["name"] == "KAANI"
        assert not any(k.endswith("W") and int(k[:2]) < 70 for k in result[s]["tracks"])
    assert result["oper"]["tracks"]["06B"]["first_6h_centres"] == 0
    assert result["enfo"]["tracks"]["06B"]["first_6h_centres"] == 35
    assert next(iter(result["oper"]["tracks"])) == "04S"
    assert next(iter(result["enfo"]["tracks"])) == "06B"
    print(json.dumps(result,sort_keys=True,indent=2))

if __name__ == "__main__":
    main()
