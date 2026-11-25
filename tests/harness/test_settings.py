import pytest

from harness import db, settings


def test_defaults_are_local_and_no_database():
    s = settings.load({})
    assert s.base_url == "http://127.0.0.1:4001" and s.database_url is None
    assert (s.currency, s.brand_id) == ("USDT", "dev-brand")


@pytest.mark.parametrize("url", ["http://localhost:4001", "http://127.0.0.1:4001/"])
def test_local_hosts_accepted(url):
    assert settings.load({"E2E_BASE_URL": url}).base_url == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5:4001",
        "https://wallet.example.com",
        "http://127.0.0.1.evil.com",
        "http://0.0.0.0:4001",
    ],
)
def test_non_local_base_url_refused(url):
    with pytest.raises(settings.SettingsError):
        settings.load({"E2E_BASE_URL": url})


def test_database_has_no_default(monkeypatch):
    monkeypatch.delenv("E2E_DATABASE_URL", raising=False)
    with pytest.raises(db.DatabaseNotNamed):
        db.connect()


def test_connection_is_read_only(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        db.psycopg, "connect", lambda url, **kw: seen.update(url=url, **kw) or "conn"
    )
    assert db.connect("postgresql://x@127.0.0.1:5433/lab") == "conn"
    assert seen["options"] == "-c default_transaction_read_only=on"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://lab_user@127.0.0.1:5433/",
        "postgresql://lab_user@127.0.0.1:5433",
        "host=127.0.0.1 port=5433 user=lab",
    ],
)
def test_unnamed_database_never_reaches_psycopg(monkeypatch, url):
    called = []
    monkeypatch.setattr(
        db.psycopg, "connect", lambda *a, **k: called.append(a) or "conn"
    )
    with pytest.raises(db.DatabaseNotNamed):
        db.connect(url)
    assert called == []


def test_keyword_style_named_database_is_accepted(monkeypatch):
    monkeypatch.setattr(db.psycopg, "connect", lambda *a, **k: "conn")
    assert db.connect("host=127.0.0.1 port=5433 dbname=lab user=r") == "conn"


def _git(path, *args):
    import subprocess

    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


@pytest.fixture
def wallet_repo(tmp_path):
    repo = tmp_path / "wallet"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "mix.exs").write_text("a")
    _git(repo, "add", "mix.exs")
    _git(repo, "commit", "-q", "-m", "x")
    return repo


def test_wallet_dir_is_required_without_a_default():
    for env in ({}, {"WALLET_DIR": ""}, {"WALLET_DIR": "  "}):
        with pytest.raises(settings.SettingsError, match="WALLET_DIR is not set"):
            settings.wallet_dir(env)
        with pytest.raises(settings.SettingsError, match="WALLET_DIR is not set"):
            settings.wallet_commit(env)


def test_wallet_commit_clean_and_dirty(wallet_repo):
    import subprocess

    head = subprocess.run(["git", "-C", str(wallet_repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    env = {"WALLET_DIR": str(wallet_repo)}
    assert settings.wallet_commit(env) == head
    (wallet_repo / "mix.exs").write_text("changed")  # modified tracked file
    assert settings.wallet_commit(env) == head + "-dirty"
    _git(wallet_repo, "checkout", "mix.exs")
    assert settings.wallet_commit(env) == head
    (wallet_repo / "new.ex").write_text("x")  # untracked file that is not ignored
    assert settings.wallet_commit(env) == head + "-dirty"
    (wallet_repo / ".gitignore").write_text("new.ex\n.gitignore\n")  # an ignored file is not a change
    assert settings.wallet_commit(env) == head


def test_wallet_commit_not_a_checkout_and_override(tmp_path):
    with pytest.raises(settings.SettingsError, match="not a git checkout"):
        settings.wallet_commit({"WALLET_DIR": str(tmp_path)})
    assert settings.wallet_commit({"E2E_WALLET_COMMIT": "abc123"}) == "abc123"
