"""Launch a real subgen.py with MONITOR=True and exercise the folder watcher.

Usage: python3 live_server_check.py <git-rev> <port>
Runs subgen at <git-rev> from the checkout in $SUBGEN_REPO (default: .) in a temp dir with
CONCURRENT_TRANSCRIPTIONS=0, so admitted jobs stay in the persisted queue file
where the script can see when they arrive. Prints per-scenario timings and counts.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

tempfile.tempdir = os.environ.get("LIVE_TMP") or None

REPO = os.environ.get("SUBGEN_REPO", ".")  # a subgen git checkout
rev, port = sys.argv[1], int(sys.argv[2])
work = tempfile.mkdtemp(prefix=f"subgen-live-{rev[:7]}-")
media_dir = os.path.join(work, "media")
os.makedirs(media_dir)
for name in ("subgen.py", "language_code.py"):
    with open(os.path.join(work, name), "w") as f:
        f.write(subprocess.check_output(["git", "-C", REPO, "show", f"{rev}:{name}"], text=True))

src = os.path.join(work, "source.mkv")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=320x240:d=60",
                "-f", "lavfi", "-i", "sine=d=60", "-c:v", "mpeg4", "-b:v", "1M", "-c:a", "aac", src], check=True)
data = open(src, "rb").read()
qfile = os.path.join(work, "queue.json")
env = dict(os.environ, MONITOR="True", TRANSCRIBE_FOLDERS=media_dir, CONCURRENT_TRANSCRIPTIONS="0",
           WEBHOOK_PORT=str(port), MODEL_PATH=os.path.join(work, "models"), QUEUE_FILE=qfile,
           PROBE_CACHE_PATH="none", TRANSCRIBE_BACKEND="faster-whisper", DEBUG="True")
log = open(os.path.join(work, "server.log"), "w")
proc = subprocess.Popen([sys.executable, "subgen.py"], cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT)


def log_text():
    return open(os.path.join(work, "server.log"), errors="replace").read()


def wait_for(pred, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.2)
    return False


def threads():
    return len(os.listdir(f"/proc/{proc.pid}/task"))


def queued():
    try:
        return {os.path.basename(r["path"]) for r in json.load(open(qfile))}
    except (OSError, ValueError, KeyError, TypeError):
        return set()


assert wait_for(lambda: "Now watching" in log_text(), 120), "server never started watching"
first_seen = {}


def watch_queue():
    while proc.poll() is None:
        for name in queued():
            first_seen.setdefault(name, time.time())
        time.sleep(0.1)


threading.Thread(target=watch_queue, daemon=True).start()
print(f"rev {rev}: threads after start {threads()}")

# 1. Three concurrent slow copies (15s each).
def slow_copy(name):
    with open(os.path.join(media_dir, name), "wb") as f:
        chunk = len(data) // 60 + 1
        for i in range(0, len(data), chunk):
            f.write(data[i:i + chunk])
            f.flush()
            time.sleep(0.25)


copies = [threading.Thread(target=slow_copy, args=(f"copy{i}.mkv",)) for i in range(3)]
for t in copies:
    t.start()
for t in copies:
    t.join()
copy_done = time.time()
wait_for(lambda: all(f"copy{i}.mkv" in first_seen for i in range(3)), 240)
for i in range(3):
    n = f"copy{i}.mkv"
    lag = first_seen[n] - copy_done if n in first_seen else None
    print(f"  {n}: queued {'%.1fs after copy ended' % lag if lag is not None else 'NEVER'}")

# 2. rsync-style temp file + rename, slowed down so the temp file spans several polls
#    (a copy that finishes inside one poll interval looks like a plain create).
rs_start = time.time()
subprocess.run(["rsync", "--bwlimit=500", src, os.path.join(media_dir, "rsynced.mkv")], check=True)
ok = wait_for(lambda: "rsynced.mkv" in first_seen, 240)
print(f"  rsynced.mkv: {'queued %.1fs after rsync' % (first_seen['rsynced.mkv'] - rs_start) if ok else 'NEVER queued within 240s'}")

# 3. A subtitle file and a directory: measure how long the dispatcher is busy with them,
#    using a media file dropped right after as the probe.
open(os.path.join(media_dir, "copy0.en.srt"), "w").write("1\n00:00:00,000 --> 00:00:01,000\nhi\n")
os.makedirs(os.path.join(media_dir, "Season 01"))
drop = time.time()
shutil.copy(src, os.path.join(media_dir, "Season 01", "after.mkv"))
ok = wait_for(lambda: "after.mkv" in first_seen, 240)
print(f"  after.mkv (behind .srt + new dir): {'queued %.1fs after drop' % (first_seen['after.mkv'] - drop) if ok else 'NEVER'}")

# 4. Repeated /batch calls.
before = threads()
for _ in range(5):
    urllib.request.urlopen(f"http://127.0.0.1:{port}/batch?directory={media_dir}", data=b"", timeout=120).read()
time.sleep(2)
print(f"  threads before 5x /batch: {before}, after: {threads()}")
print(f"  'already queued' redundant admissions logged: {log_text().count('already queued or processing')}")

# 5. Shutdown.
proc.send_signal(signal.SIGINT)
t0 = time.time()
try:
    proc.wait(timeout=30)
    print(f"  SIGINT -> exit in {time.time() - t0:.1f}s, code {proc.returncode}")
except subprocess.TimeoutExpired:
    print("  SIGINT -> still running after 30s; killing")
    proc.kill()
errors = [line for line in log_text().splitlines() if "Traceback" in line or " ERROR" in line]
print(f"  tracebacks/errors in log: {len(errors)}  (log: {work}/server.log)")
