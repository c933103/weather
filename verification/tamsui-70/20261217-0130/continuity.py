import argparse
import hashlib
import json
from bisect import bisect_left
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

H, L = "滿潮", "乾潮"
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)

def read(path, data_id, id_tag, ident):
    root = ET.parse(path).getroot()
    assert root.findtext("{*}Dataid") == data_id
    (station,) = [s for s in root.findall(".//{*}Location") if s.findtext("{*}" + id_tag) == ident]
    events = []
    days = Counter()
    for day in station.findall("./{*}TimePeriods/{*}Daily"):
        date = day.findtext("{*}Date")
        for rel in day.findall("{*}Time"):
            t = datetime.fromisoformat(rel.findtext("{*}DateTime"))
            assert t.date().isoformat() == date
            assert t.utcoffset() == 8 * HOUR
            kind = rel.findtext("{*}Tide")
            assert kind in (H, L)
            heights = tuple(int(rel.findtext("./{*}TideHeights/{*}" + field))
                            for field in ("AboveTWVD", "AboveLocalMSL", "AboveChartDatum"))
            days[date] += 1
            events.append((t, kind, heights))
    assert all(a[0] < b[0] and a[1] != b[1] for a, b in zip(events, events[1:]))
    return events, {"sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                    "data_id": data_id,"station":ident,"lat":station.findtext("{*}Latitude"),
                    "lon":station.findtext("{*}Longitude"), "sent":root.findtext("{*}Sent"),
                    "start":root.findtext(".//{*}Temporal/{*}StartTime"),
                    "end":root.findtext(".//{*}Temporal/{*}EndTime"),
                    "events":len(events),"days_by_event_count":dict(sorted(Counter(days.values()).items())),
                    "minimum_adjacent_minutes":min((b[0]-a[0])//MINUTE for a,b in zip(events,events[1:])),
                    "maximum_adjacent_minutes":max((b[0]-a[0])//MINUTE for a,b in zip(events,events[1:])),
                    "minimum_adjacent_missing_pair_minutes":min((events[i+3][0]-events[i][0])//MINUTE for i in range(len(events)-3))}

def passes(events, start, end, horizon_start, horizon_end):
    if not horizon_start <= start < end <= horizon_end:
        return False
    # Use genuine neighbouring events, not clipped dates, when they are supplied in the validity window.
    left = next((e for e in reversed(events) if e[0] < start), None)
    right = next((e for e in events if e[0] >= end), None)
    within = [e for e in events if start <= e[0] < end]
    if not within:
        return False
    chain = ([left] if left else []) + within + ([right] if right else [])
    if any(not (a[0] < b[0] <= a[0] + 12*HOUR) or a[1] == b[1] for a,b in zip(chain,chain[1:])):
        return False
    # Without an upstream/downstream event, the declared edge only supplies a lower bound on a gap.
    return (left is not None or within[0][0] - horizon_start <= 12*HOUR) and (
        right is not None or horizon_end - within[-1][0] <= 12*HOUR)

def window_tests(events, start, end):
    valid = [e for e in events if start <= e[0] < end]
    report = Counter()
    times = [e[0] for e in valid]
    t = start
    while t + timedelta(days=1) <= end:
        finish = t + timedelta(days=1)
        assert passes(valid, t, finish, start, end)
        report["clean_24h_windows"] += 1
        first, stop = bisect_left(times,t), bisect_left(times,finish)
        for j in range(max(first-1,0),min(stop,len(valid)-1)):
            label = "boundary_pair" if j in (0,len(valid)-2) else "interior_pair"
            report[label+"_tests"] += 1
            # Only the first surviving event on either side is needed.
            low, high = max(0,first-3), min(len(valid),stop+3)
            if passes(valid[low:j]+valid[j+2:high],t,finish,start,end):
                report[label+"_undetected"] += 1
        t += HOUR
    return {**report, "boundary_pair_undetected": report["boundary_pair_undetected"],
            "interior_pair_undetected": report["interior_pair_undetected"]}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("monthly")
    ap.add_argument("annual")
    args = ap.parse_args()
    monthly, m = read(args.monthly,"F-A0021-001","LocationId","65000100")
    annual, a = read(args.annual,"F-A0023-001","StationID","1102")
    for events,meta in ((monthly,m),(annual,a)):
        start,end = (datetime.fromisoformat(meta[k]) for k in ("start","end"))
        meta["window_replay"] = window_tests(events,start,end)
        meta["events_inside_validity"] = sum(start <= e[0] < end for e in events)
        meta["events_at_or_after_exclusive_end"] = sum(e[0]>=end for e in events)
    lo = max(datetime.fromisoformat(m["start"]),datetime.fromisoformat(a["start"]))
    hi = min(datetime.fromisoformat(m["end"]),datetime.fromisoformat(a["end"]))
    pairs=[]
    for t,k,vals in monthly:
        if lo <= t < hi:
            u,kk,vv = min(annual,key=lambda e:abs(e[0]-t))
            assert k == kk and abs(u-t)<HOUR
            pairs.append((int((u-t)/MINUTE),tuple(y-x for x,y in zip(vals,vv))))
    print(json.dumps({"district":m,"annual_station":a,"overlap":{"pairs":len(pairs),
          "time_delta_minutes_annual_minus_monthly":dict(sorted(Counter(x[0] for x in pairs).items())),
          "height_differences_cm_ranges":[[min(v[i] for _,v in pairs),max(v[i] for _,v in pairs)] for i in range(3)],
          "identical_all_datums_and_time":sum(dt==0 and ds==(0,0,0) for dt,ds in pairs)}},
          ensure_ascii=False,indent=2))
if __name__ == "__main__":
    main()
