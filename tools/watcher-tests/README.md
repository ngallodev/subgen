# Folder watcher test tools

These scripts test subgen's folder watcher (`MONITOR=True`) against a real running server. They were written for McCloudS/subgen#401 and the pull requests linked from it, and they work with any version that logs `File: ... was added` when it queues a file, which includes `dev` and the watcher branches. Most of them talk to a subgen Docker container, so they measure what a real install sees, including a network share between the host and the container.

They are not part of CI. The CI tests for the watcher are in `tests/test_watcher.py` on the watcher branches; those need no Docker or share and finish in under a minute.

| Script | What it answers |
|---|---|
| `dogfood_container.py` | Does the watcher queue each new file once, after it has finished copying, and how long after? The main before/after check. |
| `live_server_check.py` | A smaller version of the same check that runs `subgen.py` at any git revision without Docker. |
| `share_visibility_probe.py` | How long one watchdog scan takes inside the container, and how a slow copy's size changes look from inside it (the Samba share we tested showed writes in bursts). |
| `change_detection_probe.py` | Whether folder modification times change over the share when files are added or renamed, and what a folder-only pass costs compared with watchdog's per-file scan. |
| `notify_probe.py` | Whether the container can get change notifications from an SMB server (the cifs `NOTIFY_INFO` ioctl), and how fast they arrive. |
| `concurrent_copy_backlog.py` | Reproduces the old handler's backlog: watchdog runs callbacks one at a time, so each `sleep` in a callback delays every event behind it. |
| `rsync-helper.Dockerfile` | A tiny rsync container, for hosts that have no rsync (Windows). |

Every script writes only inside a scratch folder it creates (`.subgen-dogfood-<id>`, `.subgen-probe-<id>` and so on) under the folder you give it. The probes delete theirs at the end. `dogfood_container.py` leaves its folder in place so the queued test jobs can finish, unless you pass `--cleanup`. `concurrent_copy_backlog.py` is the exception: it empties the folder you give it, so give it an empty one.

## Comparing two versions with `dogfood_container.py`

You need Docker and Python 3 on the host. The test media is made inside the container with its own ffmpeg. rsync on the host is optional; without it, use the helper container (see below).

1. Start subgen with a test folder it watches. Mount the version you want to test over `/subgen/subgen.py`:

   ```sh
   docker run -d --name subgen-test -p 9000:9000 \
     -v /path/to/old/subgen.py:/subgen/subgen.py:ro \
     -v /srv/test-media:/media \
     -e TRANSCRIBE_FOLDERS=/media -e MONITOR=True -e DEBUG=True \
     -e CONCURRENT_TRANSCRIPTIONS=0 \
     mccloud/subgen:latest
   ```

   Keep `DEBUG` on (the default): the script counts duplicate admissions from a debug line. `CONCURRENT_TRANSCRIPTIONS=0` keeps the test files queued without transcribing them. Leave it out if you also want to see the watcher under transcription load.

2. Run the script on the host:

   ```sh
   python3 dogfood_container.py --container subgen-test \
     --host-dir /srv/test-media --container-dir /media --port 9000 \
     --stop-test --big-gb 1 --pack 6 --stage-dir /srv/test-staging > old.txt
   ```

   `--stage-dir` must be on the same file system as `--host-dir` but outside every watched folder. The script copies a season pack there and then renames the whole folder into the watched one, the way Sonarr and Radarr import.

3. Recreate the container with the new `subgen.py` mounted, run the same command into `new.txt`, and compare the `SUMMARY` sections.

The script waits until subgen logs that it is watching the folder, so a long startup scan won't spoil the run. It reads its timings from `docker logs --timestamps`, so the host and container clocks don't need to agree.

### On Windows (Docker Desktop with a network share)

Windows has no rsync, so build the helper and mount the same folder into it at the same container path:

```powershell
docker build -t subgen-rsync-helper -f rsync-helper.Dockerfile .
docker run -d --name watcher-rsync-helper -v X:\test-media:/media subgen-rsync-helper
python dogfood_container.py --container subgen-test --host-dir X:\test-media --container-dir /media `
  --rsync-container watcher-rsync-helper --stop-test --big-gb 3 --pack 12 --stage-dir X:\test-staging
