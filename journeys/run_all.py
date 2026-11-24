#!/usr/bin/env python3
"""Run journeys: all categories, or `--category hlt,aut`. Exit 0 only if every journey exits 0.

Each journey is `journeys/<category>/<nn>-<slug>/journey.py`, run as its own process with a shared
E2E_RUN_ID, so one run writes `results/<run-id>.jsonl` (one row per check), one evidence file per journey
and `results/<run-id>.summary.md`, which names the wallet commit. A journey process that exits non-zero
without a FAIL row (crash, kill, import error) gets a `FAIL journey aborted` row from here; rows it wrote
earlier are kept.

Every invocation, with or without `--category`, ends with the INV journey (journeys/inv, run once and last, even when
`inv` is named in the list): INV-01..INV-04 over the whole lab database and INV-05 over the model totals of the
journeys of that same run (design.md:276; D-W19, ANSWER-7). INV rows are additional to the category's own counts and are
reported on their own line. A run of categories that write no model totals (e.g. `--category hlt`) skips INV-05 with a
NOTE; INV-05 run on its own, with no run, FAILS.

Environment is passed through to the journeys. The AUT journey needs
`export E2E_DATABASE_URL=<url of the lab database>` (no default; without it its database checks FAIL).
Optional: E2E_EVIDENCE_ROOT (evidence under <root>/<category>/<journey>/evidence), E2E_RESULTS_DIR.
`--selfcheck` runs the runner's own regression check on throw-away journeys (no wallet needed).
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault(
    "WALLET_DIR",
    "/Users/bogdanmitdev/Developer/dragoon-cto-2/worktrees/dragon/dragoon-wallet/qa-wallet-e2e-lab",
)

from harness import settings
from harness.evidence import Evidence

JOURNEYS = ROOT / "journeys"


def ordered(cats: list[str]) -> list[str]:
    """Each category once, in the given order, then INV exactly once and last (it checks the whole database and reads the
    model files of the other journeys of the run), whether or not the list names it."""
    return [c for c in dict.fromkeys(cats) if c != "inv"] + ["inv"]


def discover(categories: list[str] | None) -> list[Path]:
    cats = ordered(categories or sorted(p.name for p in JOURNEYS.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))))
    found = []
    for cat in cats:
        scripts = (
            sorted((JOURNEYS / cat).glob("*/journey.py"))
            if (JOURNEYS / cat).is_dir()
            else []
        )
        if not scripts:
            sys.exit(
                f"run_all: no journeys for category {cat!r} (rule 6: nothing is skipped silently)"
            )
        found += scripts
    return found


def read_rows(path: Path) -> list[dict]:
    return (
        [json.loads(line) for line in path.read_text().splitlines()]
        if path.exists()
        else []
    )


def record_abort(
    script: Path,
    code: int,
    rows: list[dict],
    run_id: str,
    commit: str,
    results_dir: Path,
) -> None:
    """Rule 8 for a process that died: keep its earlier rows, add FAIL journey aborted, write the evidence."""
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    ev_dir = (
        Path(root) / script.parent.parent.name / script.parent.name / "evidence"
        if root
        else script.parent / "evidence"
    )
    ev = Evidence(
        script.parent.parent.name.upper(),
        script.parent.name,
        rows[-1]["scenario_id"] if rows else "RUNNER",
        evidence_dir=ev_dir,
        results_dir=results_dir,
        run_id=run_id,
        wallet_commit=commit,
        quiet=True,
    )
    ev.rows = list(
        rows
    )  # evidence file shows the earlier checks too; the jsonl already has them
    ev.crash(RuntimeError(f"journey process exited {code} without a FAIL row"))
    ev.finish()
    print(f"FAIL journey aborted -- {script.parent.name} exited {code}", flush=True)


def run(scripts: list[Path], results_dir: Path) -> tuple[int, str]:
    run_id = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
    commit = settings.wallet_commit()
    ran = ",".join(dict.fromkeys(s.parent.parent.name for s in scripts))
    env = {**os.environ, "E2E_RUN_ID": run_id, "E2E_RESULTS_DIR": str(results_dir), "E2E_RUN_CATEGORIES": ran}
    results_path = results_dir / f"{run_id}.jsonl"
    print(f"run {run_id} wallet_commit {commit}: {len(scripts)} journeys", flush=True)

    failed = []
    for script in scripts:
        journey = script.parent.name
        code = subprocess.run(
            [sys.executable, str(script)], env=env, check=False
        ).returncode
        if code != 0:
            mine = [r for r in read_rows(results_path) if r["journey"] == journey]
            if not any(r["status"] == "FAIL" for r in mine):
                record_abort(script, code, mine, run_id, commit, results_dir)
            failed.append(f"{script.parent.parent.name}/{journey}")

    counts = Counter(r["status"] for r in read_rows(results_path))
    line = (
        f"SUMMARY run={run_id} wallet_commit={commit} journeys={len(scripts)} failed={len(failed)} "
        + " ".join(
            f"{s}={counts.get(s, 0)}"
            for s in ("PASS", "FAIL", "KNOWN", "FIXED", "NOTE")
        )
    )
    by_cat = {}
    for r in read_rows(results_path):
        by_cat.setdefault(r["category"], Counter())[r["status"]] += 1
    for cat, c in by_cat.items():
        print(f"{'INV' if cat == 'INV' else 'CATEGORY ' + cat}: " + ", ".join(f"{c.get(s, 0)} {s}" for s in ("PASS", "KNOWN", "FIXED", "FAIL")), flush=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / f"{run_id}.summary.md").write_text(
        f"# Run {run_id}\n\n- wallet_commit: {commit}\n- journeys: {len(scripts)}\n"
        f"- failed journeys: {', '.join(failed) or 'none'}\n- checks: {dict(counts)}\n\n{line}\n"
    )
    print(line, flush=True)
    return (1 if failed else 0), run_id


FAKE = """import os, sys
sys.path.insert(0, {root!r})
from harness.evidence import Evidence
ev = Evidence("ZZZ", "{name}", "ZZZ-01", evidence_dir=os.environ["E2E_EVIDENCE_ROOT"], results_dir=os.environ["E2E_RESULTS_DIR"],
              run_id=os.environ["E2E_RUN_ID"], wallet_commit="selfcheck", quiet=True)
