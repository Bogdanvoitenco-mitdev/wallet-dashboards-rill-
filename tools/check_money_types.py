"""No float money (QC-J-08, AGENTS.md: Decimal only).

In every file of `harness/` and `journeys/`:
- a call `float(...)` or `builtins.float(...)` fails, and so does aliasing the builtin (`f = float`);
- every float literal fails, except a time value: one assigned to a name, or passed as a keyword, whose name
  contains timeout, delay, interval, sleep or backoff, or passed to a `sleep(...)` call.
There is no money-keyword heuristic: a helper such as `harness/fees.py` with `return 0.1` fails.
Usage: uv run python tools/check_money_types.py [--self-test] [root]
Exit 0 when clean, 1 with one line per violation. `--self-test` plants violations in a temporary directory,
expects the guard to fail on each, and exits 0 only if it did.
"""

import ast
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCOPES = ("harness", "journeys")
TIME_NAME = re.compile(r"timeout|delay|interval|sleep|backoff", re.IGNORECASE)


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def time_literals(tree: ast.AST) -> set[int]:
    """ids of float constant nodes that are time values (the allow-list)."""
    ok = set()

    def mark(value):
        for n in ast.walk(value):
            if isinstance(n, ast.Constant) and isinstance(n.value, float):
                ok.add(id(n))

    for node in ast.walk(tree):
        if (
            (
                isinstance(node, ast.AnnAssign)
                and node.value is not None
                and TIME_NAME.search(_name(node.target))
            )
            or isinstance(node, ast.Assign)
            and any(TIME_NAME.search(_name(t)) for t in node.targets)
        ):
            mark(node.value)
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg and TIME_NAME.search(kw.arg):
                    mark(kw.value)
            if _name(node.func) == "sleep":
                for a in node.args:
                    mark(a)
    return ok


def check(root: Path) -> list[str]:
    problems = []
    for scope in SCOPES:
        for path in (
            sorted((root / scope).rglob("*.py")) if (root / scope).is_dir() else []
        ):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(root)
            try:
                tree = ast.parse(path.read_text(), filename=str(rel))
            except SyntaxError as e:
                problems.append(f"{rel}: cannot parse ({e.msg})")
                continue
            allowed = time_literals(tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    f = node.func
                    if (isinstance(f, ast.Name) and f.id == "float") or (
                        isinstance(f, ast.Attribute)
                        and f.attr == "float"
                        and _name(f.value) == "builtins"
                    ):
                        problems.append(f"{rel}:{node.lineno}: float() call")
                elif (
                    isinstance(node, ast.Assign)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "float"
                ):
                    problems.append(f"{rel}:{node.lineno}: aliases the builtin float")
                elif (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, float)
                    and id(node) not in allowed
                ):
                    problems.append(
                        f"{rel}:{node.lineno}: float literal {node.value!r}"
                    )
    return problems


def self_test() -> int:
    plants = {
        "harness/call.py": "def f(x):\n    return float(x)\n",
        "harness/lit.py": "amount = 0.1\n",
        "harness/fees.py": "def fee():\n    return 0.1\n",  # no money keyword at all
        "harness/builtin.py": "import builtins\nx = builtins.float('1')\n",
        "harness/alias.py": "f = float\n",
        "harness/slow.py": "rate = 1.5\ntimeout_helper = 3\n",
        "journeys/aut/01-a/journey.py": "from decimal import Decimal\nbalance = Decimal(100.5)\n",
    }
    controls = {  # legitimate time values must not be flagged
        "harness/timeout.py": "timeout_s: float = 10.0\nclient = make(timeout=5.0)\nsleep(0.5)\ntime.sleep(1.5)\n",
        "harness/ok.py": "from decimal import Decimal\nx = Decimal('0.1')\nisinstance(x, float)\n",
    }
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for rel, src in controls.items():
            f = tmp / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(src)
        clean = check(tmp)
        for rel, src in plants.items():
            f = tmp / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(src)
        found = check(tmp)
    missed = [rel for rel in plants if not any(p.startswith(rel + ":") for p in found)]
    if clean or missed:
        print(
            f"self-test FAILED: clean tree flagged {clean}; planted violations not caught: {missed}"
        )
        return 1
    print(
        f"self-test ok: time values pass, all {len(plants)} planted violations caught"
    )
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--self-test"]:
        return self_test()
    problems = check(Path(argv[0]) if argv else ROOT)
    for p in problems:
        print(f"FAIL {p}")
    if problems:
        return 1
    print(
        "OK check_money_types: no float() and no non-time float literals in harness/ and journeys/"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
