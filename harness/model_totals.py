"""Per-wallet model totals for INV-05 (T8, ANSWER-5).

Every journey that creates wallets appends one JSON row per wallet to `<results dir>/<run id>.model.jsonl`, taken from
the journey's OWN Decimal model (never from the API or the database). The run id and results dir are the Evidence
object's own (so a standalone run behaves exactly like Evidence: same defaults, nothing crashes).

Row: category, journey, user_id, currency and D, S, W, F, X, T as decimal strings, with
`D - real_balance = S - W - F + X + T`:
D deposits, S stakes and debits, W wins, F refunds and rollbacks of bets, X reversals of credits, T settled withdrawal gross.
"""

import json
from contextlib import contextmanager
from decimal import Decimal, localcontext

FIELDS = ("D", "S", "W", "F", "X", "T")
PREC = 100  # digits: a sum of 10^18-scaled amounts of any realistic size is exact (the default context rounds at 28)


@contextmanager
def precise():
    """Decimal context with enough digits that no accumulation, sum or difference of model amounts is ever rounded."""
    with localcontext() as ctx:
        ctx.prec = PREC
        yield ctx


def _dec(v) -> Decimal:
    if isinstance(v, float | bool):
        raise TypeError("a model total is Decimal, int or str, never float")
    return Decimal(v)


def model_path(ev):
    return ev.results_dir / f"{ev.run_id}.model.jsonl"


def record(ev, user_id, currency, *, D=0, S=0, W=0, F=0, X=0, T=0) -> None:
    """Append the model totals of one wallet (decimal strings, one JSON line)."""
    totals = {k: str(_dec(v)) for k, v in zip(FIELDS, (D, S, W, F, X, T), strict=True)}
    row = {"category": ev.category, "journey": ev.journey, "user_id": user_id, "currency": currency, **totals}
    ev.results_dir.mkdir(parents=True, exist_ok=True)
    with model_path(ev).open("a") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


def record_rows(ev, user_id, currency, rows) -> None:
    """Totals from a journey's expected ledger rows (type, amount, balance_before, balance_after, reference).
    An unknown row kind raises: the model must cover every balance movement, never guess."""
    t = dict.fromkeys(FIELDS, Decimal(0))
    with precise():
        _accumulate(t, rows)
    record(ev, user_id, currency, **t)


def _accumulate(t, rows) -> None:
    for typ, amount, before, after, ref in rows:
        amount, before, after = _dec(amount), _dec(before), _dec(after)
        if typ == "bet_limit_change":
            continue  # carries limit values, no money
        if typ == "credit" and ref == "deposit":
            t["D"] += amount
        elif typ == "credit" and ref == "win":
            t["W"] += amount
        elif typ == "credit" and ref == "refund":
            t["F"] += amount
        elif typ == "debit":
            t["S"] += amount
        elif typ == "reverse" and after > before:
            t["F"] += amount  # gives back a debit
        elif typ == "reverse" and after < before:
            t["X"] += amount  # takes back a credit
        else:
            raise ValueError(f"model row not covered: {(typ, amount, before, after, ref)}")
        if (typ == "credit" and after != before + amount) or (typ in ("debit",) and after != before - amount):
            raise ValueError(f"model row does not add up: {(typ, amount, before, after, ref)}")
