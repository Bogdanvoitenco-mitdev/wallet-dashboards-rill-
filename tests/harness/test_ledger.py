from decimal import Decimal, localcontext

import httpx
import pytest

from harness import db, ledger
from harness.client import Client


def row(i, type_, amount, before, after, bt="real"):
    return {
        "id": i,
        "type": type_,
        "reference": "x",
        "currency": "USDT",
        "amount": amount,
        "balance_before": before,
        "balance_after": after,
        "metadata": {"balance_type": bt},
    }


def test_rows_are_exact_decimals_oldest_first():
    rows = ledger.parse_rows(
        {
            "data": [
                row("2", "debit", "0.1", "0.3", "0.2"),
                row("1", "credit", "0.3", "0", "0.3"),
            ]
        }
    )
    assert [r["id"] for r in rows] == ["1", "2"]
    assert all(
        isinstance(r[k], Decimal) for r in rows for k in ("amount", "before", "after")
    )
    assert rows[0]["amount"] + Decimal("0.1") + Decimal("0.2") == Decimal(
        "0.6"
    )  # 0.1+0.2+0.3 exactly


def test_float_refused():
    with pytest.raises(TypeError):
        ledger.dec(0.1)
    with pytest.raises(ValueError):
        ledger.loads('{"amount": 0.1}')
    assert ledger.loads('{"amount": "0.1"}')["amount"] == "0.1"


def test_chain_ok_and_break():
    ok = ledger.parse_rows(
        {"data": [row("2", "debit", "1", "3", "2"), row("1", "credit", "3", "0", "3")]}
    )
    assert ledger.chain_breaks(ok) == []
    bad = ledger.parse_rows(
        {"data": [row("2", "debit", "1", "9", "8"), row("1", "credit", "3", "0", "3")]}
    )
    assert ledger.chain_breaks(bad) == [("real", 1)]


def test_chain_is_per_balance_type():
    rows = ledger.parse_rows(
        {
            "data": [
                row("2", "c", "1", "0", "1", "bonus"),
                row("1", "credit", "3", "0", "3"),
            ]
        }
    )
    assert ledger.chain_breaks(rows) == []


def test_fetch_all_follows_pages(tmp_keys):
    pages = {
        "1": {"data": [row("3", "credit", "1", "2", "3")], "meta": {"pages": 2}},
        "2": {
            "data": [
                row("2", "credit", "1", "1", "2"),
                row("1", "credit", "1", "0", "1"),
            ],
            "meta": {"pages": 2},
        },
    }
    c = Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=pages[r.url.params["page"]])
        )
    )
    rows = ledger.fetch_all(c, "u")
    assert [r["id"] for r in rows] == ["1", "2", "3"] and ledger.chain_breaks(
        rows
    ) == []


def test_storage_scale():
    assert db.from_storage(200 * 10**18) == Decimal(200)
    assert db.from_storage(1) == Decimal("0.000000000000000001")


def test_storage_conversion_is_exact_beyond_28_digits():
    assert db.from_storage(12345678901123456789012345678) == Decimal(
        "12345678901.123456789012345678"
    )
    big = 10**40 + 1
    assert db.from_storage(big) == Decimal("10000000000000000000000.000000000000000001")
    assert db.from_storage(-5) == Decimal("-0.000000000000000005")
    assert db.from_storage(0) == 0


def test_storage_conversion_refuses_float_and_fractions():
    with pytest.raises(TypeError):
        db.from_storage(1.5)
    with pytest.raises(ValueError):
        db.from_storage(Decimal("1.5"))


@pytest.mark.parametrize(
    "stored,expected",
    [
        (Decimal("1E+18"), Decimal(1)),
        (Decimal("1E+3"), Decimal("1E-15")),
        (Decimal("100.0"), Decimal("1E-16")),
        (Decimal("100.000"), Decimal("1E-16")),
        (Decimal("-2E+18"), Decimal(-2)),
        (Decimal("0E+5"), Decimal(0)),
        ("200000000000000000000", Decimal(200)),
        ("2E+20", Decimal(200)),
        ("100.0", Decimal("1E-16")),
        (Decimal(123456789012345678901234567890123456789012345678901234567890), None),
        (Decimal("1E+100"), Decimal("1E+82")),
        (7, Decimal("7E-18")),
    ],
)
def test_storage_conversion_accepts_any_integral_representation_exactly(
    stored, expected
):
    got = db.from_storage(stored)
    with localcontext() as ctx:
        ctx.prec = 400  # reference computed with far more precision than any input
        assert got == Decimal(stored) / Decimal(10) ** 18
    if expected is not None:
        assert got == expected


def test_storage_conversion_keeps_the_source_exponent():
    assert db.from_storage(Decimal("1E+18")).as_tuple().exponent == 0
    assert db.from_storage(Decimal("100.0")).as_tuple().exponent == -19


@pytest.mark.parametrize(
    "bad",
    [Decimal("1.5"), "1.5", "1E-3", Decimal("NaN"), Decimal("Infinity"), "abc", ""],
)
def test_storage_conversion_refuses_non_integral_and_junk(bad):
    with pytest.raises(ValueError):
        db.from_storage(bad)


@pytest.mark.parametrize("bad", [1.0, True, None, [1]])
def test_storage_conversion_refuses_wrong_types(bad):
    with pytest.raises(TypeError):
        db.from_storage(bad)
