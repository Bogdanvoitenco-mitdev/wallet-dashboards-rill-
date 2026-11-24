"""Read-only database access. The target must be named explicitly (E2E_DATABASE_URL); there is no default."""

from decimal import Decimal, InvalidOperation

import psycopg
from psycopg.conninfo import conninfo_to_dict

from harness import settings

STORAGE_EXPONENT = 18  # the wallet stores money as integers scaled by 10^18


class DatabaseNotNamed(RuntimeError):
    pass


def connect(url: str | None = None) -> psycopg.Connection:
    url = url or settings.load().database_url
    if not url:
        raise DatabaseNotNamed(
            "set E2E_DATABASE_URL to the lab database; there is no default"
        )
    if not conninfo_to_dict(url).get("dbname"):
        # libpq would otherwise pick a database by itself (user name, PGDATABASE)
        raise DatabaseNotNamed("the database URL must name the database (.../dbname)")
    # Session is read-only on the server side, whatever the role may do.
    return psycopg.connect(
        url, autocommit=True, options="-c default_transaction_read_only=on"
    )


def from_storage(value: int | Decimal | str) -> Decimal:
    """Stored 10^18-scaled integer -> exact decimal amount.

    Accepts int, Decimal (any exponent, trailing zeros) or str holding an integral value; floats,
    bools, NaN/Infinity and non-integral values are refused. The exponent is shifted by 18 on the
    Decimal tuple, so there is no context-dependent rounding at any magnitude.
    """
    if isinstance(value, float | bool) or not isinstance(value, int | Decimal | str):
        raise TypeError(f"{type(value).__name__} is not allowed for a stored amount")
    try:
        n = Decimal(value)
    except InvalidOperation as e:
        raise ValueError(f"not a number: {value!r}") from e
    if not n.is_finite() or n != n.to_integral_value():
        raise ValueError(f"stored amounts are finite integers, got {value!r}")
    sign, digits, exponent = n.as_tuple()
    return Decimal((sign, digits, exponent - STORAGE_EXPONENT))
