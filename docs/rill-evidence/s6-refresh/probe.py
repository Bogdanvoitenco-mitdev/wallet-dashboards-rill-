#!/usr/bin/env python3
"""S6/T5: read-only probe of every canvas component query of the five demo dashboards (Ledger, Locked money, Security, Wallet activity, Wallets) through the running Rill's resolver API, no browser.
What it runs, per dashboard in rill/dashboards/ (the lab dashboards are explore files, not canvases, and are not probed):
  * every `metrics_sql` of every custom_chart, exactly as written in the canvas;
  * for every table and kpi_grid component the equivalent metrics_sql built from its metrics view, columns/measures and dimension_filters (the query the component sends, without the click/time filters).
Everything goes through POST /v1/instances/default/query/resolver (resolver metrics_sql): read-only, nothing is written, Rill is not restarted.
  probe.py --once                      one pass, prints one line per query
  probe.py --minutes M --every S       repeat every S seconds for M minutes, JSONL to --out, summary at the end; exit 1 on any error or any refresh-caused empty result
A result is an ERROR when the resolver returns an error. It is an EMPTY-AFTER-BASELINE when the first pass of the run returned rows and a later pass returns none (a refresh made it empty). Queries that are empty on the first pass
(for example a Mismatch filter of a healthy stand) are listed as expected-empty and are not counted."""
import argparse, glob, json, os, re, subprocess, sys, time, urllib.error, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
URL = os.environ.get("RILL_URL", "http://127.0.0.1:9009") + "/v1/instances/default/query/resolver"

def components(node, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("custom_chart", "table", "kpi_grid") and isinstance(v, dict): out.append((k, v))
            components(v, out)
    elif isinstance(node, list):
        for v in node: components(v, out)

def col(c): return c if isinstance(c, str) else c["name"]

def queries():
    qs = []
    for f in sorted(glob.glob(os.path.join(ROOT, "rill/dashboards/*.yaml"))):
        # no PyYAML in the project: the macOS ruby YAML loader turns the canvas into JSON (read-only)
        d = json.loads(subprocess.check_output(["ruby", "-ryaml", "-rjson", "-e", "puts JSON.generate(YAML.safe_load(File.read(ARGV[0])))", f], text=True))
        if not isinstance(d, dict) or d.get("type") != "canvas": continue
        name = os.path.basename(f)[:-5]; comps = []; components(d, comps); n = {}
        for kind, c in comps:
            n[kind] = n.get(kind, 0) + 1; label = f"{name}:{kind}{n[kind]}"
            if kind == "custom_chart":
                for i, q in enumerate(c.get("metrics_sql", [])): qs.append((f"{label}.{i}", name, q.strip()))
            elif kind == "table":
                where = f" WHERE {c['dimension_filters']}" if c.get("dimension_filters") else ""
                qs.append((label + " " + str(c.get("title", ""))[:40], name, f"SELECT {', '.join(col(x) for x in c['columns'])} FROM {c['metrics_view']}{where} LIMIT 500"))
            elif kind == "kpi_grid":
                where = f" WHERE {c['dimension_filters']}" if c.get("dimension_filters") else ""
                qs.append((label, name, f"SELECT {', '.join(col(x) for x in c['measures'])} FROM {c['metrics_view']}{where}"))
    return qs

def run(sql):
    body = json.dumps({"resolver": "metrics_sql", "resolverProperties": {"sql": sql}}).encode()
    t = time.time()
    try:
        r = json.load(urllib.request.urlopen(urllib.request.Request(URL, data=body, headers={"content-type": "application/json"}), timeout=60))
        return {"ok": True, "rows": len(r.get("data", [])), "ms": int((time.time() - t) * 1000)}
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors="replace")[:300]; return {"ok": False, "err": msg, "ms": int((time.time() - t) * 1000)}
    except Exception as e:
        return {"ok": False, "err": f"{type(e).__name__}: {e}"[:300], "ms": int((time.time() - t) * 1000)}

