#!/usr/bin/env python3
"""Exercise subgen's folder watcher in a running container and measure it from the logs.

Run on the Docker host, against a container started with MONITOR=True:

  python3 dogfood_container.py --container subgen \
      --host-dir /mnt/media/tv --container-dir /tv --port 9000 [--stop-test]

It creates a scratch folder <host-dir>/.subgen-dogfood-<id>, runs each scenario there,
reads `docker logs` for the "File: ... was added" lines (INFO) and the
"Ignored: ... is already queued or processing" lines (DEBUG, on by default), prints a
summary, and leaves the scratch folder in place so the queued test jobs can finish
(pass --cleanup to delete it at the end anyway). Run it once on the current image and
once on the new one and compare. Test media is 20s of generated tone, so any transcription the
server does for it is short. --stop-test also times `docker stop` + `docker start`,
which restarts the service.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from datetime import datetime, timezone

ap = argparse.ArgumentParser()
ap.add_argument("--container", required=True)
ap.add_argument("--host-dir", required=True, help="a watched folder, as seen on the host")
ap.add_argument("--container-dir", required=True, help="the same folder inside the container")
ap.add_argument("--port", type=int, default=9000)
ap.add_argument("--stop-test", action="store_true", help="also time docker stop/start (restarts subgen)")
ap.add_argument("--wait", type=int, default=240, help="max seconds to wait for each admission")
ap.add_argument("--rsync-container",
                help="run rsync inside this helper container (for hosts without rsync, e.g. Windows); "
                     "it must mount the watched folder at the same --container-dir path")
ap.add_argument("--ready-timeout", type=int, default=3600,
                help="max seconds to wait for subgen to start watching --container-dir")
ap.add_argument("--big-gb", type=float, default=0,
                help="also copy one real-size file of about this many GB (raw video, so it is cheap to "
                     "make and short to transcribe) and record, from inside the container, the longest "
                     "time its size stayed the same while it was still being copied")
ap.add_argument("--pack", type=int, default=0,
                help="also copy a season pack of this many files into a new folder at once")
ap.add_argument("--stage-dir",
                help="with --pack: a host folder on the same share but NOT watched; the pack is copied "
                     "there first and then renamed into the watched folder in one move, like Sonarr/Radarr")
ap.add_argument("--cleanup", action="store_true",
                help="delete the scratch folder at the end (only if subgen has finished its test jobs)")
args = ap.parse_args()

run = uuid.uuid4().hex[:6]
scratch_host = os.path.join(args.host_dir, f".subgen-dogfood-{run}")
scratch_ctr = f"{args.container_dir.rstrip('/')}/.subgen-dogfood-{run}"  # container paths always use /
work = tempfile.mkdtemp(prefix="subgen-dogfood-")  # outside the watched folders
since = str(int(time.time()) - 1)  # unix time, so docker reads it the same on any host timezone
results = []


def sh(*cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw).stdout


def logs(timestamps=False):
    cmd = ["docker", "logs", "--since", since] + (["--timestamps"] if timestamps else []) + [args.container]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return out.stdout + out.stderr


def admissions():
    """{file name: [unix time of each "was added" line]}, from docker's own log timestamps."""
    found = {}
    for m in re.finditer(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z .*File: .*?/([^/\n]+) was added",
                         logs(timestamps=True), re.M):
        t = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        t += float("0" + m.group(2)[:7]) if m.group(2) else 0.0
        found.setdefault(m.group(3), []).append(t)
    return found


def added_names():
    return set(admissions())


def redundant(name):
    return logs().count(f"Ignored: {name} is already queued or processing")


def wait_added(name, start):
    """Seconds from `start` to the FIRST admission of `name` (negative = queued before `start`)."""
    deadline = time.time() + args.wait
    while time.time() < deadline:
        times = admissions().get(name)
        if times:
            return times[0] - start
        time.sleep(0.5)
    return None


def describe(name, lag, what):
    if lag is None:
        return "NOT queued"
    times = len(admissions().get(name, []))
    extra = f" (admitted {times} times: BAD)" if times > 1 else ""
    if lag < 0:
        return f"queued {-lag:.1f}s BEFORE {what} (BAD: admitted while still being written){extra}"
    return f"queued {lag:.1f}s after {what}{extra}"


