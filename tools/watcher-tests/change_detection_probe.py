#!/usr/bin/env python3
"""Check which change signals a watcher could use, from inside the subgen container.

Run on the Docker host:

  python3 change_detection_probe.py --container subgen-local \
      --host-dir <test folder on the host> --container-dir <same folder in the container> \
      --scan-root <a large watched folder, as seen in the container>

Three experiments, all read-only for subgen (it writes only inside <host-dir>/.subgen-cdp-<id>,
using .bin files subgen ignores, and deletes that folder at the end):

  E1  Folder timestamps over the share: when the host creates, renames, replaces or deletes a
      file, does the folder's modification time change as the container sees it, and how soon?
      Growth of an existing file is expected NOT to change it.
  E2  Cost: how long a pass that only looks at folders takes over --scan-root, compared with
      the per-file scan the watcher does today (watchdog DirectorySnapshot, timed once).
  E3  Change notifications from the server: does the kernel's SMB client let the container
      ask Samba to report changes under a folder tree (the cifs NOTIFY ioctls)? If so, how fast
      does a host-side change in a nested folder arrive?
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
ap.add_argument("--scan-root", required=True, help="a large watched folder, as seen in the container")
ap.add_argument("--skip-full-scan", action="store_true", help="skip the (slow) DirectorySnapshot timing in E2")
args = ap.parse_args()

run = uuid.uuid4().hex[:6]
host_dir = os.path.join(args.host_dir, f".subgen-cdp-{run}")
ctr_dir = f"{args.container_dir.rstrip('/')}/.subgen-cdp-{run}"


def in_ctr(code, timeout=None):
    r = subprocess.run(["docker", "exec", args.container, "python3", "-c", code],
                       capture_output=True, text=True, timeout=timeout)
    return (r.stdout + r.stderr).strip()


def ctr_bg(code):
    return subprocess.Popen(["docker", "exec", args.container, "python3", "-c", code],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


os.makedirs(os.path.join(host_dir, "a", "b"))
time.sleep(3)

try:
    # ---------------------------------------------------------------- E1
    print("== E1: folder modification time, as the container sees it")
    WATCH = f"""
import os, time
d = {ctr_dir + '/a'!r}
end = time.time() + 45
last = None
while time.time() < end:
    try:
        st = os.stat(d); cur = st.st_mtime
    except OSError as e:
        cur = repr(e)
    if cur != last:
        print(f"{{time.time():.2f}} {{cur}}", flush=True); last = cur
    time.sleep(0.1)
"""
    watcher = ctr_bg(WATCH)
    time.sleep(2)
    a = os.path.join(host_dir, "a")
    steps = []

    def step(label, fn):
        time.sleep(4)
        steps.append((time.time(), label))
        fn()

    step("create a/new.bin", lambda: open(os.path.join(a, "new.bin"), "wb").write(b"x" * 1000))
    step("grow a/new.bin (expect no change)",
         lambda: open(os.path.join(a, "new.bin"), "ab").write(os.urandom(500000)))
    step("rename a/new.bin -> a/renamed.bin", lambda: os.rename(os.path.join(a, "new.bin"), os.path.join(a, "renamed.bin")))
    step("create a/b/nested.bin (expect no change to a/)",
         lambda: open(os.path.join(a, "b", "nested.bin"), "wb").write(b"y"))

    def replace():
        open(os.path.join(a, "tmp.bin"), "wb").write(b"z")
        os.replace(os.path.join(a, "tmp.bin"), os.path.join(a, "renamed.bin"))
    step("replace a/renamed.bin via rename-over", replace)
    step("delete a/renamed.bin", lambda: os.remove(os.path.join(a, "renamed.bin")))
    out, _ = watcher.communicate()
    seen = [(float(t), rest) for t, _, rest in (l.partition(" ") for l in out.splitlines()) if t[:1].isdigit()]
    for t, label in steps:
        after = [s for s in seen if s[0] >= t and s[0] < t + 4]
        print(f"  {label}: " + (f"folder time changed, seen {after[0][0] - t:.1f}s later" if after else "no change seen within 4s"))
    print("  raw:", out.replace("\n", " | ")[:1500])

    # ---------------------------------------------------------------- E2
    print("\n== E2: cost of a folder-only pass vs a full per-file scan of", args.scan_root)
    DIRPASS = f"""
