"""Time N queue adds and count the queue file writes they cause.

Run from the repository root, on any branch, to compare before and after:

    python tests/manual/queue_write_bench.py            # 10,000 adds, stop after 30 s
    python tests/manual/queue_write_bench.py 2000 10    # 2,000 adds, stop after 10 s

It uses the real DeduplicatedQueue and a real queue file in a temp folder. The heavy
dependencies are stubbed the same way the test suite does it, so no model or GPU is needed.
Not collected by pytest.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "tests")]
os.environ["QUEUE_FILE"] = ""  # the module-level queue stays in memory; ours gets a temp file
import conftest  # noqa: E402,F401  stubs torch, ffmpeg and the rest, as the test suite does
import subgen  # noqa: E402

count = int(sys.argv[1]) if len(sys.argv) > 1 else 10_000
limit = float(sys.argv[2]) if len(sys.argv) > 2 else 30.0

with tempfile.TemporaryDirectory() as folder:
    q = subgen.DeduplicatedQueue(persist_path=str(Path(folder) / "queue.json"))
    real_replace, writes = os.replace, 0

    def counted_replace(src, dst):
        global writes
        writes += 1
        real_replace(src, dst)

    os.replace = counted_replace
    start = time.perf_counter()
    added = 0
    while added < count and time.perf_counter() - start < limit:
        q.put({"path": f"/media/{added}.mkv", "type": "transcribe"})
        added += 1
    elapsed = time.perf_counter() - start
    if hasattr(q, "save_soon"):  # coalesced writer: wait for the last write
        q.save_soon()
    print(f"{added} of {count} adds in {elapsed:.2f} s, {writes} queue file write(s)")
