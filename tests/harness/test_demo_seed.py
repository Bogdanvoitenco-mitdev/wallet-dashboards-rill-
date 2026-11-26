"""tools/demo_seed.py: the target guard and the determinism of the plan (no network, no database)."""

import json
import os
import sys
from pathlib import Path

import httpx
import pytest

# DEMO_SEED_DIR points the import at another copy of the tool (used once to show these tests fail on the code before the A03 fixes)
sys.path.insert(0, os.environ.get("DEMO_SEED_DIR") or str(Path(__file__).resolve().parents[2] / "tools"))
import demo_seed as ds

DEMO_ENV = {
    "E2E_BASE_URL": ds.DEMO_URL,
    "E2E_TENANT_ID": ds.DEMO_TENANT,
    "E2E_BRAND_ID": ds.DEMO_BRAND,
    "LAB_PROJECT": ds.DEMO_PROJECT,
    "E2E_RABBITMQ_API": ds.DEMO_RABBIT,
    "LAB_KEYS_DIR": str(ds.DEMO_KEYS),
    "E2E_DATABASE_URL": "postgresql://rill_reader:x@127.0.0.1:5434/casino_wallet_prod",
}


def test_demo_target_is_accepted():
    ds.check_target(DEMO_ENV)


@pytest.mark.parametrize(
    "change",
    [
        {"E2E_BASE_URL": "http://127.0.0.1:4001"},  # the lab wallet
        {"E2E_BASE_URL": "http://localhost:4002"},
        {"E2E_BASE_URL": "https://example.com"},
        {"E2E_TENANT_ID": "115ae229-4868-4726-8fbc-94c0b551750f"},  # the lab tenant
        {"E2E_BRAND_ID": "dev-brand"},
        {"LAB_PROJECT": "wallet-e2e-lab-s1"},
        {"E2E_RABBITMQ_API": "http://127.0.0.1:15673"},  # the lab RabbitMQ
        {"LAB_KEYS_DIR": str(ds.ROOT / "stack" / "keys")},  # the lab keys
        {"E2E_DATABASE_URL": "postgresql://postgres:x@127.0.0.1:5433/casino_wallet_prod"},  # the lab database
        {"E2E_DATABASE_URL": "postgresql://rill_reader:x@db.example.com:5434/casino_wallet_prod"},
    ],
)
def test_any_other_target_is_refused(change):
    with pytest.raises(ds.TargetRefused):
        ds.check_target({**DEMO_ENV, **change})


def test_missing_variable_is_refused():
    for key in ("E2E_BASE_URL", "LAB_PROJECT", "LAB_KEYS_DIR", "E2E_RABBITMQ_API"):
        env = {k: v for k, v in DEMO_ENV.items() if k != key}
        with pytest.raises(ds.TargetRefused):
            ds.check_target(env)


def test_same_seed_same_plan_and_counts():
    a, final_a = ds.make_plan(7, 0.02)
    b, final_b = ds.make_plan(7, 0.02)
    assert a == b and final_a == final_b
    assert ds.plan_tally(a) == ds.plan_tally(b)
    assert ds.expected_from(ds.plan_tally(a), final_a) == ds.expected_from(ds.plan_tally(b), final_b)


def test_other_seed_other_plan():
    assert ds.make_plan(7, 0.02)[0] != ds.make_plan(8, 0.02)[0]


def test_plan_is_demo_only_and_has_every_category():
    plan, final = ds.make_plan(7, 0.1)
    assert all(s.user.startswith("demo_user_") for s in plan)
    assert {s.cur for s in plan} <= set(ds.CURRENCIES)
    kinds = {s.kind for s in plan}
    assert {"create", "credit", "gp_bet", "gp_win", "gp_refund", "cb_bet", "cb_rollback", "cb_badsig", "cb_nosig", "reverse", "bet_limit",
            "r2_reserve", "r2_settle", "r2_release"} <= kinds
    assert all(isinstance(v, ds.Decimal) and v >= 0 for v in final.values())  # money is Decimal, never negative
    keys = [s.data["key"] for s in plan if "key" in s.data]
    assert len(keys) == len(set(keys))  # every idempotency key is unique


def test_append_batch_does_not_reuse_users_or_keys():
    one, _ = ds.make_plan(7, 0.02, 1)
    two, _ = ds.make_plan(7, 0.02, 2)
    assert not ({s.user for s in one} & {s.user for s in two if s.kind == "create"})
    assert not ({s.data["key"] for s in one if "key" in s.data} & {s.data["key"] for s in two if "key" in s.data})