def threads():
    # Skip this shell itself ($$): its own command line contains "subgen.py" too.
    cmd = ("for p in /proc/[0-9]*; do [ \"${p#/proc/}\" = \"$$\" ] && continue; "
           "c=$(tr '\\0' ' ' < $p/cmdline 2>/dev/null); "
           "case \"$c\" in *python*subgen.py*) ls $p/task | wc -l;; esac; done")
    # A wrapper shell or launcher can match too; subgen itself is the one with the most threads.
    counts = [int(x) for x in sh("docker", "exec", args.container, "sh", "-c", cmd).split()]
    return max(counts, default=0)


def wait_for_watcher():
    """Don't start until subgen is watching a folder that contains --container-dir.

    subgen only starts watching after its startup scan of every TRANSCRIBE_FOLDERS entry ends,
    which can take many minutes on a big network share. Files dropped before then are never
    reported by the watcher, so a run started too early measures nothing."""
    target = args.container_dir.rstrip("/")
    deadline = time.time() + args.ready_timeout
    while True:
        full = subprocess.run(["docker", "logs", args.container], capture_output=True, text=True, encoding="utf-8", errors="replace")
        text = full.stdout + full.stderr
        roots = [r.strip().rstrip("/") for r in re.findall(r"Watching for new files in (.+?)(?: \([\w ]+, [^()]*\))?$", text, re.M)]
        if roots:
            ok = any(target == r or target.startswith(r + "/") for r in roots)
        else:  # code without per-folder lines only logs this once, after the startup scan
            ok = "Now watching for new files" in text
        if ok:
            print(f"subgen is watching {target}" + (f" (watched: {', '.join(sorted(set(roots)))})" if roots else ""),
                  flush=True)
            return
        if time.time() > deadline:
            sys.exit(f"subgen is not watching {target} after {args.ready_timeout}s; is MONITOR=True, and is "
                     f"--container-dir inside TRANSCRIBE_FOLDERS? (watched so far: {roots or 'none'})")
        print("waiting for subgen to finish its startup scan and start watching...", flush=True)
        time.sleep(15)


SAMPLER = r'''
import os, sys, time
path, final, limit = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
t0 = time.time(); last = None; still = None
while time.time() - t0 < limit:
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    now = time.time()
    if size != last:
        print(f"{now:.3f} {size}", flush=True)
        last, still = size, now
    elif size == final and now - still > 20:
        break
    time.sleep(0.1)
'''


