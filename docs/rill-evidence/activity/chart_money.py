#!/usr/bin/env python3
"""S6/T4: evaluates the money chart's OWN transform (the `calculate` expressions of the SECOND custom chart in rill/dashboards/activity.yaml, parsed out of the file, not copied) in node on rows read as JSON from stdin
(currency, the four lifetime texts, and dep/wd/bet/win _whole/_hi/_lo whole numbers) and prints the rows with the displayed `dep_text`, `dep_life`, ... fields. The Vega expression language is JavaScript;
no float arithmetic on an amount is involved (the parts are whole numbers far below 2^53, the total is joined as text)."""
import json, subprocess, sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[3]
y = (ROOT / "rill/dashboards/activity.yaml").read_text()
parts = y.split("vega_spec: |\n")
body = parts[2]  # the second custom chart
lines = []
for l in body.split("\n"):
    if l.startswith("  - height") or (l and not l.startswith("            ")): break
    lines.append(l[12:])
spec = json.loads("\n".join(lines))
calcs = [(t["calculate"], t["as"]) for t in spec["transform"]]
JS = """const [calcs, rows] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const floor = Math.floor, slice = (s, a, b) => String(s).slice(a, b), replace = (s, re, r) => String(s).replace(re, r);
for (const d of rows) for (const [e, as] of calcs) d[as] = new Function('datum', 'floor', 'slice', 'replace', 'return (' + e + ')')(d, floor, slice, replace);
console.log(JSON.stringify(rows));"""
rows = json.load(sys.stdin)
print(subprocess.check_output(["node", "-e", JS], input=json.dumps([calcs, rows]), text=True))