```

On Windows, `--big-gb` copies with `cmd /c copy`. On the share we tested, that copy set the file to its full size before writing the data, so the size alone couldn't show that the copy was still going.

### What each case checks

| Case | What good looks like |
|---|---|
| 3 copies at once, written slowly over about 15s | each queued once, after its copy ended |
| redundant admissions during those copies | 0 |
| rsync (writes a hidden temp file, then renames it) | queued once, after rsync finished |
| a `.part` file renamed in the same folder | queued once, after the rename |
| a file deleted while it is being copied | not queued |
| a file under a folder with a `.subgen_skip` marker | not queued |
| a media file copied right after an `.srt` and a new folder | queued; this shows whether ignored files hold up the queue |
| one large file (`--big-gb`) | queued after the copy ended; the script also prints the longest pause in visible size changes and whether the full size showed up before the copy ended |
| a season pack copied into a new folder (`--pack`) | every file queued, none early, none twice |
| a season pack renamed in from an unwatched folder (`--stage-dir`) | the same |
| threads after 5 `/batch` calls | at most one more than before |
| `docker stop` (`--stop-test`) | a second or two |
| tracebacks or settle errors in the log | 0 |

"Queued N s after" is the time from the end of the copy (or the rename) to subgen's `File: ... was added` line. A negative time, reported as `BEFORE`, means subgen queued a file that was still being written.

## `live_server_check.py`

```sh
SUBGEN_REPO=/path/to/subgen python3 live_server_check.py <git revision> 19100
```

It runs `subgen.py` from that revision in a temporary folder, with the `requirements.txt` packages from your current Python environment, and prints the timings for the copy, rsync and `/batch` cases. It needs ffmpeg and rsync on the path. Use it to compare two revisions on one machine without building an image.

## Results

McCloudS/subgen#401 and the pull requests linked from it have the reasoning behind each change and the runs that didn't work out. These are the before and after numbers from this script.

### Linux, local disk (Docker, `CONCURRENT_TRANSCRIPTIONS=0`)

`dev` is f73de09. "After" is the top of the watcher branches, 45d4dc0. Same machine, same command (`--stop-test --big-gb 1 --pack 6 --stage-dir ...`), run one after the other.

| | `dev` | after |
|---|---|---|
| 3 copies at once, queued after the copy ended | 9.1–20.3s | 16.8s each |
| redundant admissions during those copies | 5 | 0 |
| rsync (temp name + rename) | not queued within 240s | 16.4s |
| `.part` renamed in the same folder | not queued within 240s | 16.7s |
| deleted mid-copy / `.subgen_skip` folder | not queued / not queued | not queued / not queued |
| file after an `.srt` and a new folder | 24.4s | 16.4s |
| 1 GB file (copied in 1s) | 7.8s | 16.2s |
| 6 files copied into a new folder | 7.7–43.1s | 16.1–16.2s |
| 6 files renamed in from an unwatched folder | 10.7–46.1s | 16.0–16.1s |
| threads after 5 `/batch` calls | 58 → 69 | 63 → 64 |
| `docker stop` | 10.5s | 10.6s |

The pack times on `dev` spread out because watchdog runs callbacks one at a time and the old handler sleeps in each one, so the sixth file waits behind the other five. `docker stop` hit Docker's 10s limit on both versions with this local image; on the Windows machine below it takes 1.5 to 2.6s.

### Windows 10 machine, Samba share, subgen transcribing as it runs

This is the slowest setup we tested: a Windows 10 machine on the network, writing to a Samba share on a ZFS pool of 2.5" 5400rpm laptop drives. Its numbers are the high end. The slowness comes from the share, not from subgen.

Same command for both (`--stop-test --big-gb 3 --pack 12 --stage-dir ...`). `dev` is f73de09 and "after" is 45d4dc0. The season packs were run on 05f01e6, the commit before the lock check. The lock check only adds one file open before a file is queued.

| | `dev` | after |
|---|---|---|
| 3 copies at once, queued after the copy ended | one 1.7s **before** its copy ended; the others 5.5s and 12.6s after | 17.6–17.7s |
| redundant admissions during those copies | 0 | 0 |
| rsync (temp name + rename) | 32.2s | 15.1s |
| `.part` renamed in the same folder | not queued within 240s | 16.2s |
| deleted mid-copy / `.subgen_skip` folder | not queued / not queued | not queued / not queued |
| file after an `.srt` and a new folder | 13.7s | 16.4s |
| 3 GB file (`cmd /c copy`, 26s) | 3.3s, after a failed probe mid-copy | 16.9s |
| 12 files copied into a new folder | 18.6–213.4s | 65.5–90.3s |
| 12 files renamed in from an unwatched folder | 94.4–173.0s | 145.0–146.0s |
| threads after 5 `/batch` calls | 8 → 19 | 11 → 12 |
| `docker stop` | 1.5s | 2.6s |

The early copy on `dev` was transcribed while it was still being copied. When the copy finished, `dev` saw the file again and skipped it because subtitles already existed, so the finished file kept subtitles made while it was still being copied. An earlier `dev` run on the same machine queued its three copies 10.1–16.8s after they ended and never queued the rsync file, so `dev`'s results here vary from run to run.

The 3 GB copy set the file to its full size 25.6s before the copy ended, so the size alone couldn't show that it was still being written. On this share the file stayed locked while the copy ran. `dev` tried to probe it mid-copy, the probe failed with "Device or resource busy", and `dev` dropped it. It was queued 3.3s after the copy ended, when the end of the copy produced another change event for the file. With the change, the watcher opens each file before queueing it, finds the lock, and waits another window.

The pack rows are hard to compare, because both versions were transcribing the 3 GB file at the time, and subgen's ffmpeg read it over the same share for almost 4 minutes. In the "after" run that delayed the watcher's scans: it saw the copied pack about 40s late and the moved pack about 2 minutes late, then queued each file 15–16s after it saw it. On `dev`, the copied pack overlapped the read and the moved pack came entirely after it. `dev`'s files are also queued one at a time, behind each callback's wait of 7s or more.

The "after" settle window is 15s by default (`WATCH_SETTLE_SECONDS`), so about 16 to 17s after the last change is the expected time. `dev` is often faster because it waits 5s and then queues the file as soon as two size checks 2s apart agree. On this share that is too short: the share shows a copy's writes in bursts, and one copy's size stood still for 5.1s while the host was still writing. The first version of these changes had a 5s window and queued files mid-copy here, which is why the window is longer.
