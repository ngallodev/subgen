#!/usr/bin/env python3
"""Show how a slow host-side copy looks from inside the subgen container.

Run on the Docker host, with the same arguments as dogfood_container.py:

  python3 share_visibility_probe.py --container subgen-local \
      --host-dir <watched folder on the host> --container-dir <same folder in the container>

It answers two questions that decide how long the watcher must wait before a file counts as
finished copying:
  1. How long does one watchdog scan of the watched folder take inside the container?
     (If a scan takes longer than the settle window, "no event for N seconds" doesn't mean
     "file unchanged for N seconds".)
  2. While the host writes a file slowly, how often does its size change as the container
     sees it? (Long gaps with no visible change mean the share delivers writes in bursts.)

It writes one test file in <host-dir>/.subgen-probe-<id>/ and deletes the folder at the end.
The file is named .bin and has no audio, so subgen never queues it.
"""
import argparse
import os
import shutil
import subprocess
import time
import uuid

ap = argparse.ArgumentParser()
ap.add_argument("--container", required=True)
ap.add_argument("--host-dir", required=True)
ap.add_argument("--container-dir", required=True)
ap.add_argument("--size-mb", type=int, default=3)
ap.add_argument("--scan-roots", help="'|'-separated container folders to time a scan of "
                "(default: --container-dir); pass the real TRANSCRIBE_FOLDERS value too")
args = ap.parse_args()

run = uuid.uuid4().hex[:6]
host_dir = os.path.join(args.host_dir, f".subgen-probe-{run}")
ctr_dir = f"{args.container_dir.rstrip('/')}/.subgen-probe-{run}"
host_file = os.path.join(host_dir, "probe.bin")
ctr_file = f"{ctr_dir}/probe.bin"

SCAN = f"""
import time
from watchdog.utils.dirsnapshot import DirectorySnapshot
for root in {(args.scan_roots or args.container_dir)!r}.split("|"):
    for i in range(3):
        t = time.time(); s = DirectorySnapshot(root, recursive=True)
        print(f"scan {{root}}: {{time.time() - t:.2f}}s, {{len(s.paths)}} paths", flush=True)
"""

SAMPLE = f"""
import os, time
end = time.time() + 60
last = None
while time.time() < end:
    try:
        st = os.stat({ctr_file!r}); cur = (st.st_size, st.st_mtime)
    except FileNotFoundError:
        cur = None
    if cur != last:
        print(f"{{time.time():.2f}} {{cur}}", flush=True)
        last = cur
    time.sleep(0.1)
"""

print("== watchdog scan time inside the container")
print(subprocess.run(["docker", "exec", args.container, "python3", "-c", SCAN],
                     capture_output=True, text=True).stdout.strip())

os.makedirs(host_dir)
time.sleep(2)
sampler = subprocess.Popen(["docker", "exec", args.container, "python3", "-c", SAMPLE],
                           stdout=subprocess.PIPE, text=True)
time.sleep(1)

data = os.urandom(args.size_mb * 1024 * 1024)
step = len(data) // 60 + 1
t_start = time.time()
with open(host_file, "wb") as f:  # same pattern as the dogfood slow copy
    for i in range(0, len(data), step):
        f.write(data[i:i + step])
        f.flush()
        time.sleep(0.25)
t_end = time.time()
out, _ = sampler.communicate()
shutil.rmtree(host_dir, ignore_errors=True)

print(f"\n== host wrote {len(data)} bytes from {t_start:.2f} to {t_end:.2f} ({t_end - t_start:.1f}s)")
print("== size/mtime changes seen inside the container (time, (size, mtime)):")
print(out.strip())

changes = []
for line in out.strip().splitlines():
    ts, _, rest = line.partition(" ")
    if rest != "None":
        changes.append(float(ts))
if changes:
    gaps = [b - a for a, b in zip([t_start] + changes, changes)]
    print(f"\n== {len(changes)} visible changes; longest gap with no visible change during the copy: "
          f"{max(gaps):.1f}s; final size visible {changes[-1] - t_end:+.1f}s relative to copy end")
