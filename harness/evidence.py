"""Journey evidence: check / known / note, printed live; text evidence and result rows written to disk.

Tokens, keys and passwords are redacted from everything written or printed.
`--force-fail <check_no>` (see `from_argv`) turns that check into a FAIL for negative proofs.
"""

import json
import re
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from harness import settings

ROOT = Path(__file__).resolve().parent.parent

_SENSITIVE = (
    r"[\w-]*(?:password|passwd|secret|token|authorization|signature|private_key)"
)
_REDACTIONS = [
    (
        re.compile(r"-----BEGIN [A-Z ]+-----.*?-----END [A-Z ]+-----", re.DOTALL),
        "[REDACTED key]",
    ),
    (
        re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"),
        "[REDACTED jwt]",
    ),
    (re.compile(r"(?i)\bbearer\s+\S+"), "Bearer [REDACTED]"),
    # name, separator, then the WHOLE value: a quoted string (spaces allowed) or, unquoted, up to a
    # delimiter. Over-redacting an unquoted value that contains spaces is deliberate.
    (
        re.compile(
            rf"""(?i)(\b{_SENSITIVE}\b["']?\s*[:=]\s*)(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^,}}\]\n]+)"""
        ),
        r"\1[REDACTED]",
    ),
]


def classify(observations, clean: bool = True) -> str:
    """One outcome for all observations of a confirmed defect (JS-01, D-W19).

    observations: [(fixed, defect)], one pair per observation: `fixed` = it meets the approved card, `defect` = it is exactly the
    confirmed defect signature. `clean` is False when any other check of the defect's scenario failed (a non-200 read, a wrong balance, ledger or
    database row): then the answer is FAIL, never KNOWN or FIXED. KNOWN only when every observation is the signature, FIXED only when every one
    meets the card, FAIL for anything else: a mix, an empty list, or an observation that is both (ambiguous).
    """
    fixed = clean and bool(observations) and all(f for f, _ in observations)
    known = clean and bool(observations) and all(d for _, d in observations)
    return "FIXED" if fixed and not known else "KNOWN" if known and not fixed else "FAIL"


def redact(text) -> str:
    text = str(text)
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


class Evidence:
    def __init__(
        self,
        category: str,
        journey: str,
        scenario_id: str,
        *,
        evidence_dir: Path,
        results_dir: Path | None = None,
        run_id: str | None = None,
        wallet_commit: str | None = None,
        force_fail: int | None = None,
        quiet: bool = False,
    ):
        self.category, self.journey, self.scenario_id = category, journey, scenario_id
        self.run_id = (
            run_id or f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
        )
        self.started_at = datetime.now(UTC).isoformat()
        self.wallet_commit = wallet_commit or settings.wallet_commit()
        self.force_fail, self.quiet = force_fail, quiet
        self.evidence_dir = Path(evidence_dir)
        self.results_dir = Path(results_dir) if results_dir else ROOT / "results"
        self.rows: list[dict] = []
        self._last = time.monotonic()
        self.results_dir.mkdir(parents=True, exist_ok=True)
        self.results_path = self.results_dir / f"{self.run_id}.jsonl"

    @classmethod
    def from_argv(cls, category, journey, scenario_id, argv=None, **kw):
        argv = sys.argv[1:] if argv is None else argv
        force = (
            int(argv[argv.index("--force-fail") + 1])
            if "--force-fail" in argv
            else None
        )
        return cls(category, journey, scenario_id, force_fail=force, **kw)

    def _row(self, status: str, name, observed) -> dict:
        now = time.monotonic()
        row = {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "wallet_commit": self.wallet_commit,
            "category": self.category,
            "journey": self.journey,
            "scenario_id": self.scenario_id,
            "check_no": len(self.rows) + 1,
            "check_name": redact(name),
            "status": status,
            "observed": redact(observed),
            "duration_ms": round((now - self._last) * 1000),
        }
        self._last = now
        self.rows.append(row)
        with self.results_path.open("a") as f:
            f.write(json.dumps(row) + "\n")
        if not self.quiet:
            print(
                f"{status} {row['check_name']}"
                + (f" -- {row['observed']}" if row["observed"] else ""),
                flush=True,
            )
        return row

    def check(self, name, condition, observed="") -> bool:
        no = len(self.rows) + 1
        if self.force_fail == no:
            self._row(
                "FAIL",
                name,
                f"forced failure (--force-fail {no}); real condition was {bool(condition)}",
            )
            return False
        self._row("PASS" if condition else "FAIL", name, observed)
        return bool(condition)

    def known(self, name, still_broken: bool, observed="") -> None:
        """A confirmed wallet defect: KNOWN while it is still broken, FIXED once it is not. Neither fails the run."""
        self._row("KNOWN" if still_broken else "FIXED", name, observed)

    def known_group(self, rows, ref, clean: bool = True) -> str:
        """Record the rows of one confirmed defect, all with the same outcome (KNOWN, FIXED or FAIL), and return it.

        rows: [(name, fixed, defect, observed)]; `clean` False forces FAIL (another check of the defect's scenario failed).
        """
        out = classify([(f, d) for _, f, d, _ in rows], clean)
        for name, _f, _d, obs in rows:
            if out == "FAIL":
                self.check(name, False, obs)
            else:
                self.known(name, out == "KNOWN", f"{obs} -- {ref}")
        return out

    def scenario_clean(self, scenario_id) -> bool:
        """True while no check of the scenario has failed so far (the context a confirmed defect's outcome depends on)."""
        return not any(r["status"] == "FAIL" and r["scenario_id"] == scenario_id for r in self.rows)

    def note(self, text) -> None:
        self._row("NOTE", text, "")

    def crash(self, exc: BaseException) -> None:
        """Rule 8: a crash is recorded as FAIL journey aborted."""
        self._row("FAIL", "journey aborted", f"{type(exc).__name__}: {exc}")

    @property
    def failures(self) -> int:
        return sum(r["status"] == "FAIL" for r in self.rows)

    def finish(self) -> int:
        """Write evidence/<run-id>.md and return the exit code: 1 on any FAIL."""
        counts = {
            s: sum(r["status"] == s for r in self.rows)
            for s in ("PASS", "FAIL", "KNOWN", "FIXED", "NOTE")
        }
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        # JO-03: the header names the journey and the run; scenarios come from the rows, not the last one set.
        scenarios = list(dict.fromkeys(r["scenario_id"] for r in self.rows))
        lines = [
            f"# {self.journey} -- run {self.run_id}",
            "",
            f"- scenarios: {', '.join(scenarios) or self.scenario_id}",
            f"- started_at: {self.started_at}",
            f"- wallet_commit: {self.wallet_commit}",
            f"- category: {self.category}",
            "",
        ]
        for r in self.rows:
            obs = f" -- {r['observed']}" if r["observed"] else ""
            lines.append(
                f"- {r['check_no']}. {r['status']} {r['check_name']}{obs} ({r['duration_ms']} ms)"
            )
        lines += ["", "Result: " + ", ".join(f"{n} {s}" for s, n in counts.items())]
        (self.evidence_dir / f"{self.run_id}.md").write_text("\n".join(lines) + "\n")
        return 1 if counts["FAIL"] else 0
