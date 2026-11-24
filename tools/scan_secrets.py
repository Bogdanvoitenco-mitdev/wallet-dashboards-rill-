"""Secret scan for evidence and result files (QC-J-01 negative half, rule 9).

Fails on JWT-shaped strings, PEM blocks and `Authorization` values / Bearer tokens that are not redacted.
Usage: uv run python tools/scan_secrets.py [--self-test] PATH...   (files or directories; a missing path is
skipped with a note). Findings print file, line and kind, never the matched text.
`--self-test` plants secrets in a temporary directory, expects the guard to fail, and exits 0 only if it did.
"""

import json
import re
import sys
import tempfile
from pathlib import Path

PATTERNS = {
    "JWT-shaped string": re.compile(
        r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"
    ),
    "PEM block": re.compile(r"-----BEGIN [A-Z0-9 ]+-----"),
    # `\\*+` lets the key and quotes carry JSON escapes; the possessive quantifiers stop the optional quote and
    # backslashes from backtracking, so a complete `"[REDACTED]"` (optionally behind a scheme word) is never flagged.
    "Authorization value": re.compile(
        r"(?i)\bauthorization\\*+[\"']?+\s*+[:=]\s*+\\*+[\"']?+(?!(?:(?:bearer|basic)\s+)?\[REDACTED)\S"
    ),
    "Bearer token": re.compile(r"(?i)\bbearer\s+(?!\[REDACTED)[A-Za-z0-9._~+/=-]{8,}"),
}


def json_views(value, depth: int = 0):
    """Yield text views of a parsed JSON value: every string, `key: value` for every dict item, and the
    contents of strings that are themselves JSON (escaped observations), to any reasonable depth."""
    if depth > 6:
        return
    if isinstance(value, dict):
        for k, v in value.items():
            yield f"{k}: {v if isinstance(v, str) else ''}"
            yield from json_views(v, depth + 1)
    elif isinstance(value, list):
        for v in value:
            yield from json_views(v, depth + 1)
    elif isinstance(value, str):
        yield value
        if value[:1] in "{[":
            try:
                inner = json.loads(value)
            except ValueError:
                return
            yield from json_views(inner, depth + 1)


def line_views(line: str):
    yield line
    if line[:1] in "{[":
        try:
            yield from json_views(json.loads(line))
        except ValueError:
            pass


def scan_file(path: Path) -> list[str]:
    try:
        text = path.read_text(errors="replace")
    except OSError as e:
        return [f"{path}: unreadable ({e.strerror})"]
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        kinds = {
            kind
            for view in line_views(line)
            for kind, rx in PATTERNS.items()
            if rx.search(view)
        }
        out += [f"{path}:{n}: {kind}" for kind in sorted(kinds)]
    return out


def scan(paths: list[Path]) -> list[str]:
    findings = []
    for p in paths:
        if not p.exists():
            print(f"skip {p} (missing)")
            continue
        files = sorted(f for f in p.rglob("*") if f.is_file()) if p.is_dir() else [p]
        for f in files:
            findings += scan_file(f)
    return findings


def self_test() -> int:
    jwt = "eyJ" + "hbGciOiJSUzI1NiJ9" + ".eyJzdWIiOiJ4In0" + ".c2lnbmF0dXJl"
    esc = lambda **kw: json.dumps({"observed": json.dumps(kw)}) + "\n"
    plants = {
        "jwt.md": f"- saw {jwt}\n",
        "jwt_escaped.jsonl": esc(note=jwt),
        "pem.jsonl": '{"observed": "-----BEGIN ' + 'PRIVATE KEY-----\\nMIIE"}\n',
        "auth.md": "Authorization: " + "Basic abcdef\n",
        "auth_json.jsonl": json.dumps({"Authorization": "Basic " + "abcdef"}) + "\n",
        "auth_escaped.jsonl": esc(Authorization="Basic " + "abcdef"),
        "auth_escaped_deep.jsonl": json.dumps(
            {"observed": esc(Authorization="Basic " + "abcdef")}
        )
        + "\n",
        "bearer.txt": "sent Bearer " + "abcdefgh12345678\n",
    }
    clean_text = {  # complete redacted values and plain mentions must pass, in every representation
        "a.md": "- PASS AUT-01a no Authorization header -> 401\n- Authorization: [REDACTED]\n- Bearer [REDACTED]\n",
        "b.md": 'Authorization: Bearer [REDACTED]\nauthorization = "[REDACTED]"\n',
        "c.jsonl": json.dumps({"Authorization": "[REDACTED]"})
        + "\n"
        + json.dumps({"observed": "Bearer [REDACTED]"})
        + "\n",
        "d.jsonl": esc(Authorization="[REDACTED]")
        + esc(Authorization="Bearer [REDACTED]"),
    }
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "clean").mkdir()
        for name, text in clean_text.items():
            (tmp / "clean" / name).write_text(text)
        clean = scan([tmp / "clean"])
        (tmp / "dirty").mkdir()
        for name, text in plants.items():
            (tmp / "dirty" / name).write_text(text)
        found = scan([tmp / "dirty"])
    missed = [n for n in plants if not any(f"/{n}:" in f for f in found)]
    if clean or missed:
        print(
            f"self-test FAILED: clean text flagged {clean}; planted secrets not caught: {missed}"
        )
        return 1
    print(
        f"self-test ok: {len(clean_text)} clean files pass, all {len(plants)} planted secrets caught"
    )
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--self-test"]:
        return self_test()
    if not argv:
        print("usage: scan_secrets.py [--self-test] PATH...")
        return 2
    findings = scan([Path(a) for a in argv])
    for f in findings:
        print(f"FAIL {f}")
    if findings:
        return 1
    print("OK scan_secrets: no JWT, PEM or Authorization value found")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
