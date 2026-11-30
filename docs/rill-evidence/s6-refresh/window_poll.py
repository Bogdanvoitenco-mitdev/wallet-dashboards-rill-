#!/usr/bin/env python3
"""S6/T5: read-only fine-grained poll of model tables through the resolver API (resolver sql, connector duckdb, `select count(*)`): which model layer has a window in which the table does not exist while it is refreshed?
usage: window_poll.py SECONDS table [table ...]  -> prints, per table, the polls, the errors and the error windows (first/last time of each run of consecutive errors)."""
import json, sys, time, urllib.request
import os
URL = os.environ.get("RILL_URL", "http://127.0.0.1:9009") + "/v1/instances/default/query/resolver"
def q(t):
    b = json.dumps({"resolver": "sql", "resolverProperties": {"sql": f"select count(*) as n from {t}", "connector": "duckdb"}}).encode()
    try:
        json.load(urllib.request.urlopen(urllib.request.Request(URL, data=b, headers={"content-type": "application/json"}), timeout=30)); return None
    except Exception as e:
        return (getattr(e, "read", lambda: b"")() or str(e).encode()).decode(errors="replace")[:120]
secs = float(sys.argv[1]); tabs = sys.argv[2:]; end = time.time() + secs; polls = {t: 0 for t in tabs}; errs = {t: [] for t in tabs}
while time.time() < end:
    for t in tabs:
        polls[t] += 1; r = q(t)
        if r: errs[t].append((time.time(), r))
    time.sleep(0.05)
for t in tabs:
    runs = []
    for ts, m in errs[t]:
        if runs and ts - runs[-1][1] < 1.5: runs[-1][1] = ts
        else: runs.append([ts, ts, m])
    print(f"{t:22s} polls={polls[t]:5d} errors={len(errs[t]):4d} windows={len(runs)}", " ".join(f"[{time.strftime('%H:%M:%S', time.gmtime(a))}+{b-a+0.1:.1f}s]" for a, b, _ in runs))
    if runs: print("   e.g.", runs[0][2].replace("\n", " ")[:110])
