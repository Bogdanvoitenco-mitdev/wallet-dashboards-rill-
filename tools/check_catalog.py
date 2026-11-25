"""Validate journeys/CATALOG.md: the 16 categories, card ids, required fields.

Usage: uv run python tools/check_catalog.py [--require-approved] [path]
Exit 0 when valid, 1 with one line per problem otherwise.
`--require-approved` also fails on any card whose `Approved by` / `Approval date` is still PENDING.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATEGORIES = [
    "HLT",
    "AUT",
    "WAL",
    "MNY",
    "CUR",
    "GPL",
    "CBK",
    "IGF",
    "PRV",
    "WDR",
    "SWP",
    "FXR",
    "DEP",
    "REC",
    "OBS",
    "INV",
]
SECOND_PASS = ["CUR", "IGF", "PRV", "SWP", "FXR", "DEP", "REC", "OBS"]
FIELDS = [
    "ID and title",
    "Priority",
    "Preconditions",
    "Caller",
    "Input",
    "Expected response",
    "Expected state",
    "Must not happen",
    "Verification",
    "Source of the expected value",
    "Dashboard signal",
    "Approved by",
    "Approval date",
]
REQUIRED_CARDS = ["HLT-01", "HLT-02"] + [f"AUT-{n:02d}" for n in range(1, 11)]
# S2/T1 (approval amendment C): every card of the P1 catalogue is pinned so that a deleted card fails
REQUIRED_CARDS += [
    f"{cat}-{n:02d}"
    for cat, count in (
        ("WAL", 5),
        ("MNY", 8),
        ("GPL", 7),
        ("CBK", 6),
        ("WDR", 14),
        ("INV", 5),
    )
    for n in range(1, count + 1)
]
ID_RE = re.compile(r"^([A-Z]{3})-(\d{2})$")
HEAD_RE = re.compile(r"^### (\S+) (.+)$")
# a value not yet known must not stay in a place where a journey would read an expected value
UNRESOLVED = re.compile(r"\(contract\)|\(rec\)")


def parse(text: str):
    """-> (category rows, cards) where a card is (id, heading_title, {field: value}, [errors])."""
    cats, cards = [], []
    cur = None
    for line in text.splitlines():
        m = HEAD_RE.match(line)
        if m:
            cur = (m.group(1), m.group(2), {}, [])
            cards.append(cur)
            continue
        if line.startswith("## "):
            cur = None
        if not line.startswith("|") or set(line) <= set("|- "):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cur is not None and len(cells) == 2 and cells[0] != "Field":
            if cells[0] in cur[2]:
                cur[3].append(f"duplicate field {cells[0]!r}")
            cur[2][cells[0]] = cells[1]
        elif cur is None and len(cells) == 6 and cells[0] != "Code":
            cats.append(cells)
    return cats, cards


def check(text: str, require_approved: bool = False) -> list[str]:
    errors = []
    cats, cards = parse(text)
    codes = [c[0] for c in cats]
    if sorted(codes) != sorted(CATEGORIES):
        errors.append(f"categories: expected the 16 {CATEGORIES}, found {codes}")
    for row in cats:
        if row[0] in SECOND_PASS and "not in first pass" not in row[5]:
            errors.append(f"category {row[0]} must be marked 'not in first pass'")
        if row[0] not in SECOND_PASS and "not in first pass" in row[5]:
            errors.append(f"category {row[0]} is first pass but marked second pass")
    seen = set()
    for cid, title, fields, errs in cards:
        errors += [f"{cid}: {e}" for e in errs]
        m = ID_RE.match(cid)
        if not m or m.group(1) not in CATEGORIES:
            errors.append(
                f"{cid}: bad card id (want <CAT>-<nn> with CAT in the 16 codes)"
            )
            continue
        if cid in seen:
            errors.append(f"{cid}: duplicate card")
        seen.add(cid)
        for f in FIELDS:
            if f not in fields:
                errors.append(f"{cid}: missing field {f!r}")
            elif not fields[f]:
                errors.append(f"{cid}: empty field {f!r}")
        extra = [f for f in fields if f not in FIELDS]
        if extra:
            errors.append(f"{cid}: unknown fields {extra}")
        if fields.get("ID and title", "").split(" ")[0] != cid:
            errors.append(f"{cid}: 'ID and title' does not start with the card id")
        if fields.get("Priority") not in {"P1", "P2", "P3"}:
            errors.append(f"{cid}: Priority must be P1, P2 or P3")
        for f in ("Expected response", "Expected state"):
            if UNRESOLVED.search(fields.get(f, "")):
                errors.append(
                    f"{cid}: {f!r} still carries a (rec)/(contract) marker; confirm it and cite the source"
                )
        by, date = fields.get("Approved by", ""), fields.get("Approval date", "")
        if "Approved by" in fields and "Approval date" in fields:
            pending = by == "PENDING" or date == "PENDING"
            if require_approved and pending:
                errors.append(f"{cid}: approval is still PENDING")
            if not pending and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                errors.append(f"{cid}: Approval date must be YYYY-MM-DD or PENDING")
    for cid in REQUIRED_CARDS:
        if cid not in seen:
            errors.append(f"{cid}: required card is missing")
    return errors


def main(argv: list[str]) -> int:
    require = "--require-approved" in argv
    paths = [a for a in argv if not a.startswith("--")]
    path = Path(paths[0]) if paths else ROOT / "journeys" / "CATALOG.md"
    errors = check(path.read_text(), require_approved=require)
    for e in errors:
        print(f"FAIL {e}")
    if errors:
        return 1
    n = len(parse(path.read_text())[1])
    print(
        f"OK {path.name}: 16 categories, {n} cards"
        + (", all approved" if require else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