RES = os.environ.get("RILL_URL", "http://127.0.0.1:9009") + "/v1/instances/default/resources?kind="
def resource_errors(dashes, views):
    """Resource status of the demo canvases, their components and the metrics views they read (reconcileError of /resources): the data queries can pass while a resource is in error, e.g. a metrics view that was cancelled while a model refreshed.
    Returns [(dash, 'Kind/name', error)]; an unreachable API is itself reported as an error."""
    bad = []
    for kind in ("Canvas", "Component", "MetricsView"):
        try:
            rs = json.load(urllib.request.urlopen(RES + "rill.runtime.v1." + kind, timeout=30)).get("resources", [])
        except Exception as e:
            bad.append(("(api)", kind, f"{type(e).__name__}: {e}"[:200])); continue
        for r in rs:
            name = r["meta"]["name"]["name"]; err = r["meta"].get("reconcileError") or ""
            dash = name if kind == "Canvas" else name.split("--component-")[0] if kind == "Component" else views.get(name)
            if dash in dashes or (kind == "MetricsView" and name in views):
                if err: bad.append((dash if dash in dashes else views[name], f"{kind}/{name}", err[:200]))
    return bad

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--once", action="store_true"); ap.add_argument("--minutes", type=float, default=0); ap.add_argument("--every", type=float, default=20); ap.add_argument("--out", default="")
    a = ap.parse_args(); qs = queries(); base = {}; errs = []; empties = []; passes = 0; out = open(a.out, "w") if a.out else None
    end = time.time() + a.minutes * 60
    dashes = {x[1] for x in qs}; views = {}
    for _, dash, sql in qs:
        for v in re.findall(r"\bFROM\s+(\w+)", sql, re.I): views.setdefault(v, dash)
    rerrs = []
    while True:
        passes += 1; stamp = time.strftime("%H:%M:%S", time.gmtime())
        for label, dash, sql in qs:
            r = run(sql); rec = {"t": stamp, "pass": passes, "dash": dash, "q": label, **r}
            if out: out.write(json.dumps(rec, ensure_ascii=False) + "\n"); out.flush()
            if not r["ok"]: errs.append(rec)
            else:
                if label not in base: base[label] = r["rows"]
                elif base[label] > 0 and r["rows"] == 0: empties.append(rec)
            if a.once: print(f"{'OK ' if r['ok'] else 'ERR'} {label:60s} rows={r.get('rows', '-'):>4} {r['ms']:>5} ms {r.get('err', '')}")
        if a.once:
            for d, n, e in resource_errors(dashes, views): rerrs.append({"t": stamp, "dash": d, "q": n, "err": e}); print("ERR resource", n, e)
            break
        # between two query passes the resource status is polled every 5 s (an error window lasts about 35 s)
        t_next = time.time() + a.every
        while True:
            now = time.strftime("%H:%M:%S", time.gmtime())
            for d, n, e in resource_errors(dashes, views):
                rec = {"t": now, "pass": passes, "dash": d, "q": n, "ok": False, "err": e}; rerrs.append(rec)
                if out: out.write(json.dumps(rec, ensure_ascii=False) + "\n"); out.flush()
            if time.time() >= t_next: break
            time.sleep(5)
        if time.time() >= end: break
    exp = sorted(l for l, n in base.items() if n == 0)
    per = {}
    for r in errs + empties + rerrs: per[r["dash"]] = per.get(r["dash"], 0) + 1
    print("per dashboard (errors + empties):", {d: per.get(d, 0) for d in sorted({x[1] for x in qs})})
    print(f"resource errors (canvas, component, metrics view): {len(rerrs)}")
    print(f"passes={passes} queries={len(qs)} errors={len(errs)} empty_after_baseline={len(empties)} expected_empty={len(exp)} {exp}")
    for e in (errs + empties + rerrs)[:20]: print("  ", e["t"], e["q"], e.get("err", "EMPTY after a non-empty baseline"))
    sys.exit(1 if errs or empties or rerrs else 0)
main()