ev.check("1 first check passes", True)
{tail}
"""


def selfcheck() -> int:
    """Mocked regression: a journey killed after a PASS must still yield FAIL journey aborted and exit 1."""
    global JOURNEYS
    saved = JOURNEYS
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        JOURNEYS = tmp / "journeys"
        cases = {
            "01-killed": "os._exit(9)",
            "02-failed-itself": 'ev.check("2 bad", False); sys.exit(ev.finish())',
        }
        for name, tail in cases.items():
            d = JOURNEYS / "zzz" / name
            d.mkdir(parents=True)
            (d / "journey.py").write_text(
                FAKE.format(root=str(ROOT), name=name, tail=tail)
            )
        d = JOURNEYS / "inv" / "01-fake-inv"  # every run ends with the INV journey, exactly once, last
        d.mkdir(parents=True)
        (d / "journey.py").write_text(FAKE.format(root=str(ROOT), name="01-fake-inv", tail="sys.exit(ev.finish())"))
        os.environ["E2E_EVIDENCE_ROOT"] = str(tmp / "ev")
        try:
            code, run_id = run(discover(["zzz"]), tmp / "results")
        finally:
            JOURNEYS = saved
            os.environ.pop("E2E_EVIDENCE_ROOT")
        rows = read_rows(tmp / "results" / f"{run_id}.jsonl")
        by = {
            j: [(r["status"], r["check_name"]) for r in rows if r["journey"] == j]
            for j in cases
        }
        assert code == 1, f"exit {code}"
        order = [r["journey"] for r in rows]
        assert order[-1] == "01-fake-inv" and order.count("01-fake-inv") == 1 and order.index("01-fake-inv") > order.index("02-failed-itself"), order
        assert by["01-killed"] == [
            ("PASS", "1 first check passes"),
            ("FAIL", "journey aborted"),
        ], by
        assert by["02-failed-itself"] == [
            ("PASS", "1 first check passes"),
            ("FAIL", "2 bad"),
        ], by
        md = (
            tmp / "ev" / "zzz" / "01-killed" / "evidence" / f"{run_id}.md"
        ).read_text()
        assert "PASS 1 first check passes" in md and "FAIL journey aborted" in md, md
        assert "FAIL=2" in (tmp / "results" / f"{run_id}.summary.md").read_text()
    # INV-05 precision and logic, cause matching: throw-away data, no wallet needed (run as its own process)
    subprocess.run([sys.executable, str(ROOT / "journeys" / "inv" / "01-invariants" / "journey.py"), "--selftest"], check=True)
    assert ordered(["inv", "wal", "inv", "cbk", "wal"]) == ["wal", "cbk", "inv"], "inv is not last and once"
    assert ordered(["aut", "inv"]) == ["aut", "inv"] and ordered(["inv"]) == ["inv"], "inv named alone or last is run once"
    assert ordered(["gpl"]) == ["gpl", "inv"] and ordered(["inv", "wal"]) == ["wal", "inv"], "inv is added to every run, once, last"
    print(
        "selfcheck ok: kill after a PASS records FAIL journey aborted, keeps earlier rows, writes evidence; inv runs last and once"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--category",
        help="comma-separated category folders, e.g. hlt,aut (default: all)",
    )
    ap.add_argument(
        "--selfcheck",
        action="store_true",
        help="run the runner's regression check and exit",
    )
    args = ap.parse_args(argv)
    if args.selfcheck:
        return selfcheck()
    cats = (
        [c.strip().lower() for c in args.category.split(",") if c.strip()]
        if args.category
        else None
    )
    results_dir = Path(os.environ.get("E2E_RESULTS_DIR") or ROOT / "results")
    return run(discover(cats), results_dir)[0]


if __name__ == "__main__":
    sys.exit(main())
