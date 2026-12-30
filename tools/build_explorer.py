#!/usr/bin/env python3
"""Build the subgen logic explorer: one self-contained HTML page, explorer.html in the repo root by default.

Maintainer flow, in order:
  1. python tools/build_explorer.py            build the page and check it against the code and the README
  2. If it reports findings, it writes explorer-fix-prompt.md. Give that file to an LLM (or fix by hand).
  3. Run the command again until it is clean. `--test` also runs ruff and the explorer tests; `--serve` previews the page.
  4. Push, then run "Explorer page" from the Actions tab (workflow_dispatch). It checks again and publishes to GitHub Pages.
Nothing here runs automatically and contributors never have to run it.

Reads subgen.py, launcher.py, entrypoint.sh and README.md, checks them against docs/explorer/spec.toml and prints
findings grouped by severity. The page is not committed. `--out PATH` writes it elsewhere; `--serve` shares it from
a temporary folder (127.0.0.1 only unless you pass --host 0.0.0.0).

Exit codes: 0 clean, 1 findings that fail the build, 2 internal failure.
"""

import argparse
import functools
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from explorer import extract, render, report, validate  # noqa: E402

PROMPT_FILE = "explorer-fix-prompt.md"
TEST_FILES = ["tests/test_explorer_build.py", "tests/test_explorer_parity.py"]


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", metavar="PATH", help="write the page here instead of " + render.PAGE_PATH)
    p.add_argument("--ref", metavar="REF", help="source branch or tag for links and the end user version note")
    p.add_argument("--serve", action="store_true", help="after a clean build, serve the page with http.server until Ctrl+C")
    p.add_argument("--host", default="127.0.0.1", help="address for --serve (default 127.0.0.1; 0.0.0.0 shares it with your network)")
    p.add_argument("--port", type=int, default=8000, help="port for --serve (default 8000)")
    p.add_argument("--test", action="store_true",
                   help="first run ruff (if installed) over tools/ and the explorer tests, and the explorer tests with "
                        "SUBGEN_EXPLORER_TESTS=1; then build. One command for the full local check")
    p.add_argument("--prompt-out", metavar="PATH", default=PROMPT_FILE,
                   help="where the fix prompt for an LLM is written when the build fails (default " + PROMPT_FILE + ")")
    p.add_argument("--ci", action="store_true",
                   help="degrade mode for automation that must not fail (the copy built into a Docker image): findings that only need a human "
                        "(changed explanations, README rows) are reported but do not fail; only hard errors (code that cannot be read) do")
    p.add_argument("--strict", action="store_true", help="treat warnings as errors")
    p.add_argument("--check", action="store_true", help="verify only: write no page (findings are still reported)")
    p.add_argument("--json", metavar="PATH", help="write the extracted data as JSON (sorted keys, indent 2)")
    p.add_argument("--readme", metavar="PATH", help="compare against this README instead of README.md (to verify a README fix before it merges)")
    return p.parse_args(argv)


def code_link_finding(err):
    near = f" Close matches: {', '.join(err.near)}." if err.near else ""
    return validate.Finding(
        category="code-link", name="symbol-missing", severity="error",
        title=f"{err.symbol} is not defined in {extract.SUBGEN}",
        where=[f"{extract.SUBGEN} (no `def {err.symbol}`)"],
        expected=f"A module-level function {err.symbol}, which the explorer reads for the {err.role}.",
        found="not found." + near,
        why=f"The {err.role} cannot be extracted, so nothing can be said about it.",
        fix=[f"If {err.symbol} was renamed or moved, update the name in tools/explorer/extract.py.",
             "Do not change subgen.py to make the explorer pass."],
        edit=["tools/explorer/extract.py", extract.SPEC], sort_key=("code-link", err.symbol, 0))


