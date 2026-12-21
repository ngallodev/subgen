"""Manual dogfood run for the queue and folder-watcher changes.

Starts a real subgen on a scratch folder, drives it over HTTP and the filesystem,
and prints PASS/FAIL/SKIP per scenario plus a summary you can paste into an issue.
Not collected by pytest. See tests/manual/README.md.
"""
import argparse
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
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[2]
SCENARIOS = ("watcher", "restart", "upload", "status")
IS_WINDOWS = sys.platform == "win32"


# ---------------------------------------------------------------- helpers

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_ffmpeg(args: list) -> None:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"] + args
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)


def make_video(path: Path, seconds: int, freq: int = 440) -> None:
    """Small mkv with a black video track and a sine tone (tones give a 'no speech' outcome)."""
    run_ffmpeg(["-f", "lavfi", "-i", f"color=c=black:s=64x64:r=5:d={seconds}",
                "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(path)])


def make_wav(path: Path, seconds: int, freq: int = 440) -> None:
    run_ffmpeg(["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                "-ar", "16000", "-ac", "1", str(path)])


def wait_for(predicate, timeout: float, interval: float = 1.0):
    """Poll predicate() until it returns something truthy; return that value or None on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


class Subgen:
    """One subgen child process. start() and stop() can be called repeatedly."""

    def __init__(self, workdir: Path, env_extra: dict, timeout: float):
        self.workdir = workdir
        self.port = free_port()
        self.log_path = workdir / "subgen.log"
        self.timeout = timeout
        self.proc = None
        self.env = dict(os.environ)
        self.env.update(env_extra)
        self.env["WEBHOOKPORT"] = str(self.port)
        self.url = f"http://127.0.0.1:{self.port}"

    def start(self) -> bool:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0
        with open(self.log_path, "ab") as log:
            self.proc = subprocess.Popen(
                [sys.executable, "-u", str(REPO / "subgen.py")], env=self.env, cwd=str(self.workdir),
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
        return bool(wait_for(self._ready, self.timeout, 2.0))

    def _ready(self):
        if self.proc.poll() is not None:
            raise RuntimeError(f"subgen exited early with code {self.proc.returncode}; see {self.log_path}")
        return self.status() is not None

    def status(self):
        try:
            r = requests.get(f"{self.url}/status", timeout=5)
            return r.json() if r.status_code == 200 else None
        except (requests.RequestException, ValueError):
            return None

    def queue(self) -> dict:
        return (self.status() or {}).get("queue", {})

    def log_text(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def stop(self, grace: float = 30.0) -> float:
        """Stop gracefully, kill after grace seconds. Returns seconds taken."""
        if self.proc is None or self.proc.poll() is not None:
            return 0.0
        t0 = time.monotonic()
        try:
            if IS_WINDOWS:
                self.proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                self.proc.send_signal(signal.SIGTERM)
        except (OSError, ValueError):
            self.proc.terminate()
        try:
            self.proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            print(f"  subgen did not exit within {grace:.0f}s, killing it")
            self.proc.kill()
            self.proc.wait(timeout=10)
        return time.monotonic() - t0


# ---------------------------------------------------------------- scenarios
# Each returns (status, reason) where status is PASS, FAIL or SKIP.

def scenario_watcher(ctx):
    sg, media = ctx["sg"], ctx["media"]
    # Let the startup file (made before subgen started) finish, so it is not mistaken for the new one.
    def idle():
        q = sg.queue()
        return q.get("admitted", 0) >= 1 and q.get("completed", 0) >= q.get("admitted", 0)
    wait_for(idle, min(ctx["timeout"], 120), 1.0)
    before = sg.queue()
    make_video(media / "watcher_probe.mkv", 5, 330)
    ok = wait_for(lambda: sg.queue().get("admitted", 0) > before.get("admitted", 0)
                  and sg.queue().get("completed", 0) >= sg.queue().get("admitted", 0), ctx["timeout"], 2.0)
    q = sg.queue()
    if not ok:
        return "FAIL", f"no job completed within {ctx['timeout']}s (queue: {q})"
    if q.get("admitted", 0) <= before.get("admitted", 0):
        return "FAIL", f"completed rose but admitted did not (queue: {q})"
    return "PASS", f"watcher admitted and completed the new file (admitted={q.get('admitted')}, completed={q.get('completed')})"


def scenario_restart(ctx):
    sg, media, queue_json = ctx["sg"], ctx["media"], ctx["queue_json"]
    before = sg.queue()
    count = 6
    for i in range(count):
        make_video(media / f"restart_{i}.mkv", 120, 200 + 50 * i)
    # Wait until the watcher has admitted most files while some are still unfinished.
    def backlog():
        q = sg.queue()
        admitted = q.get("admitted", 0) - before.get("admitted", 0)
        pending = q.get("admitted", 0) - q.get("completed", 0)
        return admitted >= 3 and pending >= 2
    if not wait_for(backlog, min(ctx["timeout"], 120), 1.0):
        return "SKIP", f"no backlog formed (queue: {sg.queue()}); machine may be too fast for this check"
    shutdown = sg.stop()
    ctx["shutdown_seconds"] = round(shutdown, 2)
    try:
        saved = json.loads(queue_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return "FAIL", f"queue file unreadable after shutdown: {e}"
    paths = [r.get("path", "") for r in saved if isinstance(r, dict)]
    if not paths:
        return "FAIL", f"queue file is empty after shutdown in {shutdown:.1f}s"
    if any("token" in r for r in saved if isinstance(r, dict)):
        return "FAIL", "queue file contains token fields"
    print(f"  queue.json lists {len(paths)} unfinished job(s)")
    if not sg.start():
        return "FAIL", "subgen did not come back after restart"
    # Replayed jobs count as admitted again; wait for them to retire.
    def drained():
        q = sg.queue()
        return q.get("admitted", 0) >= len(paths) and q.get("completed", 0) >= q.get("admitted", 0)
    if not wait_for(drained, ctx["timeout"], 2.0):
        return "FAIL", f"restored jobs did not finish within {ctx['timeout']}s (queue: {sg.queue()})"
    return "PASS", f"{len(paths)} job(s) restored and finished; shutdown took {shutdown:.1f}s"


def scenario_upload(ctx):
    sg, workdir = ctx["sg"], ctx["workdir"]
    wav = workdir / "upload.wav"
    make_wav(wav, 6)
    data = wav.read_bytes()
    big = ctx["timeout"]
    r = requests.post(f"{sg.url}/asr", params={"output": "srt"}, files={"audio_file": ("a.wav", data)}, timeout=big)
    if r.status_code != 200:
        return "FAIL", f"/asr returned HTTP {r.status_code}: {r.text[:200]}"
    r = requests.post(f"{sg.url}/v1/audio/transcriptions", files={"file": ("a.wav", data)},
                      data={"response_format": "json"}, timeout=big)
    if r.status_code != 200:
        return "FAIL", f"/v1/audio/transcriptions returned HTTP {r.status_code}: {r.text[:200]}"
    # Same audio twice at once should join one job and both succeed.
    other = workdir / "upload2.wav"
    make_wav(other, 8, 523)
    data2 = other.read_bytes()
    results = []
    def post():
        try:
            results.append(requests.post(f"{sg.url}/asr", files={"audio_file": ("b.wav", data2)}, timeout=big).status_code)
        except requests.RequestException as e:
            results.append(str(e))
    threads = [threading.Thread(target=post) for _ in range(2)]
    joined_before = sg.queue().get("joined", 0)
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if results != [200, 200]:
        return "FAIL", f"concurrent identical uploads gave {results}"
    joined = sg.queue().get("joined", 0) - joined_before
    return "PASS", f"/asr, /v1/audio/transcriptions and 2 concurrent identical uploads all 200 (joined={joined})"


def scenario_status(ctx):
    st = ctx["sg"].status()
    if st is None:
        return "FAIL", "/status did not answer"
    q = st.get("queue", {})
    print("  /status: " + json.dumps(st))
    problems = []
    if q.get("persist_failures", 0) != 0:
        problems.append(f"persist_failures={q.get('persist_failures')}")
    if q.get("admitted", 0) < q.get("completed", 0):
        problems.append("admitted < completed")
    if "persist_writes" in q and q["persist_writes"] == 0:
        problems.append("persist_writes is 0")
    if problems:
        return "FAIL", "; ".join(problems)
    outcomes = {k: q[k] for k in ("written", "no_speech", "skipped", "failed") if k in q}
    return "PASS", f"counters consistent; outcomes={outcomes or 'not reported by this build'}"


RUNNERS = {"watcher": scenario_watcher, "restart": scenario_restart,
           "upload": scenario_upload, "status": scenario_status}


# ---------------------------------------------------------------- main

def tool_version(tool: str) -> str:
    try:
        out = subprocess.run([tool, "-version"], capture_output=True, text=True, timeout=10).stdout
        return out.splitlines()[0] if out else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "not found"


def git_commit() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO), capture_output=True,
                           text=True, timeout=10)
        return r.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def main() -> int:
    ap = argparse.ArgumentParser(description="Manual dogfood run against a real subgen")
    ap.add_argument("--workdir", help="scratch directory (default: a new temp dir)")
    ap.add_argument("--keep", action="store_true", help="keep the scratch directory afterwards")
    ap.add_argument("--model-path", help="existing model directory, so repeat runs do not download again")
    ap.add_argument("--sample", help="a real speech file to copy into the watched folder")
    ap.add_argument("--watch-mode", default="poll", help="WATCH_MODE for subgen (default: poll)")
    ap.add_argument("--timeout", type=float, default=600, help="seconds for startup and each wait (default 600)")
    ap.add_argument("--only", help="comma list of scenarios: " + ",".join(SCENARIOS))
    args = ap.parse_args()

    names = list(SCENARIOS)
    if args.only:
        names = [n.strip() for n in args.only.split(",") if n.strip()]
        unknown = [n for n in names if n not in RUNNERS]
        if unknown:
            ap.error(f"unknown scenario(s): {unknown}")

    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        print("ffmpeg and ffprobe must be on PATH")
        return 1

    # Only a temp dir this script created is ever deleted; a --workdir you pass is always kept.
    own_workdir = not args.workdir
    workdir = Path(args.workdir).resolve() if args.workdir else Path(tempfile.mkdtemp(prefix="subgen-dogfood-"))
    media = workdir / "media"
    models = Path(args.model_path).resolve() if args.model_path else workdir / "models"
    queue_json = workdir / "queue.json"
    for d in (media, models):
        d.mkdir(parents=True, exist_ok=True)
    print(f"workdir: {workdir}")

    if args.sample:
        shutil.copy(args.sample, media / Path(args.sample).name)

    env = {
        "MONITOR": "True", "TRANSCRIBE_FOLDERS": str(media), "WATCH_MODE": args.watch_mode,
        "WATCH_SETTLE_SECONDS": "3", "WHISPER_MODEL": "tiny", "TRANSCRIBE_DEVICE": "cpu",
        "MODEL_PATH": str(models), "QUEUE_FILE": str(queue_json), "CONCURRENT_TRANSCRIPTIONS": "1",
        "TRANSCRIBE_BACKEND": "faster-whisper", "PROBE_CACHE_PATH": "none",
        "PYTHONUNBUFFERED": "1",
    }
    # Make one starter file so the startup scan has something to look at.
    make_video(media / "startup.mkv", 4, 300)

    sg = Subgen(workdir, env, args.timeout)
    print(f"subgen log: {sg.log_path}")
    ctx = {"sg": sg, "media": media, "workdir": workdir, "queue_json": queue_json,
           "timeout": args.timeout, "shutdown_seconds": None}
    results = []
    final_status = None
    try:
        print(f"starting subgen on port {sg.port} (first run downloads the tiny model, ~75 MB)")
        t0 = time.monotonic()
        if not sg.start():
            print(f"subgen did not answer /status within {args.timeout}s; see {sg.log_path}")
            results.append(("startup", "FAIL", "subgen did not start", time.monotonic() - t0))
        else:
            print(f"subgen up after {time.monotonic() - t0:.1f}s")
            for name in names:
                t0 = time.monotonic()
                try:
                    status, reason = RUNNERS[name](ctx)
                except Exception as e:  # a crashing scenario is a FAIL, not a crash of the script
                    status, reason = "FAIL", f"{type(e).__name__}: {e}"
                elapsed = time.monotonic() - t0
                results.append((name, status, reason, elapsed))
                print(f"[{status}] {name} ({elapsed:.1f}s): {reason}")
            final_status = sg.status()
    finally:
        sg.stop()
        if own_workdir and not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)

    print("\n===== dogfood summary =====")
    print(f"platform: {platform.platform()}")
    print(f"python:   {sys.version.split()[0]}")
    print(f"ffmpeg:   {tool_version('ffmpeg')}")
    print(f"commit:   {git_commit()}")
    for name, status, reason, elapsed in results:
        print(f"{status:4} {name:8} {elapsed:6.1f}s  {reason}")
    print(f"shutdown seconds: {ctx['shutdown_seconds']}")
    print("/status: " + json.dumps(final_status))
    if args.keep or not own_workdir:
        print(f"kept: {workdir}")
    return 1 if any(r[1] == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
