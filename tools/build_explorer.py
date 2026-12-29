#!/usr/bin/env python3
"""Check subgen's documented behaviour against the code and report findings.

Reads subgen.py, launcher.py, entrypoint.sh and README.md, compares them with
docs/explorer/spec.toml and prints findings grouped by severity. Nothing is written except the optional --json file.

Exit codes: 0 clean, 1 findings that fail the build, 2 internal failure.
When the build fails, the report ends with a prompt that can be handed to a coding agent.
"""

import argparse
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from explorer import extract, report, validate  # noqa: E402


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true",
                   help="verify only: write nothing (this is the form CI runs)")
    p.add_argument("--ci", action="store_true",
                   help="for automation: findings that only need a human (changed explanations, README rows) are reported "
                        "but do not fail; only hard errors (code that cannot be read) do")
    p.add_argument("--strict", action="store_true", help="treat warnings as errors")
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


def run(argv):
    args = parse_args(argv)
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

    findings.sort(key=lambda f: (f.sort_key, f.title))
    sys.stderr.write(report.format_report(findings, args.strict, args.ci))
    return 1 if report.failing(findings, args.strict, args.ci) else 0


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
