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

## Start Rill: localhost only (S4/T2)

**This is THE way to start Rill:**

    stack/rill.sh up        # the UI at http://127.0.0.1:9009, gRPC 127.0.0.1:49009
    stack/rill.sh status    # container and published ports
    stack/rill.sh down      # removes the container (the volume with Rill's snapshot stays)

The pinned Rill v0.92.1 has no bind-address flag: the bare `.tools/rill start rill ...` listens on `*:9009` and `*:49009`, so with the macOS
firewall off the dashboards are reachable from the LAN. **The bare `.tools/rill start` is therefore not localhost-only; do not use it for the dashboards.**
(`.tools/rill validate`, `.tools/rill query --local` and exports against a running Rill are fine: they open no listening port, `query --local` talks to the default 9009.)

How it works: `stack/rill.sh` runs the same Rill version in the container `wallet-e2e-rill`, with both ports published on `127.0.0.1` only (like the lab),
the repository mounted read-only (so `results/*.jsonl` and the models are the ones in the working tree), Rill's runtime state in the docker volume
`wallet-e2e-rill-state` (the host `rill/tmp` is hidden behind it, the container's snapshot is separate from any host Rill) and the lab database read
through `rill_reader` (password from the git-ignored `rill/.env`, never printed). Inside the container the lab database is the host's `127.0.0.1:5433`, reached
as `host.docker.internal`: `stack/rill-postgres.yaml` is mounted over `rill/connectors/postgres.yaml` for that (same role, same password). No sudo, no
firewall or system setting.

**Supported platform: macOS on Apple silicon with Docker Desktop only.** `stack/rill.sh up` checks `uname -sm` = `Darwin arm64` and `docker info` = `Docker Desktop` and
refuses (exit 2) otherwise; `down`, `status` and `logs` work anywhere. Why: the binary and the image are pinned for arm64, and the lab's Postgres is published only on
`127.0.0.1:5433`, which the container reaches through Docker Desktop's `host.docker.internal` (native Linux Docker's host gateway does not reach a loopback-only port).

### Other platforms

There is no localhost-only start for them yet, and the bare `.tools/rill start` listens on all interfaces. On another platform run Rill only on a trusted or isolated network,
or behind your own firewall, or ask for a task that adds the platform.

One-time setup (Linux arm64 binary for the container; the macOS binary above stays for `validate` and `query`):

    mkdir -p .tools/linux
    curl -sSL -o .tools/linux/rill_linux_arm64.zip https://github.com/rilldata/rill/releases/download/v0.92.1/rill_linux_arm64.zip
    shasum -a 256 .tools/linux/rill_linux_arm64.zip   # 96839923f8e0c39e37cb3b7fffb5e3948581a41145854612b5735cd4547a03fc (equals the release checksums.txt line)
    unzip -o -q .tools/linux/rill_linux_arm64.zip -d .tools/linux

`stack/rill.sh up` checks the extracted binary against its SHA256 (`c2e6a960b80ffde3bc49c7e9971071165c4791b49bbb65c7c26ad9da2520328f`), builds the image
`wallet-e2e-rill:v0.92.1` once from `stack/Dockerfile.rill` (debian bookworm-slim pinned by digest + `ca-certificates`; needs the network once) and mounts the
binary: nothing is downloaded at start by the script. Rill's DuckDB itself downloads its extensions from `extensions.duckdb.org` on first use (as the macOS
binary does into `~/.duckdb`), which is why the container needs the network and the CA certificates.

Other ports: `RILL_PORT=19009 RILL_PORT_GRPC=59009 stack/rill.sh up` (then `rill query --local` cannot be used: it only talks to 9009).
Reset the snapshot: `stack/rill.sh down && docker volume rm wallet-e2e-rill-state`.

### Refresh and the latest-run window

- The `lab_*` models read the lab database into DuckDB. Their `refresh: every: 5m` schedule only runs when the model also sets `refresh.run_in_dev: true`
  (a local `rill start` never runs schedules otherwise: the snapshot stays at the first read; S4/T1, shown on a scratch copy). All six `lab_*` models set it, so
  the snapshot is re-read every 5 minutes while Rill runs; right after a run the dashboards can lag by up to 5 minutes (`stack/rill.sh down` + volume removal forces a re-read). After changing models run `stack/rill.sh down && stack/rill.sh up` (the container's file watch on the mounted folder was not tested).
- "In the latest run" (`in_latest_run`) is the window from the run's first journey start to its last recorded check (`latest_run.run_started_at` to
  `latest_run.run_ended_at`): writes after the run (for example `stack/smoke.py`) do not count in it; the plain measures are whole-lab history.
  `uv run python tools/check_dashboards.py` proves the equality with the database (it waits for the refresh).
- New result files and the browser (S4/T4): Rill invalidates a dashboard's cached answers only when the model under its metrics view is refreshed, and a view over `results/*.jsonl` is
  never refreshed by a new file. Without the schedule on `rill/models/results.yaml` (`refresh: every: 1m`, `run_in_dev: true`) the E2E runs dashboard kept answering the old latest run until the
  container was restarted. With it, a new run shows in the E2E runs and Coverage dashboards within about a minute. The explore dashboards E2E runs, Money flow, Gameplay and Refusals open on
  "All time" (`defaults: time_range: inf`) instead of Rill's built-in "Last 6 Hours", so the "in the latest run" measures are not cut by a time filter. Limits that remain: Money flow, Gameplay and Refusals "in the latest run"
  follow the lab models (up to 5 minutes after a run, 0 until then), and a dashboard query can fail for a few seconds while a lab model is re-read (reload).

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
| Start (UI and backend, localhost only, port 9009) | `stack/rill.sh up` (see above); the bare `.tools/rill start rill --no-open [--no-ui]` listens on `*:9009` and `*:49009`: **not localhost-only** |
| Query a running project | `.tools/rill query --local --path rill --sql "select ..."` |
| Export (task 3 AC3) | `.tools/rill query --local --path rill --format csv --limit 10000 --sql "select ..."` (`--format json` also works). **Always pass `--limit`**: the default is 100 rows and the output is silently truncated. Verified: `--limit 10000` on `select * from results` gave 2529 lines (header + 2528 rows); `--limit 100000` exited 1 with no output, so keep the limit at or below 10000 and compare the line count with `select count(*)`. |
| New result files | nothing: the model is a view over the glob, a new file showed on the next query (2528 -> 2529 rows) without restart or `--reset` |

Note: `rill query --local` talks to the default port 9009 only, so start Rill without custom ports.
Stop it with `stack/rill.sh down` (only the container `wallet-e2e-rill`). Never `pkill -f`: it would kill Rill servers of other worktrees.
`.tools/rill validate rill` refuses to run while a host `.tools/rill start` runs for the same folder (stop that one first); a running `stack/rill.sh` container does not block it.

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