def test_compare_reports_a_difference():
    a = {"currencies": {"USDT": {"operations": {"total": 3}}}}
    assert ds.compare(a, {"currencies": {"USDT": {"operations": {"total": 3}}}}) == []
    assert ds.compare(a, {"currencies": {"USDT": {"operations": {"total": 4}}}})


# -- A03 findings -------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "postgresql://rill_reader:x@127.0.0.1:5434/casino_wallet_prod?port=5433",  # B2: the query overrides the port: libpq connects to the lab
        "postgresql://rill_reader:x@127.0.0.1:5434/casino_wallet_prod?host=db.example.com",
        "postgresql://rill_reader:x@127.0.0.1:5434/casino_wallet_prod?hostaddr=10.0.0.1",
        "postgresql://rill_reader:x@127.0.0.1:5434/other_db",
        "postgresql://rill_reader:x@127.0.0.1:5434/casino_wallet_prod?dbname=other_db",
        "postgresql://postgres:x@127.0.0.1:5434/casino_wallet_prod",  # not the read-only role
        "postgresql://rill_reader:x@127.0.0.1/casino_wallet_prod",  # no explicit port: libpq would use 5432 or PGPORT
    ],
)
def test_database_url_is_judged_by_its_effective_parameters(url):
    with pytest.raises(ds.TargetRefused):
        ds.check_target({**DEMO_ENV, "E2E_DATABASE_URL": url})


class _R:
    def __init__(self, status, body):
        self.status_code, self.text = status, json.dumps(body)


class _Client:
    """A wallet that answers a launch, then a bind; `launch_answers` are returned (or raised) in turn."""

    def __init__(self, launch_answers):
        self.launch_answers, self.launches = list(launch_answers), 0

    def gameplay_sources(self, *a, **k):
        return _R(200, {"policy_version": "2", "policy_hash": "h"})

    def launch_session(self, *a, **k):
        self.launches += 1
        x = self.launch_answers.pop(0)
        if isinstance(x, Exception):
            raise x
        return x

    def gameplay_post(self, *a, **k):
        return _R(200, {"status": "active"})


def _session_step():
    return ds.Step("session", "demo_user_0001", "USDT", {"launch": "L-1", "bind": "B-1"})


def test_launch_replayed_after_a_lost_answer_is_accepted():  # B3
    c = _Client([httpx.ReadTimeout("lost"), _R(200, {"session_id": "S1", "status": "pending"})])  # the first launch committed, its answer was lost
    run = ds.Runner(c, b"", ds.DEMO_TENANT)
    run.wallet_id[("demo_user_0001", "USDT")] = "w1"
    run.run(_session_step())
    assert c.launches == 2 and run.unexpected == []
    assert run.session[("demo_user_0001", "USDT")] == "S1"


def test_first_launch_201_still_works_and_a_refusal_is_unexpected():
    ok = ds.Runner(_Client([_R(201, {"session_id": "S2"})]), b"", ds.DEMO_TENANT)
    ok.wallet_id[("demo_user_0001", "USDT")] = "w1"
    ok.run(_session_step())
    assert ok.session and ok.unexpected == []
    bad = ds.Runner(_Client([_R(409, {"error": "policy_mismatch"})]), b"", ds.DEMO_TENANT)
    bad.wallet_id[("demo_user_0001", "USDT")] = "w1"
    bad.run(_session_step())
    assert not bad.session and len(bad.unexpected) == 1


def test_append_is_verified_against_every_batch(tmp_path):  # B1
    e1 = ds.expected_from(ds.plan_tally(ds.make_plan(7, 0.02, 1)[0]), ds.make_plan(7, 0.02, 1)[1])
    e2 = ds.expected_from(ds.plan_tally(ds.make_plan(7, 0.02, 2)[0]), ds.make_plan(7, 0.02, 2)[1])
    first, second = tmp_path / "manifest.json", tmp_path / "manifest.batch2.json"
    first.write_text(json.dumps({"expected": e1}))
    second.write_text(json.dumps({"expected": e2}))
    both = ds.cumulative_expected(ds.batch_manifests(first))
    assert both["currencies"]["USDT"]["wallets"]["active"] == 2 * e1["currencies"]["USDT"]["wallets"]["active"]  # 150 + 150, not 150
    whole_tenant_db = {k: v for k, v in ds.add_expected(e1, e2).items() if k != "api_only_refusals"}  # what the whole-tenant database queries return after both batches (they hold no API-only refusals)
    assert ds.compare(both, whole_tenant_db) == []
    assert ds.compare(e2, whole_tenant_db)  # the batch alone is what the old code compared: it differs
    assert ds.cumulative_expected([*ds.batch_manifests(first), second]) == both  # a manifest listed twice counts once


