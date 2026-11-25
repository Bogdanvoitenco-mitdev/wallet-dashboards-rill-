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


def wallet_dir(env: dict[str, str] | None = None) -> str:
    """The wallet checkout under test: WALLET_DIR, required. There is no default path (D-W34): you check YOUR checkout."""
    env = os.environ if env is None else env
    path = env.get("WALLET_DIR", "").strip()
    if not path:
        raise SettingsError("WALLET_DIR is not set: export WALLET_DIR=<path of your wallet checkout> (the folder with its docker-compose.yml)")
    return path


def wallet_commit(env: dict[str, str] | None = None) -> str:
    """E2E_WALLET_COMMIT if set, else `git rev-parse HEAD` of WALLET_DIR, plus `-dirty` when that checkout has uncommitted changes
    (modified, staged or untracked files that are not ignored). WALLET_DIR unset, or not a git checkout, is an error, never 'unknown'."""
    env = os.environ if env is None else env
    if env.get("E2E_WALLET_COMMIT"):
        return env["E2E_WALLET_COMMIT"]
    path = wallet_dir(env)

    def git(*args):
        return subprocess.run(["git", "-C", path, *args], check=False, capture_output=True, text=True)

    head, status = git("rev-parse", "HEAD"), git("status", "--porcelain")
    if head.returncode != 0 or status.returncode != 0:
        raise SettingsError(f"WALLET_DIR {path!r} is not a git checkout: cannot record the wallet commit")
    return head.stdout.strip() + ("-dirty" if status.stdout.strip() else "")
