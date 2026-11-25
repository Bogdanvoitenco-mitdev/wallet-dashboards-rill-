"""The real entry points refuse to run without WALLET_DIR (D-W34): no default path of any machine, no network touched."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENTRY_POINTS = [ROOT / "journeys" / "run_all.py", *sorted((ROOT / "journeys").glob("*/*/journey.py"))]


def env_without_wallet(tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in ("WALLET_DIR", "E2E_WALLET_COMMIT", "E2E_RUN_ID")}
    # a base URL that nothing listens on, so that any attempt to reach a wallet would be visible as a different error
    return {**env, "E2E_BASE_URL": "http://127.0.0.1:9", "E2E_RESULTS_DIR": str(tmp_path / "results"), "E2E_EVIDENCE_ROOT": str(tmp_path / "ev")}


@pytest.mark.parametrize("script,args", [(ROOT / "journeys" / "run_all.py", ["--category", "hlt"]), (ROOT / "journeys" / "hlt" / "01-health" / "journey.py", [])])
def test_entry_point_without_wallet_dir_fails_at_once(tmp_path, script, args):
    r = subprocess.run([sys.executable, str(script), *args], env=env_without_wallet(tmp_path), capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode != 0, r.stdout
    assert "SettingsError" in r.stderr and "WALLET_DIR is not set" in r.stderr, r.stderr[-400:]
    assert "Connection refused" not in r.stderr + r.stdout  # no wallet call was attempted
    assert not (tmp_path / "results").exists() or not list((tmp_path / "results").glob("*.jsonl"))


@pytest.mark.parametrize("script", ENTRY_POINTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_entry_point_carries_a_default_wallet_path(script):
    text = script.read_text()
    assert 'setdefault(\n    "WALLET_DIR"' not in text and "/Users/" not in text, f"{script} hardcodes a wallet path"