def run_tests():
    """ruff over tools/ and the explorer tests, then the explorer tests. Returns a process exit code."""
    tests = [f for f in TEST_FILES if (ROOT / f).exists()]
    ruff = shutil.which("ruff")
    if ruff:
        sys.stderr.write("== ruff ==\n")
        rc = subprocess.run([ruff, "check", "--ignore", "E402,PLW1508", "tools/"] + tests, cwd=ROOT).returncode
        if rc:
            return rc
    else:
        sys.stderr.write("== ruff is not installed: skipped (pip install ruff) ==\n")
    sys.stderr.write("== explorer tests ==\n")
    env = dict(os.environ, SUBGEN_EXPLORER_TESTS="1")
    return subprocess.run([sys.executable, "-m", "pytest", "-q"] + tests, cwd=ROOT, env=env).returncode


def serve(page, host, port):
    """Serve only the page, from a temporary folder, until Ctrl+C."""
    with tempfile.TemporaryDirectory(prefix="subgen-explorer-") as tmp:
        shutil.copyfile(page, Path(tmp) / "index.html")
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=tmp)
        handler.log_message = lambda *a, **k: None
        with http.server.ThreadingHTTPServer((host, port), handler) as httpd:
            shown = "localhost" if host in ("127.0.0.1", "::1") else host
            if host not in ("127.0.0.1", "::1", "localhost"):
                sys.stderr.write(f"WARNING: {host} is not local only: anyone on your network can open this page.\n")
            sys.stderr.write(f"Serving the explorer at http://{shown}:{port}/ (Ctrl+C to stop)\n")
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                sys.stderr.write("\nStopped.\n")


def run(argv):
    args = parse_args(argv)
    if args.test:
        rc = run_tests()
        if rc:
            sys.stderr.write("Local checks failed; fix them before building or pushing.\n")
            return rc
    readme = Path(args.readme).resolve() if args.readme else None
    findings = []
    try:
        data = extract.extract_all(ROOT, readme)
    except extract.CodeLinkError as err:
        findings.append(code_link_finding(err))
        data = None
    if data is not None:
        spec = extract.load_spec(ROOT)
        findings = validate.validate(data, spec, ROOT, readme)
        if args.json:
            public = {k: v for k, v in data.items() if not k.startswith("_")}
            Path(args.json).write_text(json.dumps(public, sort_keys=True, indent=2) + "\n", encoding="utf-8")

    # The page is rendered unless the code cannot be read. Findings that wait for a human (--ci) or only warn
    # still produce a page, with the affected items marked.
    failing = report.failing(findings, args.strict, args.ci)
    page_path = None
    if data is not None and not failing and not args.check:
        page_cfg = spec["page"]
        source = {"sha256": hashlib.sha256(data["_subgen_source"].encode("utf-8")).hexdigest(),
                  "repo_url": page_cfg["repo_url"].rstrip("/"), "ref": args.ref if args.ref is not None else page_cfg["ref"],
                  "published_url": page_cfg["published_url"]}
        page = render.render_page(data, spec, ROOT, source, [f for f in findings if f.needs_review])
        page_path = Path(args.out) if args.out else ROOT / render.PAGE_PATH
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_text(page, encoding="utf-8", newline="\n")
        shown = page_path.relative_to(ROOT) if page_path.is_relative_to(ROOT) else page_path
        sys.stderr.write(f"wrote {shown} ({len(page.encode('utf-8'))} bytes)\n")

    findings.sort(key=lambda f: (f.sort_key, f.title))
    sys.stderr.write(report.format_report(findings, args.strict, args.ci))
    if failing:
        prompt_path = Path(args.prompt_out)
        prompt_path.write_text(report.prompt_text(report.prompt_findings(findings, args.strict, args.ci)), encoding="utf-8", newline="\n")
        sys.stderr.write(f"Fix prompt written to {prompt_path} - give it to an LLM, then re-run this command.\n")
        return 1
    if Path(args.prompt_out).exists() and not args.check:
        Path(args.prompt_out).unlink()  # a prompt from an earlier failing run no longer applies
    if args.serve and page_path is not None:
        serve(page_path, args.host, args.port)
    return 0


def main(argv=None):
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(
            f"build_explorer.py: internal failure: {type(exc).__name__}: {exc}\n"
            "This is a bug in the generator or an input it could not read, not a docs finding.\n"
            "Fix tools/explorer/*; do not change subgen.py to make it parse.\n\n"
            + traceback.format_exc()
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