def test_fixed_seed_plan_equals_the_committed_manifest():
    plan, final = ds.make_plan()
    want = json.loads((ds.ROOT / "demo" / "manifest.json").read_text())["expected"]
    got = ds.expected_from(ds.plan_tally(plan), final)
    assert {k: v for k, v in got.items() if k != "api_only_refusals"} == {k: v for k, v in want.items() if k != "api_only_refusals"}


# -- A04: B4, a custom --manifest path must give the same files to append and to a later verify -------------------------------------------------
def test_manifest_locations_default_and_custom(tmp_path):
    assert ds.manifest_locations(None, False, 1) == (ds.MANIFEST, ds.MANIFEST)
    assert ds.manifest_locations(None, True, 2) == (ds.MANIFEST, ds.MANIFEST.parent / "manifest.batch2.json")
    custom = tmp_path / "x" / "first.json"
    assert ds.manifest_locations(custom, False, 1) == (custom, custom)
    assert ds.manifest_locations(custom, True, 3) == (custom, custom.parent / "manifest.batch3.json")


class _Wallet:
    """What the seeder talks to, faked: no network, no database. The database side is the sum of what the fake runs 'seeded'."""

    def __init__(self, monkeypatch):
        self.seeded = {}
        self.exists = False
        wallet = self

        class Client:
            def __init__(self, cfg):
                pass

            def get_wallet(self, *a, **k):
                return type("R", (), {"status_code": 200 if wallet.exists else 404})()

        class Runner:
            def __init__(self, c, priv, tenant):
                self.tally, self.unexpected = ds.Counter(), []

            def run(self, step):
                self.tally.update(step.tally)

        import harness.client
        import harness.db

        monkeypatch.setattr(harness.client, "Client", Client)
        monkeypatch.setattr(harness.db, "connect", lambda url: object())
        monkeypatch.setattr(ds, "Runner", Runner)
        monkeypatch.setattr(ds, "preflight", lambda c, cfg: b"")
        monkeypatch.setattr(ds, "publish_policy", lambda cfg, c: "hash")
        orig = ds.build_manifest

        def build(seed, scale, batch, tally, final, runner):
            m = orig(seed, scale, batch, tally, final, runner)
            wallet.seeded = ds.add_expected(wallet.seeded, m["expected"])  # the stand now holds this batch too
            wallet.exists = True
            return m

        monkeypatch.setattr(ds, "build_manifest", build)
        monkeypatch.setattr(ds, "expected_from_db", lambda conn, tenant, brand: {k: v for k, v in wallet.seeded.items() if k != "api_only_refusals"})


@pytest.mark.parametrize("custom", [False, True])
def test_append_and_later_verify_read_the_same_manifests(tmp_path, monkeypatch, capsys, custom):
    for k, v in DEMO_ENV.items():
        monkeypatch.setenv(k, v)
    wallet = _Wallet(monkeypatch)
    first = (tmp_path / "custom" / "first.json") if custom else (tmp_path / "demo" / "manifest.json")
    monkeypatch.setattr(ds, "MANIFEST", tmp_path / "demo" / "manifest.json")  # the default location is the temp folder: nothing real is touched
    args = ["--scale", "0.02", *(["--manifest", str(first)] if custom else [])]
    assert ds.main(args) == 0  # batch 1 on a fresh stand
    assert ds.main(["--append", "--batch", "2", *args]) == 0  # batch 2 against the whole tenant (150 + 150 USDT wallets)
    assert (first.parent / "manifest.batch2.json").exists()
    assert ds.main(["--verify-only", *(["--manifest", str(first)] if custom else [])]) == 0  # the later verify sees both batches
    assert "EQUAL" in capsys.readouterr().out
    assert wallet.seeded["currencies"]["USDT"]["wallets"]["active"] == 300
