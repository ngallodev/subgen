"""Live checks for the webhook, scan, queue file, probe cache and mount parser fixes.

Starts a real subgen (a local process, or a Docker container with the subgen.py under test
mounted over the image's copy), drives it over HTTP and the file system, and prints
PASS/FAIL/SKIP per check plus a summary to paste into an issue. Run it once with the
current code and once with the fixed code and compare. Not collected by pytest.
See tools/hardening-checks/README.md.

Only the Python standard library is needed on the host. Local mode also needs ffmpeg
and subgen's requirements; Docker mode makes its test media inside the container.
"""
import argparse
import http.client
import http.server
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
IS_WINDOWS = sys.platform == "win32"
CHECKS = ("no_user_agent", "silent_server", "jellyfin_bad_replies", "uppercase_subtitle",
          "queue_write_failure", "probe_cache_wal", "mount_carriage_return")
SILENT_WAIT = 45  # seconds a webhook may take against a server that never answers; the fix uses 30


# ------------------------------------------------------------------ fake Plex/Jellyfin

class FakeMediaServer:
    """Answers the Jellyfin and Plex requests subgen makes. mode picks the behavior:
    'ok', 'silent' (accept, never answer), 'users_500' (Jellyfin /Users fails)."""

    def __init__(self):
        self.mode = "ok"
        self.requests = []
        self._release = threading.Event()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _reply(self, code, body):
                data = json.dumps(body).encode() if not isinstance(body, bytes) else body
                self.send_response(code)
                self.send_header("Content-Type", "application/json" if not isinstance(body, bytes) else "text/xml")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self):
                path = urllib.parse.urlsplit(self.path).path
                owner.requests.append((owner.mode, self.command, path))
                if owner.mode == "silent":
                    owner._release.wait()  # hold the connection open without answering
                    self.close_connection = True
                    return
                if path == "/Users":
                    if owner.mode == "users_500":
                        self._reply(500, b"")
                    else:
                        self._reply(200, [{"Id": "admin", "Policy": {"IsAdministrator": True}}])
                elif "/Items/" in path:
                    item = path.rsplit("/", 1)[1]
                    # "nopath" is an item Jellyfin returns without a Path (a folder, a virtual item).
                    self._reply(200, {"Id": item, "Type": "Movie"} if item == "nopath" else
                                {"Id": item, "Type": "Movie", "Path": f"/nonexistent/{item}.mkv"})
                elif path.startswith("/library/metadata/"):
                    self._reply(200, b'<MediaContainer><Video><Media><Part file="/nonexistent/plex.mkv"/>'
                                     b'</Media></Video></MediaContainer>')
                else:
                    self._reply(404, {})

            do_GET = do_POST = do_PUT = _handle

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def release(self):
        """Answer nothing and close every connection held in silent mode."""
        self._release.set()
        self._release = threading.Event()

    def close(self):
        self._release.set()
        self.httpd.shutdown()


# ------------------------------------------------------------------ helpers

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_call(port, method, path, body=None, headers=None, timeout=30):
    """One request with http.client, which sends no User-Agent unless asked.
    Returns (status, text, seconds); status is None on timeout or connection error."""
    t0 = time.monotonic()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", "replace"), time.monotonic() - t0
    except (OSError, http.client.HTTPException) as e:
        return None, f"{type(e).__name__}: {e}", time.monotonic() - t0
    finally:
        conn.close()


