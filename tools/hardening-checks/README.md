# Live checks for the webhook, scan, queue file and watcher fixes

`hardening_check.py` starts a real subgen, drives it over HTTP and the file system, and
prints `PASS`, `FAIL` or `SKIP` for each check. Run it on the current code and on the fixed
code and compare the two summaries. It is not part of the pytest suite.

It runs subgen either as a local process (`--mode local`) or in a Docker container with the
`subgen.py` and `language_code.py` under test mounted over the image's copies (`--mode docker`).
The host needs only Python 3.9+ and, for Docker mode, Docker. Nothing else is installed.

## What it checks

| Check | Setup | Before the fix | After |
|---|---|---|---|
| `no_user_agent` | `POST /jellyfin` and `/plex` with no `User-Agent` header | `/jellyfin` returns 500 | both return 200 with the "not a properly configured webhook" message |
| `jellyfin_bad_replies` | a fake Jellyfin whose `/Users` returns 500, then an item with no `Path` | the webhook returns 500 | 200, and the error is logged |
| `silent_server` | a fake Jellyfin and Plex that accept the connection and never answer | neither webhook answers within 45 s | both answer after the 30 s timeout |
| `uppercase_subtitle` | `/batch` on two videos with English audio, one next to `upper.EN.SRT`, one next to `lower.en.srt` | the `.EN.SRT` video is queued | neither is queued |
| `queue_write_failure` | `QUEUE_FILE` points at a folder, so every save fails at the rename (even as root) | about 30 failed saves in 30 s and a `.tmp` file left behind | 4 or 5 failed saves (1, 2, 4, 8, 16 s apart) and no `.tmp` file |
| `probe_cache_wal` | a probe cache file in the work folder, then a graceful stop | `probe-cache.sqlite-wal` is still there | removed |
| `mount_carriage_return` | Linux, local mode only: in a user namespace, a tmpfs mounted at a folder whose name has a carriage return, inside a ramfs folder | watched as `ramfs` (polling) | watched with events as `tmpfs` |

The fake media server runs inside the script. In Docker mode the container reaches it at
`host.docker.internal`. Test media is 3 s of black video with a tone, made with ffmpeg (inside
the container in Docker mode). `CONCURRENT_TRANSCRIPTIONS=0` keeps jobs queued, so nothing
is transcribed and no model is needed for the checks.

## Run

Local mode, from a subgen checkout with its requirements installed and ffmpeg on PATH:

    python tools/hardening-checks/hardening_check.py --code /path/to/old --label old
    python tools/hardening-checks/hardening_check.py --label new

Docker mode:

    python tools/hardening-checks/hardening_check.py --mode docker --image mccloud/subgen:cpu --code /path/to/old --label old
    python tools/hardening-checks/hardening_check.py --mode docker --image mccloud/subgen:cpu --code /path/to/new --label new

`--code` is a folder holding the `subgen.py` and `language_code.py` to test (default: this
checkout). Other options:

- `--workdir DIR` scratch folder (default: a new temp folder, deleted unless a check failed)
- `--keep` keep the scratch folder
- `--only a,b` run only some checks
- `--model-path DIR` local mode: reuse a model folder
- `--timeout SECONDS` how long to wait for subgen to start (default 900)

A run takes one to two minutes, longer with the work folder on a network share. The exit code is 0 when no check failed.

## Reading the output

The summary lists each check with what it measured, the number of tracebacks in subgen's
log and where the log is. Tracebacks are expected on both versions: the checks make
requests fail on purpose, and the fixed code logs them with `logging.exception`.

- `silent_server` says `server saw no request`: the container could not reach the script's
  fake server. On Windows, allow Python through the firewall, or check that
  `host.docker.internal` resolves inside the container.
- `probe_cache_wal` is `SKIP` when the probe cache could not open its SQLite file in the work
  folder (the log says why). On a network share SQLite usually can't lock the file, so this is expected there; use a local `--workdir`.
- `mount_carriage_return` is `SKIP` outside Linux local mode. On a host that is out of inotify
  instances, the fixed code tries events, logs that it fell back to polling, and the check
  still passes, because the choice of events is what it tests.

## Results

`dev` is c22a177. "Fixed" is `dev` with all six pieces applied (branch `hardening/all-pieces`).

| Check | `dev` | Fixed |
|---|---|---|
| `no_user_agent` | `/jellyfin` 500 | 200 on both |
| `jellyfin_bad_replies` | 500, 500 | 200, 200 |
| `silent_server` | no reply within 45 s | reply after 30.0 to 30.1 s |
| `uppercase_subtitle` | 1 queued | 0 queued |
| `queue_write_failure` | 23 to 30 failed saves in 30 s, `.tmp` left | 4 failed saves, no `.tmp` |
| `probe_cache_wal` | `-wal` left after the stop | removed |
| `mount_carriage_return` | polled as `ramfs` | events, as `tmpfs` |

Where they were run:

- Linux (Debian 13, kernel 6.12), as a local process and in Docker with `mccloud/subgen:cpu`. Every check failed on `dev` and passed fixed. `mount_carriage_return` runs only here, in local mode.
- A Windows 10 machine (Docker Desktop, 22H2) with `mccloud/subgen:cpu` and `mccloud/subgen:cuda`, with the work folder on its local disk and on a network share: eight runs. Every check failed on `dev` and passed fixed, except `probe_cache_wal` on the share, where SQLite could not lock the file and subgen kept the cache in memory (an earlier version of this script reported that as a pass; it now reports `SKIP`). This machine is the slowest one tested, so its timings are the worst case: on the share `dev` managed only 23 to 28 failed saves in 30 s, and the slowest run took about 4 minutes.
