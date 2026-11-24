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
