#!/usr/bin/env python3
"""Export journeys/CATALOG.md for the Rill Coverage dashboard (S3/T3).

    uv run python tools/export_catalog.py             writes rill/data/catalog_categories.csv and rill/data/catalog_cards.csv
    uv run python tools/export_catalog.py --selftest  parses a small catalogue (no files written)

categories: code, category, routes, caller, priority, pass_scope. cards: card_id, category, title, priority, blocked, blocker.
A card is `blocked` when it is listed in the catalogue's "BLOCKED cards" table (the blocker text is exported with it).
"""

import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "journeys" / "CATALOG.md"
OUT = ROOT / "rill" / "data"


def cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse(text: str):
    categories, cards, blocked = [], [], {}
    section, card = None, None
    for line in text.splitlines():
        if line.startswith("## "):
            section, card = line[3:].strip(), None
        elif line.startswith("### "):
            m = re.match(r"### ([A-Z]{3}-\d{2}) (.+)", line)
            card = {"card_id": m.group(1), "category": m.group(1)[:3], "title": m.group(2).strip(), "priority": ""} if m else None
            if card:
                cards.append(card)
        elif line.startswith("|") and section == "Categories":
            c = cells(line)
            if re.fullmatch(r"[A-Z]{3}", c[0]):
                categories.append(dict(zip(("code", "category", "routes", "caller", "priority", "pass_scope"), c, strict=True)))
        elif line.startswith("|") and section and section.startswith("BLOCKED cards"):
            c = cells(line)
            if re.fullmatch(r"[A-Z]{3}-\d{2}", c[0]):
                blocked[c[0]] = c[2]
        elif line.startswith("|") and card and cells(line)[0] == "Priority":
            card["priority"] = cells(line)[1]
    for c in cards:
        c["blocked"] = str(c["card_id"] in blocked).lower()
        c["blocker"] = blocked.get(c["card_id"], "")
    return categories, cards


def write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def selftest() -> None:
    text = """## Categories\n| Code | Category | Routes | Caller | Priority | Pass |\n| --- | --- | --- | --- | --- | --- |\n| AAA | A thing | `/a` | none | P1 | first pass |\n| BBB | B | `/b` | x | P2 | not in first pass |\n
## Cards\n### AAA-01 First\n| Field | Content |\n| --- | --- |\n| Priority | P1 |\n### AAA-02 Second\n| Priority | P3 |\n
## BLOCKED cards and what blocks them\n| Card | What | Blocker |\n| --- | --- | --- |\n| AAA-02 | x | no path |\n"""
    cats, cards = parse(text)
    assert [c["code"] for c in cats] == ["AAA", "BBB"] and cats[1]["priority"] == "P2" and cats[1]["pass_scope"] == "not in first pass"
    assert [(c["card_id"], c["priority"], c["blocked"], c["blocker"]) for c in cards] == [("AAA-01", "P1", "false", ""), ("AAA-02", "P3", "true", "no path")]
    print("selftest ok: categories, cards, priorities and blocked cards")


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return 0
    categories, cards = parse(CATALOG.read_text())
    if len(categories) != 16 or not cards or any(not c["priority"] for c in cards):
        print(f"unexpected catalogue: {len(categories)} categories, {len(cards)} cards", file=sys.stderr)
        return 1
    write(OUT / "catalog_categories.csv", categories)
    write(OUT / "catalog_cards.csv", cards)
    print(f"exported {len(categories)} categories and {len(cards)} cards to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
