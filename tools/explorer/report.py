"""Format findings and the agent prompt. Output is deterministic."""

SEVERITY_ORDER = ["error", "warning", "info"]

REQUIRED_COMMANDS = [
    "python tools/build_explorer.py --strict",
]


def _indent(text, prefix):
    return "\n".join(prefix + line if line else prefix.rstrip() for line in text.splitlines())


def _truncate(text, width=240):
    return "\n".join(line if len(line) <= width else line[: width - 3] + "..." for line in text.splitlines())


def format_finding(f):
    out = [f"[{f.category} {f.name}] {f.severity}: {f.title}"]
    if f.where:
        out.append("  where:    " + "\n            ".join(f.where))
    if f.expected:
        out.append(f"  expected: {f.expected}")
    if f.found:
        out.append(f"  found:    {f.found}")
    if f.why:
        out.append(f"  why:      {f.why}")
    if f.fix:
        out.append("  how to fix:")
        for i, option in enumerate(f.fix, 1):
            out.append(f"    {i}. {option}")
    if f.excerpt:
        out.append("  code:")
        out.append(_indent(_truncate(f.excerpt), "    | "))
    return "\n".join(out)


def failing(findings, strict, ci=False):
    """Findings that fail the build. With ci, findings that only need a human (needs_review) never do."""
    return [f for f in findings
            if (f.severity == "error" or (strict and f.severity == "warning")) and not (ci and f.needs_review)]


def prompt_findings(findings, strict, ci=False):
    """What the agent prompt covers: the failing findings, plus in ci mode the ones waiting for review."""
    bad = failing(findings, strict, ci)
    if ci:
        bad += [f for f in findings if f.needs_review and f.severity != "info" and f not in bad]
    return sorted(bad, key=lambda f: (f.sort_key, f.title))


def format_report(findings, strict, ci=False):
    parts = []
    counts = {s: sum(1 for f in findings if f.severity == s) for s in SEVERITY_ORDER}
    for sev in SEVERITY_ORDER:
        group = [f for f in findings if f.severity == sev]
        if not group:
            continue
        label = {"error": "ERRORS", "warning": "WARNINGS" + (" (errors under --strict)" if strict else ""),
                 "info": "INFO (not failures)"}[sev]
        parts.append(f"=== {label}: {len(group)} ===")
        if sev == "info":
            parts.extend(_info_line(f) for f in group)
        else:
            parts.append("\n\n".join(format_finding(f) for f in group))
        parts.append("")
    parts.append(f"Summary: {counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} info.")
    if ci:
        parts[-1] += f" {sum(1 for f in findings if f.needs_review)} need review (not failures in --ci mode)."
    return "\n".join(parts) + "\n"


def _info_line(f):
    where = f.where[0] if f.where else ""
    return f"  [{f.category} {f.name}] {f.title}  [{where}]"


def prompt_text(bad):
    """The fix prompt as the contents of explorer-fix-prompt.md: the instructions an LLM needs, nothing else."""
    lines = agent_prompt(bad).splitlines()
    return "\n".join(line for line in lines if not line.startswith("----- ")) + "\n"


def agent_prompt(bad):
    edit_files = sorted({p for f in bad for p in f.edit})
    lines = [
        "----- AGENT PROMPT (copy everything between the fences) -----",
        "```",
        "The subgen logic explorer build reports the findings below. Fix them without",
        "hard-coding anything the generator extracts from the code.",
        "",
        "Findings:",
    ]
    for i, f in enumerate(bad, 1):
        lines.append(f"{i}. [{f.category} {f.name}] {f.title}")
        for w in f.where:
            lines.append(f"   at {w}")
        if f.expected:
            lines.append(f"   expected: {f.expected}")
        if f.found:
            lines.append(f"   found: {f.found}")
        for j, option in enumerate(f.fix, 1):
            lines.append(f"   option {j}: {option}")
        if f.excerpt:
            lines.append("   code:")
            lines.append(_indent(_truncate(f.excerpt), "     | "))
        lines.append(f"   may edit for this finding: {', '.join(f.edit) or 'see options'}")
    lines += [
        "",
        "Rules:",
        "- Edit only docs/explorer/spec.toml, docs/explorer/assets/*, tools/explorer/* or README.md, "
        "and only as each finding directs. Files named above: " + ", ".join(edit_files) + ".",
        "- Never edit the generated page. Rebuild it with python tools/build_explorer.py.",
        "- Never change subgen.py behavior to make the docs pass. If the code looks wrong, stop and report it.",
        "- Never write line numbers, defaults or setting lists into the spec or assets. They come from extraction.",
        "- Never update a fingerprint in docs/explorer/spec.toml before re-reading the changed Python (the check and the "
        "functions it calls) and updating that entry's `explain` text if the behavior changed.",
        "- Never update a fingerprint in docs/explorer/assets/checks.js before re-reading the changed Python and making the matching "
        "function in checks.js agree with it. python tools/build_explorer.py --test runs the parity test that shows disagreements.",
        "- Never add an entry to [settings.ignore] without a one-line reason taken from the code.",
        "- Never delete a spec entry to clear an error unless the code it describes is gone.",
        "",
        "These commands must pass when you are done:",
    ]
    lines += [f"  {c}" for c in REQUIRED_COMMANDS]
    lines += ["```", "----- END AGENT PROMPT -----"]
    return "\n".join(lines)
