"""Import boundaries (QC-REPO-05, QC-J-05): journeys never import journeys, the harness never imports a
journey, and nothing imports the earlier suite (`wallet_e2e`).

Usage: uv run python tools/check_imports.py [--self-test] [root]
Exit 0 when clean, 1 with one line per violation. `--self-test` plants violations in a temporary
directory, expects the guard to fail on each, and exits 0 only if it did (and passes a clean tree).
"""

import ast
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".venv",
    ".git",
    "SPRINTS",
    "__pycache__",
    "results",
    ".tools",
    "node_modules",
    ".ruff_cache",
    ".pytest_cache",
}
EARLIER_SUITE = "wallet_e2e"
LOADERS = {
    "import_module",
    "__import__",
    "spec_from_file_location",
    "run_path",
    "load_source",
}


def py_files(root: Path):
    for p in sorted(root.rglob("*.py")):
        if not set(p.relative_to(root).parts) & SKIP_DIRS:
            yield p


def modules(tree: ast.AST):
    """Yield (lineno, dotted module, relative level) for every import statement."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield node.lineno, a.name, 0
        elif isinstance(node, ast.ImportFrom):
            yield node.lineno, node.module or "", node.level


def loader_strings(tree: ast.AST):
    """Yield (lineno, string) for constant string args of dynamic import / file-load calls."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in LOADERS:
                for arg in [*node.args, *(k.value for k in node.keywords)]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        yield node.lineno, arg.value


def is_journey_ref(dotted: str) -> bool:
    return any(part in {"journey", "journeys"} for part in dotted.split("."))


def check(root: Path) -> list[str]:
    problems = []
    for path in py_files(root):
        rel = path.relative_to(root)
        top = rel.parts[0]
        try:
            tree = ast.parse(path.read_text(), filename=str(rel))
        except SyntaxError as e:
            problems.append(f"{rel}: cannot parse ({e.msg})")
            continue
        in_journeys, in_harness = top == "journeys", top == "harness"
        for line, mod, level in modules(tree):
            if mod.split(".")[0] == EARLIER_SUITE:
                problems.append(f"{rel}:{line}: imports the earlier suite {mod!r}")
            if in_harness and is_journey_ref(mod):
                problems.append(f"{rel}:{line}: harness imports a journey ({mod!r})")
            if in_journeys and (is_journey_ref(mod) or level > 0):
                problems.append(
                    f"{rel}:{line}: journey imports another journey ({'.' * level}{mod!r})"
                )
        for line, text in loader_strings(tree):
            if text.split(".")[0] == EARLIER_SUITE:
                problems.append(f"{rel}:{line}: loads the earlier suite {text!r}")
            if (in_harness or in_journeys) and "journey" in text:
                problems.append(f"{rel}:{line}: dynamic load of a journey ({text!r})")
    return problems


def self_test() -> int:
    plants = {
        "journeys/aut/01-a/journey.py": "from journeys.hlt import x\n",
        "journeys/aut/02-b/journey.py": "import importlib\nimportlib.import_module('journeys.hlt.y')\n",
        "journeys/hlt/01-c/journey.py": "from . import sibling\n",
        "harness/bad.py": "import journeys.aut\n",
        "harness/bad2.py": "import runpy\nrunpy.run_path('journeys/aut/01-a/journey.py')\n",
        "tools_like.py": "from wallet_e2e.auth import service_token\n",
    }
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "harness").mkdir()
        (tmp / "harness" / "ok.py").write_text("import json\n")
        (tmp / "journeys" / "aut" / "01-a").mkdir(parents=True)
        (tmp / "journeys" / "aut" / "01-a" / "journey.py").write_text(
            "from harness import ok\n"
        )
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
        f"self-test ok: clean tree passes, all {len(plants)} planted violations caught"
    )
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--self-test"]:
        return self_test()
    root = Path(argv[0]) if argv else ROOT
    problems = check(root)
    for p in problems:
        print(f"FAIL {p}")
    if problems:
        return 1
    print(
        "OK check_imports: no journey->journey, harness->journey or earlier-suite import"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
