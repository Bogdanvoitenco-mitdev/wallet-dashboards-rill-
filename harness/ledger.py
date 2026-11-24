"""Transaction list as exact Decimals, and the balance chain check. Never uses float."""

import json
from decimal import Decimal


def _no_float(text):
    raise ValueError(
        f"float {text} in a money payload; the wallet sends decimal strings"
    )


def loads(text: str):
    """json.loads that refuses JSON floats (money must be decimal strings)."""
    return json.loads(text, parse_float=_no_float)


def dec(value) -> Decimal:
    if isinstance(value, float):
        raise TypeError("float is not allowed for money")
    return Decimal(str(value)) if isinstance(value, int) else Decimal(value)


def parse_rows(payload: dict) -> list[dict]:
    """API list (newest first) -> rows oldest first with Decimal amount/before/after."""
    rows = [
        {
            "id": t["id"],
            "type": t["type"],
            "reference": t.get("reference"),
            "balance_type": (t.get("metadata") or {}).get("balance_type", "real"),
            "amount": dec(t["amount"]),
            "before": dec(t["balance_before"]),
            "after": dec(t["balance_after"]),
        }
        for t in payload["data"]
    ]
    rows.reverse()
    return rows


def fetch_all(client, user_id, currency=None, per_page=100) -> list[dict]:
    """All transactions of a wallet, oldest first, following the pages."""
    out, page = [], 1
    while True:
        r = client.transactions(user_id, currency, page=page, per_page=per_page)
        if r.status_code != 200:
            raise RuntimeError(f"transactions answered {r.status_code}")
        payload = loads(r.text)
        out = parse_rows({"data": payload["data"]}) + out  # older pages go in front
        if page >= payload["meta"]["pages"]:
            return out
        page += 1


def chain_breaks(rows: list[dict]) -> list[tuple[str, int]]:
    """Per balance type, each row must start where the previous one ended. Returns (balance_type, index)."""
    last, breaks = {}, []
    for i, r in enumerate(rows):
        bt = r["balance_type"]
        if bt in last and r["before"] != last[bt]:
            breaks.append((bt, i))
        last[bt] = r["after"]
    return breaks
