import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import keys


@pytest.fixture
def tmp_keys(tmp_path, monkeypatch):
    """Throwaway keys in a temp dir; stack/keys/ is never read."""
    d = tmp_path / "keys"
    keys.generate(d)
    monkeypatch.setattr(keys, "KEYS_DIR", d)
    return d


@pytest.fixture(autouse=True)
def no_real_keys(tmp_path, monkeypatch):
    """Point KEYS_DIR at an empty dir so a test that forgets tmp_keys fails instead of reading stack/keys/."""
    monkeypatch.setattr(keys, "KEYS_DIR", tmp_path / "no-keys")