def sample_sizes(ctr_path, final, limit):
    """Start a sampler in the container that prints "<time> <size>" each time the size it sees changes."""
    return subprocess.Popen(["docker", "exec", args.container, "python3", "-c", SAMPLER, ctr_path,
                             str(final), str(limit)], stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")


def longest_pause(lines, final):
    """Longest time the container saw no size change before the file reached its final size."""
    points = [(float(t), int(n)) for t, n in (line.split() for line in lines if line.strip())]
    seen = [(t, n) for t, n in points if n >= 0]
    done = next((t for t, n in seen if n == final), None)
    if not seen or done is None:
        return None, None
    gaps = [b[0] - a[0] for a, b in zip(seen, seen[1:]) if b[0] <= done]
    return max(gaps, default=0.0), len(seen)


def report(label, value):
    results.append((label, value))
    print(f"{label}: {value}", flush=True)


wait_for_watcher()

# Media made inside the container (it has ffmpeg), copied out to a folder that isn't watched.
src = os.path.join(work, "source.mkv")
sh("docker", "exec", args.container, "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
   "testsrc=s=320x240:d=20", "-f", "lavfi", "-i", "sine=d=20", "-c:v", "mpeg4", "-b:v", "1M",
   "-c:a", "aac", f"/tmp/dogfood-{run}.mkv")
sh("docker", "cp", f"{args.container}:/tmp/dogfood-{run}.mkv", src)
sh("docker", "exec", args.container, "rm", "-f", f"/tmp/dogfood-{run}.mkv")
data = open(src, "rb").read()
os.makedirs(scratch_host)
time.sleep(3)

try:
    # 1. Three slow copies at once (15s each): admission delay after the copy ends, and
    #    how many redundant admissions the watcher made while they were copying.
    def slow_copy(path):
        with open(path, "wb") as f:
            step = len(data) // 60 + 1
            for i in range(0, len(data), step):
                f.write(data[i:i + step])
                f.flush()
                time.sleep(0.25)

    names = [f"copy{i}-{run}.mkv" for i in range(3)]
    ts = [threading.Thread(target=slow_copy, args=(os.path.join(scratch_host, n),)) for n in names]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    end = time.time()
    for n in names:
        lag = wait_added(n, end)
        report(f"concurrent copy {n}", describe(n, lag, "copy ended"))
    time.sleep(10)
    report("redundant admissions during concurrent copies", sum(redundant(n) for n in names))

    # 2. rsync with a temp name + rename, slow enough to span several polls.
    n = f"rsynced-{run}.mkv"
    if args.rsync_container:
        staged = f"/tmp/dogfood-rsync-{run}.mkv"
        sh("docker", "cp", src, f"{args.rsync_container}:{staged}")
        sh("docker", "exec", args.rsync_container, "rsync", "--bwlimit=500", staged,
           f"{scratch_ctr}/{n}".replace("\\", "/"))
        sh("docker", "exec", args.rsync_container, "rm", "-f", staged)
    else:
        subprocess.run(["rsync", "--bwlimit=500", src, os.path.join(scratch_host, n)], check=True)
    end = time.time()
    lag = wait_added(n, end)
    report("rsync (temp name + rename)", describe(n, lag, "rsync finished"))

    # 3. Download-client style: write under a temp name inside the folder, then rename.
    n = f"renamed-{run}.mkv"
    tmp = os.path.join(scratch_host, f"{n}.part")
    slow_copy(tmp)
    start = time.time()
    os.rename(tmp, os.path.join(scratch_host, n))
    lag = wait_added(n, start)
    report("in-folder rename from .part", describe(n, lag, "rename"))

    # 4. A file deleted half-way through its copy must never be queued.
    n = f"deleted-{run}.mkv"
    p = os.path.join(scratch_host, n)
    with open(p, "wb") as f:
        f.write(data[: len(data) // 2])
    time.sleep(2)
    os.remove(p)
    time.sleep(15)
    report("deleted mid-copy", "queued (BAD)" if n in added_names() else "not queued (ok)")

    # 5. A folder with .subgen_skip must never be queued.
    skip = os.path.join(scratch_host, "skipme")
    os.makedirs(skip)
    open(os.path.join(skip, ".subgen_skip"), "w").close()
    n = f"skipped-{run}.mkv"
    shutil.copy(src, os.path.join(skip, n))
    time.sleep(15)
    report(".subgen_skip folder", "queued (BAD)" if n in added_names() else "not queued (ok)")

    # 6. A media file dropped right after a subtitle file and a new folder.
    open(os.path.join(scratch_host, f"x-{run}.en.srt"), "w").write("1\n00:00:00,000 --> 00:00:01,000\nhi\n")
    os.makedirs(os.path.join(scratch_host, "Season 01"))
    n = f"after-{run}.mkv"
    start = time.time()
    shutil.copy(src, os.path.join(scratch_host, "Season 01", n))
    lag = wait_added(n, start)
    report("media after .srt + new folder", describe(n, lag, "copy started"))

    # 7a. Optional: one real-size file. The 15s window only protects against pauses shorter than it,
    #     so record the longest pause in size changes that the container saw during the copy.
    if args.big_gb > 0:
        n = f"big-{run}.mkv"
        frames = max(30, int(args.big_gb * 1e9 / (1920 * 1080 * 1.5)))
        sh("docker", "exec", args.container, "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
           f"testsrc=s=1920x1080:r=30:d={frames / 30:.2f}", "-f", "lavfi", "-i", f"sine=d={frames / 30:.2f}",
           "-c:v", "rawvideo", "-pix_fmt", "yuv420p", "-c:a", "aac", f"/tmp/dogfood-big-{run}.mkv")
        big_src = os.path.join(work, "big.mkv")
        sh("docker", "cp", f"{args.container}:/tmp/dogfood-big-{run}.mkv", big_src)
        sh("docker", "exec", args.container, "rm", "-f", f"/tmp/dogfood-big-{run}.mkv")
        final = os.path.getsize(big_src)
        sampler = sample_sizes(f"{scratch_ctr}/{n}", final, 3600)
        time.sleep(2)
        start = time.time()
        # The system's own copy, like Explorer or a download client would use: on Windows it may
        # set the full size before writing any data, which a Python write loop never does.
        dest = os.path.join(scratch_host, n)
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "copy", "/b", "/y", big_src, dest], check=True, capture_output=True)
        else:
            subprocess.run(["cp", big_src, dest], check=True)
        end = time.time()
        os.remove(big_src)
        lag = wait_added(n, end)
        report(f"big file ({final / 1e9:.1f} GB, copied in {end - start:.0f}s)", describe(n, lag, "copy ended"))
        try:
            out, _ = sampler.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            sampler.kill()
            out, _ = sampler.communicate()
        pause, changes = longest_pause(out.splitlines(), final)
        report("big file: longest time the container saw its size unchanged mid-copy",
               "unknown (sampler never saw the final size)" if pause is None
               else f"{pause:.1f}s over {changes} visible sizes")
        first_final = next((float(t) for t, size in (line.split() for line in out.splitlines() if line.strip())
                            if int(size) == final), None)
        if first_final is not None and first_final < end - 2:
            report("big file: full size visible before the copy ended",
                   f"yes, {end - first_final:.1f}s early (the copy set the size first; "
                   f"size checks cannot see it still being written)")

    # 7b. Optional: a season pack copied into a new folder, then (with --stage-dir) one renamed in.
    def copy_pack(dest_dir, tag):
        os.makedirs(dest_dir)
        ended = {}
        for i in range(1, args.pack + 1):
            name = f"pack{tag}-e{i:02d}-{run}.mkv"
            shutil.copyfile(src, os.path.join(dest_dir, name))
            ended[name] = time.time()
        return ended

    def report_pack(label, ends, what):
        lags = {name: wait_added(name, t) for name, t in ends.items()}
        missing = [name for name, lag in lags.items() if lag is None]
        early = [name for name, lag in lags.items() if lag is not None and lag < 0]
        twice = [name for name in ends if len(admissions().get(name, [])) > 1]
        found = [lag for lag in lags.values() if lag is not None]
        span = f"{min(found):.1f}–{max(found):.1f}s after {what}" if found else "none queued"
        report(label, f"{len(found)}/{len(ends)} queued, {span}; early: {len(early)}, twice: {len(twice)}, "
                      f"missing: {len(missing)}" + (" (BAD)" if missing or early or twice else ""))

    if args.pack > 0:
        ends = copy_pack(os.path.join(scratch_host, "Pack S01"), "c")
        report_pack(f"season pack, {args.pack} files copied into a new folder", ends, "each file's copy ended")
        if args.stage_dir:
            staged = os.path.join(args.stage_dir, f".subgen-dogfood-stage-{run}", "Pack S02")
            copy_pack(staged, "m")
            time.sleep(5)
            moved_at = time.time()
            os.rename(staged, os.path.join(scratch_host, "Pack S02"))
            shutil.rmtree(os.path.dirname(staged), ignore_errors=True)
            names = [f"packm-e{i:02d}-{run}.mkv" for i in range(1, args.pack + 1)]
            report_pack(f"season pack, {args.pack} files renamed in from an unwatched folder",
                        dict.fromkeys(names, moved_at), "the move")

    # 7. Repeated /batch calls must not add watcher threads.
    before = threads()
    for _ in range(5):
        req = urllib.request.Request(f"http://127.0.0.1:{args.port}/batch?directory={scratch_ctr}", method="POST")
        urllib.request.urlopen(req, timeout=300).read()
    time.sleep(3)
    report("threads before/after 5x /batch", f"{before} -> {threads()}")

    # 8. Optional: shutdown time.
    if args.stop_test:
        t0 = time.time()
        sh("docker", "stop", args.container)
        report("docker stop", f"{time.time() - t0:.1f}s")
        sh("docker", "start", args.container)
finally:
    shutil.rmtree(work, ignore_errors=True)
    if args.cleanup:
        shutil.rmtree(scratch_host, ignore_errors=True)

errors = [line for line in logs().splitlines() if "Traceback" in line or "Failed to process settled file" in line]
report("tracebacks / settle errors in logs", len(errors))
print("\nSUMMARY")
print(f"  run id: {run}  (log lines for this run contain '-{run}')")
for label, value in results:
    print(f"  {label}: {value}")
if not args.cleanup:
    print(f"\nThe test files were queued for transcription. Once subgen has finished them, delete the folder:\n"
          f"  rm -rf '{scratch_host}'")
sys.exit(0)