import os, time
def walk(root):
    dirs = 0; entries = 0; stack = [root]; mt = {{}}
    while stack:
        d = stack.pop()
        try:
            mt[d] = os.stat(d).st_mtime
            with os.scandir(d) as it:
                for e in it:
                    entries += 1
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
        except OSError:
            pass
        dirs += 1
    return dirs, entries, mt
t = time.time(); dirs, entries, mt = walk({args.scan_root!r})
print(f"first pass (stat + list every folder): {{time.time() - t:.2f}}s, {{dirs}} folders, {{entries}} entries", flush=True)
for i in range(2):
    t = time.time(); n = 0
    for d in mt:
        try:
            os.stat(d); n += 1
        except OSError:
            pass
    print(f"steady-state pass (stat folders only): {{time.time() - t:.2f}}s, {{n}} folders", flush=True)
sizes = []
for d in mt:
    try:
        sizes.append((len(os.listdir(d)), d))
    except OSError:
        pass
sizes.sort(reverse=True)
for n, d in sizes[:2]:
    t = time.time(); os.listdir(d)
    print(f"list one folder with {{n}} entries: {{time.time() - t:.2f}}s", flush=True)
"""
    print(in_ctr(DIRPASS))
    if not args.skip_full_scan:
        print(in_ctr(f"""
import time
from watchdog.utils.dirsnapshot import DirectorySnapshot
t = time.time(); s = DirectorySnapshot({args.scan_root!r}, recursive=True)
print(f"watchdog per-file scan: {{time.time() - t:.2f}}s, {{len(s.paths)}} paths")
"""))

    # ---------------------------------------------------------------- E3
    print("\n== E3: SMB change notifications through the cifs ioctls")
    NOTIFY = f"""
import fcntl, os, struct, threading, time, errno
d = {ctr_dir!r}
FILTER = 0x1 | 0x2 | 0x8 | 0x10   # file name, dir name, size, last write
def iow(nr, size, rw=1):
    return (rw << 30) | (size << 16) | (0xCF << 8) | nr
tried = []
def attempt(name, req, buf):
    fd = os.open(d, os.O_RDONLY)
    res = {{}}
    def run():
        try:
            fcntl.ioctl(fd, req, buf, True)  # fills buf in place; a mutable buffer has no 1024-byte limit
            out = bytes(buf)
            res["ok"] = (time.time(), out)
        except OSError as e:
            res["err"] = (time.time(), errno.errorcode.get(e.errno, e.errno))
    th = threading.Thread(target=run, daemon=True); th.start()
    th.join(2)
    if not th.is_alive():
        print(f"{{name}}: returned at once: {{res}}", flush=True)
        os.close(fd); return False
    print(f"{{name}}: waiting (ioctl accepted)", flush=True)
    print("READY", flush=True)
    th.join(30)
    if "ok" in res:
        t, out = res["ok"]
        print(f"{{name}}: notified at {{t:.2f}}", flush=True)
        if len(out) > 9:
            n = struct.unpack_from("<I", out, 5)[0]
            data = out[9:9 + n]
            off = 0
            while data and off < len(data):
                nxt, action, ln = struct.unpack_from("<III", data, off)
                print(f"  change: action={{action}} name={{data[off + 12: off + 12 + ln].decode('utf-16-le')}}", flush=True)
                if not nxt:
                    break
                off += nxt
    else:
        print(f"{{name}}: no notification within 30s ({{res}})", flush=True)
    return True
info = bytearray(struct.pack("<I?I", FILTER, True, 4096) + bytes(4096))
for name, req, buf in [
    ("NOTIFY_INFO packed", iow(11, 9, 3), info),
    ("NOTIFY packed", iow(9, 5), bytearray(struct.pack("<I?", FILTER, True))),
    ("NOTIFY padded", iow(9, 8), bytearray(struct.pack("<I?3x", FILTER, True))),
]:
    if attempt(name, req, buf):
        break
"""
    p = ctr_bg(NOTIFY)
    lines = []
    deadline = time.time() + 15
    while time.time() < deadline:
        line = p.stdout.readline() if p.stdout else ""
        if not line:
            break
        lines.append(line.rstrip())
        if line.startswith("READY"):
            time.sleep(1)
            t_write = time.time()
            open(os.path.join(host_dir, "a", "b", "notify.bin"), "wb").write(b"n")
            lines.append(f"host wrote a/b/notify.bin at {t_write:.2f}")
            break
    rest, _ = p.communicate(timeout=60)
    lines += rest.splitlines()
    print("\n".join("  " + l for l in lines if l != "READY"))
finally:
    shutil.rmtree(host_dir, ignore_errors=True)
