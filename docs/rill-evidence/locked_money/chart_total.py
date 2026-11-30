#!/usr/bin/env python3
"""S6/T2/A04: evaluates the age chart's OWN transform (the `calculate` expressions in rill/dashboards/locked_money.yaml, extracted from the file, not copied) on rows
{age_bucket, currency, active_locks, amt_whole, amt_hi, amt_lo} read as JSON from stdin and prints the same rows with the displayed `total_text` and `label`.
The Vega expression language is JavaScript; node runs each expression with datum, floor, slice and replace. No float arithmetic on the amount is involved: the three parts are whole numbers
(each far below 2^53) and the total is joined as text. Usage: echo '[{...}]' | chart_total.py"""
import json, re, subprocess, sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[3]
y = (ROOT / "rill/dashboards/locked_money.yaml").read_text()
body = y.split("vega_spec: |\n", 1)[1]
spec_lines = []
for l in body.split("\n"):
    if l.startswith("  - height") or (l and not l.startswith("            ")): break
    spec_lines.append(l[12:])
spec = json.loads("\n".join(spec_lines))
calcs = [(t["calculate"], t["as"]) for t in spec["transform"]]
JS = """const [calcs, rows] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const floor = Math.floor, slice = (s, a, b) => String(s).slice(a, b), replace = (s, re, r) => String(s).replace(re, r);
for (const d of rows) for (const [e, as] of calcs) d[as] = new Function('datum', 'floor', 'slice', 'replace', 'return (' + e + ')')(d, floor, slice, replace);
console.log(JSON.stringify(rows));"""
rows = json.load(sys.stdin)
out = subprocess.check_output(["node", "-e", JS], input=json.dumps([calcs, rows]), text=True)
print(out)
