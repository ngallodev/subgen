#!/usr/bin/env python3
"""Test SMB change notifications (the cifs NOTIFY_INFO ioctl) from inside the subgen container.

Run on the Docker host:

  python3 notify_probe.py --container subgen-local \
      --host-dir <test folder on the host> --container-dir <same folder in the container>

For each trial, the container opens the test folder and asks the server to report any change
anywhere under it. The host then makes one change in a nested folder, and both sides print the
time. Each trial is its own process with a hard time limit (the kernel call can't be interrupted
by a normal signal), so a trial that gets no notification is reported and the next one still runs.
The last trial makes two changes while the container is slow to ask again on the same open
folder, to see whether the server keeps changes that happen between two requests.

Writes only .bin files under <host-dir>/.subgen-notify-<id> and deletes that folder at the end.
Host and container clocks can differ slightly, so treat sub-second latencies as approximate.
"""
import argparse
import os
import queue
import shutil
import subprocess
import threading
import time
import uuid

ap = argparse.ArgumentParser()
ap.add_argument("--container", required=True)
ap.add_argument("--host-dir", required=True)
ap.add_argument("--container-dir", required=True)
ap.add_argument("--trial-timeout", type=int, default=30, help="seconds to wait for each notification")
args = ap.parse_args()

run = uuid.uuid4().hex[:6]
host_dir = os.path.join(args.host_dir, f".subgen-notify-{run}")
ctr_dir = f"{args.container_dir.rstrip('/')}/.subgen-notify-{run}"

CONTAINER = """
import fcntl, os, struct, sys, time, errno
d, waits = sys.argv[1], int(sys.argv[2])
FILTER = 0x1 | 0x2 | 0x8 | 0x10                     # file name, dir name, size, last write
REQ = (3 << 30) | (9 << 16) | (0xCF << 8) | 11      # CIFS_IOC_NOTIFY_INFO (packed 9-byte header)
ACTIONS = {1: "added", 2: "removed", 3: "modified", 4: "renamed-from", 5: "renamed-to"}
fd = os.open(d, os.O_RDONLY)
for n in range(waits):
    if n:
        time.sleep(3)                                # the second change happens while nobody asks
        print(f"re-arm {time.time():.2f}", flush=True)
    else:
        print(f"READY {time.time():.2f}", flush=True)
    buf = bytearray(struct.pack("<I?I", FILTER, True, 8192) + bytes(8192))
    try:
        fcntl.ioctl(fd, REQ, buf, True)
    except OSError as e:
        print(f"ioctl error: {errno.errorcode.get(e.errno, e.errno)}", flush=True); sys.exit(1)
    size = struct.unpack_from("<I", buf, 5)[0]
    data = bytes(buf[9:9 + size]); off = 0; recs = []
    while data and off < len(data):
        nxt, action, ln = struct.unpack_from("<III", data, off)
        recs.append(f"{ACTIONS.get(action, action)} {data[off + 12: off + 12 + ln].decode('utf-16-le')}")
        if not nxt:
            break
        off += nxt
    print(f"notified {time.time():.2f}: {'; '.join(recs) or 'no details'}", flush=True)
"""

nested = os.path.join(host_dir, "a", "b")
one = os.path.join(nested, "one.bin")


def two_changes():
    open(os.path.join(nested, "four.bin"), "wb").write(b"q")
    time.sleep(1)
    open(os.path.join(nested, "five.bin"), "wb").write(b"r")


TRIALS = [  # (name, number of waits on the same open folder, host action)
    ("create a/b/one.bin", 1, lambda: open(one, "wb").write(b"x" * 1000)),
    ("append to a/b/one.bin (size change)", 1, lambda: open(one, "ab").write(os.urandom(200000))),
    ("rename a/b/one.bin -> two.bin", 1, lambda: os.rename(one, os.path.join(nested, "two.bin"))),
    ("new folder a/b/c with a file", 1,
     lambda: (os.makedirs(os.path.join(nested, "c")), open(os.path.join(nested, "c", "three.bin"), "wb").write(b"z"))),
    ("delete a/b/two.bin", 1, lambda: os.remove(os.path.join(nested, "two.bin"))),
    ("two creates 1s apart, re-ask 3s after the first notification", 2, two_changes),
]


def run_trial(name, waits, action):
    limit = args.trial_timeout * waits + 10
    # `timeout -s KILL` inside the container: SIGKILL is the one signal that ends a process stuck in
    # the cifs notify call, and killing `docker exec` on the host would leave that process running.
    p = subprocess.Popen(["docker", "exec", args.container, "timeout", "-s", "KILL", str(limit),
                          "python3", "-c", CONTAINER, ctr_dir, str(waits)],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line.rstrip()) for line in (p.stdout or [])], daemon=True).start()
    print(f"\n== {name}", flush=True)
    acted = False
    deadline = time.time() + limit + 5
    while time.time() < deadline:
        try:
            line = lines.get(timeout=0.5)
        except queue.Empty:
            if p.poll() is not None and lines.empty():
                break
            continue
        print("  container:", line, flush=True)
        if line.startswith("READY") and not acted:
            time.sleep(2)
            print(f"  host: change at {time.time():.2f}", flush=True)
            action()
            acted = True
        if line.startswith("ioctl error"):
            break
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()
    if p.returncode in (137, -9, 124):
        print(f"  no notification within {args.trial_timeout}s (container call killed)", flush=True)
    return acted


os.makedirs(nested)
time.sleep(3)
try:
    for name, waits, action in TRIALS:
        run_trial(name, waits, action)
finally:
    shutil.rmtree(host_dir, ignore_errors=True)
