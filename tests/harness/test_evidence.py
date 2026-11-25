import json

import pytest

from harness.evidence import Evidence, redact

FIELDS = [
    "run_id",
    "started_at",
    "wallet_commit",
    "category",
    "journey",
    "scenario_id",
    "check_no",
    "check_name",
    "status",
    "observed",
    "duration_ms",
]
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl"


def make(tmp_path, **kw):
    return Evidence(
        "AUT",
        "01-x",
        "AUT-01",
        results_dir=tmp_path / "results",
        evidence_dir=tmp_path / "ev",
        run_id="r1",
        wallet_commit="abc",
        quiet=True,
        **kw,
    )


def rows(tmp_path):
    return [
        json.loads(line)
        for line in (tmp_path / "results" / "r1.jsonl").read_text().splitlines()
    ]


def test_row_fields_and_status(tmp_path):
    ev = make(tmp_path)
    ev.check("1 ok", True, "200")
    ev.check("2 bad", False, "500")
    ev.known("3 defect", True, "still 200")
    ev.known("4 defect", False, "now 400")
    ev.note("n")
    r = rows(tmp_path)
    assert all(list(x) == FIELDS for x in r)
    assert [x["status"] for x in r] == ["PASS", "FAIL", "KNOWN", "FIXED", "NOTE"]
    assert [x["check_no"] for x in r] == [1, 2, 3, 4, 5]
    assert (
        r[0]["run_id"] == "r1"
        and r[0]["wallet_commit"] == "abc"
        and r[0]["scenario_id"] == "AUT-01"
    )
    assert isinstance(r[0]["duration_ms"], int) and r[0]["started_at"].endswith(
        "+00:00"
    )


def test_exit_code_and_evidence_file(tmp_path):
    ev = make(tmp_path)
    ev.check("1 ok", True)
    ev.known("2 defect", True)
    assert ev.finish() == 0
    text = (tmp_path / "ev" / "r1.md").read_text()
    assert "1. PASS 1 ok" in text and "KNOWN" in text
    ev2 = make(tmp_path)
    ev2.check("1 bad", False)
    assert ev2.finish() == 1


def test_header_names_journey_and_run_not_last_scenario(tmp_path):
    ev = make(tmp_path)
    ev.scenario_id = "AUT-01"
    ev.check("1 a", True)
    ev.scenario_id = "AUT-02"
    ev.check("2 b", True)
    ev.finish()
    lines = (tmp_path / "ev" / "r1.md").read_text().splitlines()
    assert lines[0] == f"# {ev.journey} -- run r1"
    assert "- scenarios: AUT-01, AUT-02" in lines
    assert "AUT-02" not in lines[0]


def test_crash_is_fail_journey_aborted(tmp_path):
    ev = make(tmp_path)
    ev.crash(RuntimeError("boom"))
    r = rows(tmp_path)[0]
    assert (r["status"], r["check_name"]) == (
        "FAIL",
        "journey aborted",
    ) and "boom" in r["observed"]
    assert ev.finish() == 1


def test_force_fail_turns_one_check_into_fail(tmp_path):
    ev = make(tmp_path, force_fail=2)
    assert ev.check("1", True) is True
    assert ev.check("2", True) is False
    assert [x["status"] for x in rows(tmp_path)] == [
        "PASS",
        "FAIL",
    ] and ev.finish() == 1


def test_from_argv_reads_force_fail(tmp_path):
    ev = Evidence.from_argv(
        "A",
        "j",
        "S",
        ["--force-fail", "3"],
        results_dir=tmp_path,
        evidence_dir=tmp_path / "ev",
        quiet=True,
    )
    assert ev.force_fail == 3


@pytest.mark.parametrize(
    "secret",
    [
        JWT,
        f"Authorization: Bearer {JWT}",
        "password=hunter2",
        '{"token": "abc123"}',
        "-----BEGIN PRIVATE KEY-----\nMIIE\n-----END PRIVATE KEY-----",
        "x-provider-signature: c2ln",
    ],
)
def test_redaction(tmp_path, secret):
    ev = make(tmp_path)
    ev.check(f"name {secret}", True, f"saw {secret}")
    ev.note(secret)
    ev.finish()
    blob = (tmp_path / "results" / "r1.jsonl").read_text() + (
        tmp_path / "ev" / "r1.md"
    ).read_text()
    for needle in ("eyJhbGci", "hunter2", "abc123", "MIIE", "c2ln"):
        assert needle not in blob
    assert "REDACTED" in blob


def test_plain_text_untouched():
    assert redact("200 balance 100.03 USDT") == "200 balance 100.03 USDT"


PHRASES = [
    '{"password": "correct horse battery staple"}',
    "{'password': 'correct horse battery staple'}",
    "password=correct horse battery staple",
    '{"db_password":"correct horse battery staple","x":1}',
    '{"access_token": "tok with spaces"}',
    r'{"secret": "say \"correct horse battery staple\" now"}',
]


@pytest.mark.parametrize("secret", PHRASES)
def test_multiword_secrets_are_redacted_everywhere(tmp_path, capsys, secret):
    ev = Evidence(
        "AUT",
        "01-x",
        "AUT-01",
        results_dir=tmp_path / "results",
        evidence_dir=tmp_path / "ev",
        run_id="r1",
        wallet_commit="abc",
    )
    ev.check("1 saw it", True, secret)
    ev.note(secret)
    ev.finish()
    outputs = {
        "console": capsys.readouterr().out,
        "jsonl": (tmp_path / "results" / "r1.jsonl").read_text(),
        "markdown": (tmp_path / "ev" / "r1.md").read_text(),
    }
    for where, blob in outputs.items():
        for word in ("correct", "horse", "battery", "staple", "tok with", "spaces"):
            assert word not in blob, f"{word!r} leaked to {where}"
        assert "REDACTED" in blob


def test_text_after_a_quoted_secret_is_kept():
    assert (
        redact('{"password": "a b c", "status": "ok"}')
        == '{"password": [REDACTED], "status": "ok"}'
    )


def test_evidence_dir_is_required(tmp_path):
    with pytest.raises(TypeError):
        Evidence("A", "j", "S", results_dir=tmp_path)


def test_classify_one_outcome():
    from harness.evidence import classify

    F, K, M = (True, False), (False, True), (False, False)
    assert classify([K, K]) == "KNOWN" and classify([F, F]) == "FIXED"
    assert classify([K, F]) == "FAIL" and classify([F, K]) == "FAIL"  # a mix
    assert classify([K, M]) == "FAIL" and classify([F, M]) == "FAIL" and classify([]) == "FAIL"
    assert classify([(True, True)]) == "FAIL"  # ambiguous
    assert classify([K, K], clean=False) == "FAIL" and classify([F, F], clean=False) == "FAIL"


def test_known_group_rows_share_the_outcome(tmp_path):
    for rows, want in (
        ([("a", False, True, "x"), ("b", False, True, "y")], "KNOWN"),
        ([("a", True, False, "x"), ("b", True, False, "y")], "FIXED"),
        ([("a", False, True, "x"), ("b", True, False, "y")], "FAIL"),
    ):
        ev = make(tmp_path)
        assert ev.known_group(rows, "ref") == want
        assert {x["status"] for x in ev.rows} == {want}
        ev.results_path.unlink()
