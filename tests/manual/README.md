# Manual dogfood script

`dogfood.py` starts a real subgen on a scratch folder and exercises the queue and
folder-watcher changes end to end. It is not part of the pytest suite.

## What it tests

- **watcher**: a file dropped into the watched folder is admitted and completed.
- **restart**: with a backlog of jobs, subgen is stopped gracefully, `queue.json`
  must list the unfinished jobs, and a restart must finish them. The shutdown time is reported.
- **upload**: `POST /asr` and `POST /v1/audio/transcriptions` return 200, and two
  identical concurrent uploads both succeed.
- **status**: `/status` counters are printed and checked for consistency
  (`persist_failures` is 0, `admitted` >= `completed`). Per-outcome counters
  (`written`, `no_speech`, `skipped`, `failed`) are shown when the build reports them.

Generated media is a sine tone, so those jobs are expected to end as `no_speech`.
Use `--sample` to add a real speech file and see a subtitle written.

## Prerequisites

- Python 3.11+
- `ffmpeg` and `ffprobe` on PATH
- `pip install -r requirements.txt` from the repo root
- The first run downloads the `tiny` Whisper model (about 75 MB). Pass `--model-path`
  to reuse a model directory on later runs.

## Run

    python tests/manual/dogfood.py

Options:

- `--workdir DIR` scratch directory (default: a new temp dir, deleted at the end unless `--keep`; a directory you pass here is never deleted)
- `--keep` keep the scratch directory (logs, queue.json, media)
- `--model-path DIR` reuse an existing model directory
- `--sample FILE` also copy a real speech file into the watched folder
- `--watch-mode MODE` `WATCH_MODE` for subgen (default `poll`)
- `--timeout SECONDS` startup and per-wait limit (default 600)
- `--only a,b` run some of: `watcher,restart,upload,status`

The script picks a free port, writes subgen's log to `subgen.log` in the work
directory (path is printed), and always stops subgen when it finishes. Exit code is 0
when nothing failed, 1 otherwise.

## Reading the output

Each scenario prints `PASS`, `FAIL` or `SKIP` with a reason and its time. `SKIP` on
`restart` means no backlog formed (the machine was too fast), so the check did not run.
A summary block at the end lists platform, Python, ffmpeg, git commit, results,
shutdown seconds and the final `/status` JSON.

## Reporting results

Paste the whole summary block and the `/status` JSON into an issue comment. For a
failure, also attach the tail of `subgen.log` (use `--keep`).
On Windows the restart check stops subgen with CTRL_BREAK; say so if it fell back to a hard kill
("did not exit within ... killing it").
