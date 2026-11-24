# Rill on arm64 (S3/T1 probe)

**Result: Rill loads `results/*.jsonl` directly. No `results` table is needed.**

## Pinned binary

- Version: `v0.92.1` (build commit 83c38374eafaff0f00c927d9ecfc3173b5076d8a, 2026-11-19), official release, darwin arm64
- URL: `https://github.com/rilldata/rill/releases/download/v0.92.1/rill_darwin_arm64.zip`
- SHA256 of the zip: `b7eef284bc3cd35ea278509ff692a1a39c9ff12e988d0e7f861f3f5745f46189` (equals the line in the release `checksums.txt`)
- SHA256 of the extracted `rill` binary: `77f7b75efc9f05b592ecb24e08190b5692f4d9204cf236179eb651dbc749c580`
- Lives only in `.tools/` (git-ignored).

```
mkdir -p .tools
curl -sSL -o .tools/rill.zip https://github.com/rilldata/rill/releases/download/v0.92.1/rill_darwin_arm64.zip
shasum -a 256 .tools/rill.zip      # must print the zip SHA256 above
unzip -o -q .tools/rill.zip -d .tools
.tools/rill version                # rill version v0.92.1 ...
```

## Project layout (tasks 2 to 4 add under `rill/`)

- `rill/rill.yaml`: project file (`olap_connector: duckdb`).
- `rill/models/results.yaml`: one model over every result file:
  `select * from read_json_auto('../results/*.jsonl', union_by_name = true)` (path is relative to `rill/`, so it reads the repo's `results/`).
- Add sources, further models, metrics views and dashboards as files in `rill/models/`, `rill/metrics/`, `rill/dashboards/`.
- `rill/tmp/` is Rill's runtime state (git-ignored).
- Column types, from `describe results` in Rill: `started_at` TIMESTAMP, `check_no` BIGINT, `duration_ms` BIGINT, the other 8 columns VARCHAR.
- The glob also holds the `ZZZ` negative-proof rows (3 FAIL, 3 runs): dashboards must filter `category <> 'ZZZ'`.

## Commands (all run from the repository root)

| Purpose | Command |
|---|---|
| Version | `.tools/rill version` |
| Validate the project (no server) | `.tools/rill validate rill` |
| Start (backend only, port 9009) | `.tools/rill start rill --no-open --no-ui` |
| Start with the UI | `.tools/rill start rill --no-open` |
| Query a running project | `.tools/rill query --local --path rill --sql "select ..."` |
| Export (task 3 AC3) | `.tools/rill query --local --path rill --format csv --limit 10000 --sql "select ..."` (`--format json` also works). **Always pass `--limit`**: the default is 100 rows and the output is silently truncated. Verified: `--limit 10000` on `select * from results` gave 2529 lines (header + 2528 rows); `--limit 100000` exited 1 with no output, so keep the limit at or below 10000 and compare the line count with `select count(*)`. |
| New result files | nothing: the model is a view over the glob, a new file showed on the next query (2528 -> 2529 rows) without restart or `--reset` |

Note: `rill query --local` talks to the default port 9009 only, so start Rill without `--port`.
Stop it with Ctrl-C, or `kill <PID>` of the process you started. Never `pkill -f`: it would kill Rill servers of other worktrees.

## Probe run

Input: all 35 `results/*.jsonl` files copied from the S2 checkout's `results/` (35 runs, 2528 rows, copied, not moved).

```
.tools/rill validate rill            # exit 0, "Validation completed successfully", model results Idle, no error
.tools/rill start rill --no-open --no-ui
.tools/rill query --local --path rill --sql "select category, status, count(*) n, count(distinct run_id) runs from results group by all order by 1,2"
```

Returned rows per category and status (AUT PASS 1683, HLT PASS 132, MNY KNOWN 9, ...), 2528 rows in total, matching `cat results/*.jsonl | wc -l` and 35 distinct `run_id`.

## Not probed here

Postgres / lab database connector (how a DSN reaches Rill: `-e KEY=VALUE`, `.env`, `--connector`): not probed. This run had no database or stack access; task 2 establishes it. Do not assume it works.

## Fallback (not built)

Not needed. Had it failed, the plan was a `results` table in `stack/` with the same 11 columns as the jsonl row, written by the harness.

## Evidence header (criterion 4, JO-03)

`harness/evidence.py` now writes `# <journey> -- run <run_id>` plus a `- scenarios:` line built from the rows, instead of naming the last scenario id.
