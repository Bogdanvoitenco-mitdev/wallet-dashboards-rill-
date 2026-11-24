"""Run settings, all from the environment. There is no default database and no remote target."""

import os
import subprocess
from dataclasses import dataclass
from urllib.parse import urlparse

LOCAL_HOSTS = {"127.0.0.1", "localhost"}


class SettingsError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    base_url: str
    tenant_id: str
    brand_id: str
    currency: str
    database_url: (
        str | None
    )  # None until E2E_DATABASE_URL names a database; db.py refuses None
    timeout_s: float = 10.0


def check_base_url(url: str) -> str:
    host = urlparse(url).hostname
    if host not in LOCAL_HOSTS:
        raise SettingsError(
            f"base URL host {host!r} refused: only {sorted(LOCAL_HOSTS)} (journey rule 10)"
        )
    return url.rstrip("/")


def load(env: dict[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    return Settings(
        base_url=check_base_url(env.get("E2E_BASE_URL", "http://127.0.0.1:4001")),
        # wallet dev seed scope (scripts/dev/dev-jwt.sh in the wallet)
        tenant_id=env.get("E2E_TENANT_ID", "115ae229-4868-4726-8fbc-94c0b551750f"),
        brand_id=env.get("E2E_BRAND_ID", "dev-brand"),
        currency=env.get("E2E_CURRENCY", "USDT"),
        database_url=env.get("E2E_DATABASE_URL") or None,
    )


def wallet_commit(env: dict[str, str] | None = None) -> str:
    """E2E_WALLET_COMMIT, else `git rev-parse HEAD` in WALLET_DIR, else 'unknown'."""
    env = os.environ if env is None else env
    if env.get("E2E_WALLET_COMMIT"):
        return env["E2E_WALLET_COMMIT"]
    if env.get("WALLET_DIR"):
        r = subprocess.run(
            ["git", "-C", env["WALLET_DIR"], "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            return r.stdout.strip()
    return "unknown"