def wait_for(predicate, timeout, interval=1.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


class Subgen:
    """subgen as a local process or a Docker container. Paths given to subgen go through
    self.inner(): the work folder is /work inside the container."""

    def __init__(self, args, work: Path, env: dict, wrap=None):
        self.args, self.work, self.wrap = args, work, wrap
        self.port = free_port()
        self.env = dict(env)
        self.name = f"subgen-hardening-{uuid.uuid4().hex[:6]}"
        self.log_path = work / "subgen.log"
        self.proc = None

    def inner(self, path: Path) -> str:
        if self.args.mode == "docker":
            return "/work/" + path.relative_to(self.work).as_posix()
        return str(path)

    def start(self):
        if self.args.mode == "docker":
            cmd = ["docker", "run", "-d", "--name", self.name, "-p", f"127.0.0.1:{self.port}:9000",
                   "--add-host", "host.docker.internal:host-gateway",
                   "-v", f"{self.args.code / 'subgen.py'}:/subgen/subgen.py:ro",
                   "-v", f"{self.args.code / 'language_code.py'}:/subgen/language_code.py:ro",
                   "-v", f"{self.work}:/work", "-e", "UPDATE=False", "-e", "WEBHOOK_PORT=9000"]
            if hasattr(os, "getuid"):  # Linux/macOS: run as the host user so subgen can write to the work folder
                cmd += ["-e", f"PUID={os.getuid()}", "-e", f"PGID={os.getgid()}"]
            for k, v in self.env.items():
                cmd += ["-e", f"{k}={v}"]
            subprocess.run(cmd + [self.args.image], check=True, stdout=subprocess.DEVNULL)
        else:
            env = {**os.environ, **self.env, "WEBHOOK_PORT": str(self.port)}
            argv = [sys.executable, "-u", str(self.args.code / "subgen.py")]
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0
            with open(self.log_path, "ab") as log:
                self.proc = subprocess.Popen(self.wrap(argv) if self.wrap else argv, env=env, cwd=str(self.work),
                                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                             creationflags=flags)
        if not wait_for(self._ready, self.args.timeout, 2):
            raise RuntimeError(f"subgen did not answer /status within {self.args.timeout}s; see {self.log_path}")

    def _ready(self):
        if self.proc is not None and self.proc.poll() is not None:
            raise RuntimeError(f"subgen exited with code {self.proc.returncode}; see {self.log_path}")
        return self.status() is not None

    def status(self):
        code, text, _ = http_call(self.port, "GET", "/status", timeout=5)
        try:
            return json.loads(text) if code == 200 else None
        except ValueError:
            return None

    def log_text(self):
        if self.args.mode == "docker":
            out = subprocess.run(["docker", "logs", self.name], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace")
            return out.stdout + out.stderr
        try:
            # newline="": keep a carriage return inside a logged path instead of reading it as a line end
            with open(self.log_path, encoding="utf-8", errors="replace", newline="") as f:
                return f.read()
        except OSError:
            return ""

    def ffmpeg(self, ff_args):
        base = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
        if self.args.mode == "docker":
            user = ["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
            subprocess.run(["docker", "exec"] + user + [self.name] + base + ff_args, check=True)
        else:
            subprocess.run(base + ff_args, check=True, stdin=subprocess.DEVNULL)

    def make_video(self, path: Path, lang="eng"):
        """3 s of black video with an English-tagged tone. The audio language sets the target subtitle."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=64x64:r=5:d=3",
                     "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                     "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                     "-metadata:s:a:0", f"language={lang}", self.inner(path)])

    def stop(self, grace=30):
        """Graceful stop, so shutdown code runs. Returns seconds taken."""
        t0 = time.monotonic()
        if self.args.mode == "docker":
            subprocess.run(["docker", "stop", "-t", str(grace), self.name], stdout=subprocess.DEVNULL)
            self.log_path.write_text(self.log_text(), encoding="utf-8")
            subprocess.run(["docker", "rm", "-f", self.name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return time.monotonic() - t0
        if self.proc is None or self.proc.poll() is not None:
            return 0.0
        self.proc.send_signal(signal.CTRL_BREAK_EVENT if IS_WINDOWS else signal.SIGTERM)
        try:
            self.proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        return time.monotonic() - t0


# ------------------------------------------------------------------ checks

def check_no_user_agent(sg, fake, results):
    jf = http_call(sg.port, "POST", "/jellyfin", json.dumps({"NotificationType": "PlaybackStart", "ItemId": "x"}),
                   {"Content-Type": "application/json"})
    px = http_call(sg.port, "POST", "/plex", urllib.parse.urlencode({"payload": json.dumps({"event": "media.play"})}),
                   {"Content-Type": "application/x-www-form-urlencoded"})
    ok = jf[0] == 200 and "properly configured" in jf[1] and px[0] == 200 and "properly configured" in px[1]
    results.append(("no_user_agent", ok, f"/jellyfin -> {jf[0]}, /plex -> {px[0]} "
                    f"({'both say not a configured webhook' if ok else 'expected 200 with the not-configured message'})"))


def _jellyfin_post(sg, item, timeout=30):
    return http_call(sg.port, "POST", "/jellyfin",
                     json.dumps({"NotificationType": "PlaybackStart", "ItemId": item}),
                     {"Content-Type": "application/json", "User-Agent": "Jellyfin-Server/10.10"}, timeout=timeout)


def _plex_post(sg, key, timeout=30):
    payload = json.dumps({"event": "media.play", "Metadata": {"ratingKey": key}})
    return http_call(sg.port, "POST", "/plex", urllib.parse.urlencode({"payload": payload}),
                     {"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "PlexMediaServer/1.41"},
                     timeout=timeout)


def check_silent_server(sg, fake, results):
    fake.mode = "silent"
    out = {}
    threads = [threading.Thread(target=lambda: out.__setitem__("jf", _jellyfin_post(sg, "silent", SILENT_WAIT))),
               threading.Thread(target=lambda: out.__setitem__("px", _plex_post(sg, "7", SILENT_WAIT)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    fake.mode = "ok"
    fake.release()  # let subgen's stuck requests finish, so they don't hold up its shutdown later
    seen = sorted({p for m, _, p in fake.requests if m == "silent"})

    def show(r):
        return f"answered {r[0]} after {r[2]:.1f}s" if r[0] else f"no answer after {r[2]:.0f}s"
    ok = out["jf"][0] is not None and out["px"][0] is not None
    results.append(("silent_server", ok, f"/jellyfin {show(out['jf'])}; /plex {show(out['px'])}; "
                    f"server saw {', '.join(seen) or 'no request'}"))


def check_jellyfin_bad_replies(sg, fake, results):
    fake.mode = "users_500"
    users = _jellyfin_post(sg, "anything")
    fake.mode = "ok"
    nopath = _jellyfin_post(sg, "nopath")
    ok = users[0] == 200 and nopath[0] == 200
    results.append(("jellyfin_bad_replies", ok,
                    f"/Users returns 500 -> webhook {users[0]}; item without Path -> webhook {nopath[0]} (expected 200 for both)"))


def check_uppercase_subtitle(sg, fake, results):
    folder = sg.work / "media" / "subs"
    for name, sub in (("upper", "upper.EN.SRT"), ("lower", "lower.en.srt")):
        sg.make_video(folder / f"{name}.mkv")
        (folder / sub).write_text("1\n00:00:00,000 --> 00:00:01,000\nhello\n", encoding="utf-8")
    code, text, _ = http_call(sg.port, "POST", "/batch?" + urllib.parse.urlencode({"directory": sg.inner(folder)}),
                              timeout=120)
    try:
        summary = json.loads(text)
    except ValueError:
        results.append(("uppercase_subtitle", False, f"/batch returned {code}: {text[:200]}"))
        return
    ok = summary.get("queued") == 0
    results.append(("uppercase_subtitle", ok,
                    f"2 videos, one with upper.EN.SRT and one with lower.en.srt: {summary.get('queued')} queued "
                    "(expected 0)"))


def check_queue_write_failure(sg, fake, results, queue_path: Path):
    """QUEUE_FILE points at a folder, so every save fails at the rename, even as root."""
    folder = sg.work / "media" / "plain"
    sg.make_video(folder / "needs-subtitle.mkv")
    http_call(sg.port, "POST", "/batch?" + urllib.parse.urlencode({"directory": sg.inner(folder)}), timeout=120)
    first = (sg.status() or {}).get("queue", {}).get("save_failures")
    time.sleep(30)
    last = (sg.status() or {}).get("queue", {}).get("save_failures")
    tmp = queue_path.with_name(queue_path.name + ".tmp")
    if first is None or last is None:
        results.append(("queue_write_failure", False, "/status has no save_failures counter"))
        return
    attempts = last - first
    ok = attempts <= 8 and not tmp.exists()
    results.append(("queue_write_failure", ok,
                    f"{attempts} failed saves in 30s (about 30 before the fix, at most 5 or 6 after); "
                    f"{tmp.name} {'left behind' if tmp.exists() else 'not left behind'}"))


def check_probe_cache_wal(sg, results, cache: Path, stop_seconds):
    if not cache.exists():
        results.append(("probe_cache_wal", None, f"{cache.name} was never created (SQLite may be disabled on this "
                                                 "mount; the log says why)"))
        return
    # After the stop, a removed container has no docker logs; read the log saved to the work folder.
    log = sg.log_path.read_text(encoding="utf-8", errors="replace") if sg.log_path.exists() else ""
    if "unavailable, continuing without persistence" in log:
        results.append(("probe_cache_wal", None, "SQLite could not use the probe cache file (common on network "
                                                 "shares); the log says why"))
        return
    wal = cache.with_name(cache.name + "-wal")
    ok = not wal.exists()
    results.append(("probe_cache_wal", ok, f"after a graceful stop ({stop_seconds:.1f}s): {wal.name} "
                    f"{'still there' if wal.exists() else 'removed'}"))


def check_mount_carriage_return(args, results):
    """Linux only, in a user namespace: a ramfs folder (polled) holding a tmpfs mount whose
    name has a carriage return (inotify). The watcher must pick events for the tmpfs root."""
    if args.mode != "local" or not sys.platform.startswith("linux") or not shutil.which("unshare"):
        results.append(("mount_carriage_return", None, "needs local mode on Linux with unshare"))
        return
    work = Path(tempfile.mkdtemp(prefix="subgen-mount-"))
    base = work / "mnt"
    base.mkdir()
    root = str(base / "tv\rshows")
    script = ('mount -t ramfs none "$BASE" && mkdir "$ROOT" && mount -t tmpfs none "$ROOT" && exec "$@"')

    def wrap(argv):
        return ["unshare", "-rm", "sh", "-c", script, "sh"] + argv
    env = {"BASE": str(base), "ROOT": root, "MONITOR": "True", "TRANSCRIBE_FOLDERS": root, "WATCH_MODE": "auto",
           "CONCURRENT_TRANSCRIPTIONS": "0", "SKIP_STARTUP_SCAN": "True", "DEBUG": "True",
           "MODEL_PATH": str(args.model_path or work / "models"), "PROBE_CACHE_PATH": "none"}
    sg = Subgen(args, work, env, wrap=wrap)
    try:
        sg.start()
        line = wait_for(lambda: next((ln for ln in sg.log_text().split("\n")
                                      if "Watching for new files in" in ln and "tv" in ln), None), 30)
    except RuntimeError as e:
        line = f"start failed: {e}"
    finally:
        sg.stop()
    log = sg.log_text()
    # A host that is out of inotify instances can't add the watch; trying is enough to show the choice.
    tried_events = f"Cannot watch {root} with filesystem events" in log
    ok = bool(line) and ("(events, tmpfs)" in line or tried_events)
    shown = line.split("Watching for new files in", 1)[-1].strip().replace("\r", "\\r") if line else "no watch line"
    results.append(("mount_carriage_return", ok, shown + " (expected events for the tmpfs root"
                    + ("; it tried events, but this host is out of inotify instances)" if tried_events else ")")))
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)


# ------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mode", choices=("local", "docker"), default="local")
    ap.add_argument("--code", type=Path, default=REPO,
                    help="folder holding the subgen.py and language_code.py to test (default: this checkout)")
    ap.add_argument("--image", default="mccloud/subgen:latest", help="Docker image for --mode docker")
    ap.add_argument("--label", default="", help="a name for this run in the summary, e.g. old or new")
    ap.add_argument("--workdir", type=Path, help="scratch folder (default: a new temp folder)")
    ap.add_argument("--model-path", type=Path, help="local mode: reuse a model folder")
    ap.add_argument("--timeout", type=int, default=900, help="seconds to wait for subgen to start")
    ap.add_argument("--only", help="comma-separated checks to run: " + ",".join(CHECKS))
    ap.add_argument("--keep", action="store_true", help="keep the scratch folder")
    args = ap.parse_args()
    args.code = args.code.resolve()
    wanted = set(args.only.split(",")) if args.only else set(CHECKS)

    work = (args.workdir or Path(tempfile.mkdtemp(prefix="subgen-hardening-"))).resolve()
    work.mkdir(parents=True, exist_ok=True)
    queue_path = work / "queue-is-a-folder"
    queue_path.mkdir(exist_ok=True)
    cache = work / "probe-cache.sqlite"
    fake = FakeMediaServer()
    host = "host.docker.internal" if args.mode == "docker" else "127.0.0.1"
    sg = Subgen(args, work, {})
    env = {"CONCURRENT_TRANSCRIPTIONS": "0", "MONITOR": "False", "TRANSCRIBE_FOLDERS": "", "DEBUG": "True",
           "WHISPER_MODEL": "tiny", "PROCESS_MEDIA_ON_PLAY": "True", "PROCESS_ADDED_MEDIA": "True",
           "JELLYFIN_SERVER": f"http://{host}:{fake.port}", "JELLYFIN_TOKEN": "test",
           "PLEX_SERVER": f"http://{host}:{fake.port}", "PLEX_TOKEN": "test",
           "QUEUE_FILE": sg.inner(queue_path), "PROBE_CACHE_PATH": sg.inner(cache)}
    if args.mode == "local":
        env["MODEL_PATH"] = str(args.model_path or work / "models")
    sg.env = env

    results = []
    stop_seconds = None
    main_checks = wanted - {"mount_carriage_return"}
    t0 = time.monotonic()
    if main_checks:
        try:
            sg.start()
            if "no_user_agent" in wanted:
                check_no_user_agent(sg, fake, results)
            if "jellyfin_bad_replies" in wanted:
                check_jellyfin_bad_replies(sg, fake, results)
            if "silent_server" in wanted:
                check_silent_server(sg, fake, results)
            if "uppercase_subtitle" in wanted:
                check_uppercase_subtitle(sg, fake, results)
            if "queue_write_failure" in wanted or "probe_cache_wal" in wanted:
                check_queue_write_failure(sg, fake, results, queue_path)
                if "queue_write_failure" not in wanted:
                    results.pop()
        except Exception as e:
            results.append(("setup", False, f"{type(e).__name__}: {e}"))
        finally:
            stop_seconds = sg.stop()
        if "probe_cache_wal" in wanted:
            check_probe_cache_wal(sg, results, cache, stop_seconds)
    fake.close()
    if "mount_carriage_return" in wanted:
        check_mount_carriage_return(args, results)

    log = sg.log_text() if args.mode == "local" else (sg.log_path.read_text(encoding="utf-8", errors="replace")
                                                      if sg.log_path.exists() else "")
    tracebacks = log.count("Traceback (most recent call last)")
    print()
    print("=" * 72)
    print(f"SUMMARY {args.label}".rstrip())
    print(f"code: {args.code}  mode: {args.mode}" + (f"  image: {args.image}" if args.mode == "docker" else ""))
    try:
        commit = subprocess.run(["git", "-C", str(args.code), "rev-parse", "--short", "HEAD"],
                                capture_output=True, text=True).stdout.strip()
    except OSError:
        commit = ""
    print(f"platform: {platform.platform()}  python: {platform.python_version()}" + (f"  git: {commit}" if commit else ""))
    for name, ok, detail in results:
        print(f"{'SKIP' if ok is None else 'PASS' if ok else 'FAIL':4}  {name:22} {detail}")
    print(f"tracebacks in subgen log: {tracebacks}")
    print(f"took {time.monotonic() - t0:.0f}s; subgen log: {sg.log_path}")
    print("=" * 72)
    failed = any(ok is False for _, ok, _ in results)
    if not args.keep and not args.workdir and not failed:
        shutil.rmtree(work, ignore_errors=True)
    elif failed:
        print(f"scratch folder kept for the failure: {work}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
