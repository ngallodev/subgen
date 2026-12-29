"""Compare extracted data with the README and the spec, and produce findings."""

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import extract

TRUE_WORDS = {"true", "on", "1", "y", "yes"}

# README spellings of "empty string". They are compared like any literal, so rewording a default as prose
# is not a way to silence a default-mismatch finding.
EMPTY_DEFAULT = re.compile(r"\*\((?:empty|none)\)\*|''|\"\"", re.IGNORECASE)

NORMALIZATION_RULES = (
    "Defaults are compared after normalizing: `*(empty)*`, `*(none)*`, `*(None)*`, `''` and `\"\"` all mean the empty "
    "string; true/on/1/y/yes and false mean booleans; numbers compare by value; surrounding quotes are dropped. "
    "Other prose such as `*(auto)*` is not compared, so do not reword a default as prose to make a mismatch disappear."
)


@dataclass
class Finding:
    category: str  # code-link | skip-rules | settings | readme | flows
    name: str  # short kind within the category
    severity: str  # error | warning | info
    title: str
    where: list = field(default_factory=list)
    expected: str = ""
    found: str = ""
    why: str = ""
    fix: list = field(default_factory=list)
    excerpt: str = ""
    edit: list = field(default_factory=list)  # files an agent may edit for this finding
    sort_key: tuple = ()
    needs_review: bool = False  # needs hand-written text or a human decision; never blocks in --ci mode
    item: tuple = ()  # (kind, id) of the check, gate or recheck the finding is about


# --------------------------------------------------------------------------
# default normalization

def _is_number(text):
    try:
        float(text)
        return True
    except (TypeError, ValueError):
        return False


def _norm(value, converters):
    """Normalize a scalar so '`True`', True and 'true' compare equal."""
    text = "" if value is None else str(value).strip()
    if "convert_to_bool" in converters or text.lower() in ("true", "false"):
        return "true" if text.lower() in TRUE_WORDS else "false"
    if _is_number(text):
        return format(float(text), "g")
    return text


def code_default(setting, placeholders=None):
    """(display text, normalized value or None when not comparable, reason).

    `placeholders` is [readme.placeholder_defaults] from spec.toml: settings whose code default is an example
    value that the README deliberately documents as unset."""
    d = setting["default"]
    if d["kind"] == "literal":
        shown = repr(d["value"]) if isinstance(d["value"], str) else str(d["value"])
        if setting["name"] in (placeholders or {}):
            return shown, None, f"the code default is a placeholder ({placeholders[setting['name']]})"
        if d.get("implicit"):
            shown += " (no default given; the converter turns missing into False)"
        return shown, _norm(d["value"], setting["converters"]), None
    if d["kind"] == "computed":
        return f"computed: {d['source']}", None, "the code computes the default"
    return "none (no default passed to the read)", None, "the code passes no default at the read; it is applied elsewhere"


def readme_default(row, index):
    """(display text, normalized value or None, reason when not comparable)."""
    raw = row["default"].strip()
    names = row["names"]
    if len(names) == 1 and EMPTY_DEFAULT.fullmatch(raw.replace("`", "").strip()):
        return raw, "", None
    if "*" in raw.replace("`", ""):
        return raw, None, "the README describes the default in prose"
    spans = re.findall(r"`([^`]*)`", raw)
    rest = re.sub(r"`[^`]*`", "", raw).replace("/", "").strip()
    if len(names) > 1:
        if len(spans) != len(names) or rest:
            return raw, None, "the README default cell does not map one value to each name"
        span = spans[index]
    else:
        if len(spans) != 1 or rest:
            return raw, None, "the README describes the default in prose"
        span = spans[0]
    if len(span) >= 2 and span[0] == span[-1] and span[0] in "'\"":
        span = span[1:-1]
    return raw, span, None


def _compare(code_norm, readme_text):
    # README values are text; numbers and booleans are normalized like the code's.
    low = readme_text.strip()
    if low.lower() in ("true", "false"):
        return code_norm == low.lower()
    if _is_number(low) and _is_number(code_norm):
        return format(float(low), "g") == code_norm
    return low == code_norm


# --------------------------------------------------------------------------

def _excerpt(source_lines, line, before=1, after=1):
    lo, hi = max(1, line - before), min(len(source_lines), line + after)
    return "\n".join(f"{n:>5}  {source_lines[n - 1]}" for n in range(lo, hi + 1))


def validate(data, spec, root, readme_path=None):
    findings = []
    subgen_lines = data["_subgen_source"].splitlines()
    readme_lines = Path(readme_path or root / extract.README).read_text(encoding="utf-8").splitlines()
    ignore = (spec.get("settings") or {}).get("ignore") or {}
    placeholders = (spec.get("readme") or {}).get("placeholder_defaults") or {}

    # settings: env uses the extractor could not turn into a setting.
    for use in data["unparsed_env_uses"]:
        key = f"{use['function'] or '<module>'}:{use['arg']}"
        if key in ignore:
            continue
        findings.append(Finding(
            category="settings", name="unclassified-read", severity="error",
            title=f"{extract.SUBGEN}:{use['line']} uses the environment in a way the extractor cannot read",
            where=[f"{extract.SUBGEN}:{use['line']}", f"{extract.SPEC} [settings.ignore] (key not present: \"{key}\")"],
            expected="Every os.getenv/os.environ use is either a plain os.getenv('NAME', default) / "
                     "get_env_with_fallback('NEW', 'OLD', default, converter) call, which is extracted as a setting, "
                     "or is listed in [settings.ignore] with a reason.",
            found=f"{use['mode']} of `{use['arg']}` in {use['function'] or 'module scope'}",
            why="A setting read this way would be missing from the settings reference and the README check, and nobody would be told.",
            fix=[
                "If the read is a real setting with a constant name, change the extractor in tools/explorer/extract.py "
                "to understand this call shape (do not special-case the name).",
                f"If the read is not a user setting (a written variable, a loop over names, a helper), add "
                f"`\"{key}\" = \"<one-line reason taken from the code>\"` to [settings.ignore] in {extract.SPEC}.",
                "Do not change subgen.py to make the extractor happy.",
            ],
            excerpt=_excerpt(subgen_lines, use["line"], 2, 2),
            edit=[extract.SPEC, "tools/explorer/extract.py"],
            sort_key=("settings", extract.SUBGEN, use["line"]),
        ))

    # settings: ignore entries that no longer match any env read.
    used_keys = {f"{u['function'] or '<module>'}:{u['arg']}" for u in data["unparsed_env_uses"]} | set(data["ignored_settings"])
    for key in sorted(ignore):
        if key in used_keys:
            continue
        func_part = key.split(":", 1)[0]
        near = sorted(k for k in used_keys if k.split(":", 1)[0] == func_part)
        findings.append(Finding(
            category="settings", name="stale-ignore", severity="warning",
            title=f"[settings.ignore] entry \"{key}\" matches no env read in {extract.SUBGEN}",
            where=[f"{extract.SPEC} [settings.ignore] \"{key}\""],
            expected="Every [settings.ignore] key is either `<enclosing function or <module>>:<first argument>` of an "
                     "os.getenv/os.environ use that the extractor cannot turn into a setting, or the name of an env variable "
                     "that the code reads but that is not a Subgen setting.",
            found="no such use in the current code" + (f"; keys in the same function: {', '.join(near)}" if near else ""),
            why="A leftover ignore entry would silently hide a future env read with the same key, which is the "
                "situation the ignore list exists to catch.",
            fix=[f"If the code that read it was removed or renamed, delete the entry from {extract.SPEC}.",
                 "If the function or argument was renamed, change the key to match the current code (keep the reason accurate).",
                 "Do not change subgen.py to make the entry match."],
            edit=[extract.SPEC],
            sort_key=("settings", key, 0),
        ))

    # settings: placeholder entries that match no setting.
    known_names = {s["name"] for s in data["settings"]}
    for name in sorted(set(placeholders) - known_names):
        findings.append(Finding(
            category="settings", name="stale-placeholder", severity="warning",
            title=f"[readme.placeholder_defaults] entry \"{name}\" matches no setting",
            where=[f"{extract.SPEC} [readme.placeholder_defaults] \"{name}\""],
            expected="Every key is the env name of a setting the code reads.",
            found="no such setting in subgen.py, launcher.py or entrypoint.sh",
            why="A leftover entry would hide a README default mismatch if the name is ever used again.",
            fix=[f"If the setting was removed or renamed, delete or rename the entry in {extract.SPEC}.",
                 "Do not change subgen.py."],
            edit=[extract.SPEC], sort_key=("settings", "placeholder:" + name, 0)))

    # README comparison.
    by_name, legacy_names = {}, set()
    for s in data["settings"]:
        by_name.setdefault(s["name"], s)
        legacy_names.update(s["legacy_all"])
    documented = {}
    for row in data["readme"]:
        for i, name in enumerate(row["names"]):
            documented.setdefault(name, (row, i))

    for name in sorted(by_name):
        s = by_name[name]
        if name not in documented:
            where = [f"{s['file']}:{s['line']}"]
            findings.append(Finding(
                category="readme", name="missing-row", severity="warning",
                title=f"{name} is read by the code but not documented in the README",
                where=where,
                expected=f"A row for {name} in a table under \"{extract.README_SECTION}\" in README.md.",
                found="no README row with this name",
                why="Users can only discover settings that are documented; the settings reference is built from the code and would show one the README never mentions.",
                fix=[f"Add a `| Variable | Default | Description |` row for {name} to the matching section of README.md. "
                     f"Take the default from the code ({code_default(s, placeholders)[0]}) and describe what the code does with it.",
                     "If the setting should stay undocumented, say so in your report; do not hide it from the extractor."],
                excerpt=_excerpt(subgen_lines, s["line"]) if s["file"] == extract.SUBGEN else "",
                edit=["README.md"],
                sort_key=("readme", name, 0),
            ))
            continue
        row, idx = documented[name]
        shown_code, norm, why_code = code_default(s, placeholders)
        shown_readme, readme_val, why_readme = readme_default(row, idx)
        if norm is None or readme_val is None:
            reason = why_code if norm is None else why_readme
            findings.append(Finding(
                category="readme", name="default-not-compared", severity="info",
                title=f"{name}: README default not compared ({reason})",
                where=[f"README.md:{row['line']}", f"{s['file']}:{s['line']}"],
                expected="", found=f"README `{shown_readme}`; code {shown_code}",
                sort_key=("readme", name, 0),
            ))
            continue
        if not _compare(norm, readme_val) and s["default"].get("passed_to"):
            findings.append(Finding(
                category="readme", name="default-not-compared", severity="info",
                title=f"{name}: README default not compared (the value is passed to {s['default']['passed_to']}(), which can apply its own default)",
                where=[f"README.md:{row['line']}", f"{s['file']}:{s['line']}"],
                expected="", found=f"README `{shown_readme}`; code {shown_code}",
                sort_key=("readme", name, 0),
            ))
        elif not _compare(norm, readme_val):
            reads = ", ".join(str(r["line"]) for r in s["reads"])
            findings.append(Finding(
                category="readme", name="default-mismatch", severity="warning",
                title=f"{name}: README default differs from the code default",
                where=[f"README.md:{row['line']}", f"{s['file']}:{s['line']}"],
                expected=f"README default matches the code: {shown_code}",
                found=f"README says: {shown_readme}",
                why="Users copy the documented default into their config and reason about behaviour from it; a wrong default changes what is skipped or transcribed without any error.",
                fix=[f"Change the Default cell of the {name} row (README.md:{row['line']}) to the code value.",
                     "If the README value is what you want, the code is the thing that looks wrong: stop and report it. "
                     "Never change subgen.py to make the docs pass.",
                     NORMALIZATION_RULES],
                excerpt=_excerpt(readme_lines, row["line"], 0, 0)
                + ("\n" + _excerpt(subgen_lines, s["line"], 0, 0) if s["file"] == extract.SUBGEN else ""),
                edit=["README.md"],
                sort_key=("readme", name, 0),
            ))
            if len(s["reads"]) > 1:
                findings[-1].found += f" (code reads this setting at lines {reads})"

    known = set(by_name) | legacy_names
    for name in sorted(documented):
        if name in known:
            continue
        row, _ = documented[name]
        findings.append(Finding(
            category="readme", name="extra-row", severity="warning",
            title=f"{name} is documented in the README but no code reads it",
            where=[f"README.md:{row['line']}"],
            expected=f"{name} (or a legacy alias of it) read by subgen.py, launcher.py or entrypoint.sh.",
            found="no os.getenv / get_env_with_fallback / ${NAME:-default} for this name",
            why="A documented setting that does nothing makes users think they have configured something that is ignored.",
            fix=[f"If the setting was renamed, update README.md:{row['line']} to the new name.",
                 f"If it was removed, delete the row (README.md:{row['line']}).",
                 "If the code reads it in a way the extractor misses, fix the extractor; do not edit the spec to list it."],
            excerpt=_excerpt(readme_lines, row["line"], 0, 0),
            edit=["README.md", "tools/explorer/extract.py"],
            sort_key=("readme", name, 0),
        ))

    findings.extend(validate_skip_rules(data, spec))
    findings.extend(validate_page_config(spec))
    findings.extend(validate_readme_link(spec, "\n".join(readme_lines)))
    findings.extend(validate_simulator(data, (root / extract.CHECKS_JS).read_text(encoding="utf-8")))
    from . import flows  # imported here: flows builds on Finding
    names = {s["name"] for s in data["settings"]}
    flows_model, flow_findings = flows.resolve(spec, data["_subgen_source"], names)
    findings.extend(flow_findings)
    from . import faq, render
    skip = render.skip_model(data, spec, [])
    findings.extend(faq.resolve_all(spec, data, skip, flows_model, names)[2])
    findings.extend(render.user_findings(data, spec))
    mark_needs_review(findings)
    findings.sort(key=lambda f: (f.sort_key, f.title))
    return findings




# --------------------------------------------------------------------------
# Findings that wait for a human instead of meaning the code cannot be read. In --ci mode they do not fail the
# build: the page is built from the code and the item is marked "explanation may be out of date".
REVIEW_NAMES = {"stale-placeholder", "check-added", "check-changed", "check-removed", "gate-added", "gate-changed", "gate-removed",
                "recheck-added", "recheck-changed", "recheck-removed", "unclassified-read", "stale-ignore"}


def mark_needs_review(findings):
    for f in findings:
        if f.category == "readme" and f.severity != "info":
            f.needs_review = True
        elif f.category in ("skip-rules", "settings") and f.name in REVIEW_NAMES:
            f.needs_review = True
        if f.category == "skip-rules" and f.name in REVIEW_NAMES and ":" in str(f.sort_key[1]):
            f.item = tuple(str(f.sort_key[1]).split(":", 1))


# --------------------------------------------------------------------------
# skip rules: checks, admission gates and the dequeue recheck against the spec

STRUCTURE_HELP = (
    "The extractor expects this structure in {where}: {expect} It reads the code by that structure and never guesses, "
    "so a refactor that breaks it must be answered by teaching the generator the new structure."
)
CHECK_EXPECT = (
    "each skip check starts with a numbered comment (`# 3a. text`) at the indentation of the function body, ids are unique and "
    "ascend, and each check is exactly one top-level `if` block right below its comment (or nothing, for a group heading); "
    "the function ends with `return False`."
)
GATE_EXPECT = (
    "each admission gate is a top-level `if ...: return` or an assignment to a parameter, identified by the first call in its "
    "condition (or a `detect...` task type when there is none)."
)


def gate_route_keys(spec):
    """Use valid, unique spec keys; invalid entries retain the legacy key in --ci builds."""
    entries = spec.get("gate", [])
    counts = {}
    for entry in entries:
        key = entry.get("key")
        if isinstance(key, str) and re.fullmatch(r"[a-z0-9-]+", key):
            counts[key] = counts.get(key, 0) + 1
    return {
        str(entry.get("id")): entry["key"] if isinstance(entry.get("key"), str)
        and re.fullmatch(r"[a-z0-9-]+", entry["key"]) and counts[entry["key"]] == 1
        else str(entry.get("id"))
        for entry in entries
    }


def _gate_key_findings(spec):
    entries = spec.get("gate", [])
    counts = {}
    for entry in entries:
        key = entry.get("key")
        if isinstance(key, str) and re.fullmatch(r"[a-z0-9-]+", key):
            counts[key] = counts.get(key, 0) + 1
    out = []
    for entry in entries:
        ident, key = str(entry.get("id")), entry.get("key")
        issue = ("missing" if key is None else "invalid" if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9-]+", key)
                 else "duplicate" if counts[key] > 1 else None)
        if issue is None:
            continue
        out.append(Finding(
            category="skip-rules", name="gate-key-" + issue, severity="error",
            title=f"Admission gate {ident} has a {issue} route key",
            where=[f'{extract.SPEC} [[gate]] id = "{ident}"'],
            expected="Every admission gate has a unique key matching [a-z0-9-]+.",
            found="missing" if key is None else repr(key),
            why="Gate route keys appear in the page address bar and must use plain, unique words.",
            fix=[f'Add a unique kebab-case `key` to this [[gate]] entry in {extract.SPEC}.'],
            edit=[extract.SPEC], sort_key=("skip-rules", "gate:" + ident, 7), needs_review=True,
            item=("gate", ident)))
    return out


def _structure_findings(data):
    out = []
    for source_key, func_name, expect in (("skip", "should_skip_file", CHECK_EXPECT), ("gates", "gen_subtitles_queue", GATE_EXPECT)):
        for pr in data[source_key]["problems"]:
            out.append(Finding(
                category="skip-rules", name="structure", severity="error",
                title=f"{func_name} no longer has the structure the extractor reads: {pr['kind']}",
                where=[f"{extract.SUBGEN}:{pr['line']}"],
                expected=expect, found=pr["detail"],
                why="Skip checks and gates are attached to their explanations by position. Reading a changed structure "
                    "anyway could label a check with another check's text, so the build stops instead.",
                fix=[f"If the code change is intended, update the extractor in tools/explorer/extract.py (and "
                     f"{extract.SPEC} if ids changed) to read the new structure.",
                     "If it is a slip in a comment (swapped or duplicated numbers), report it; do not edit subgen.py to satisfy the docs.",
                     "Never change subgen.py behavior or layout to make the extractor pass."],
                excerpt=_excerpt(data["_subgen_source"].splitlines(), pr["line"], 2, 2),
                edit=["tools/explorer/extract.py", extract.SPEC],
                sort_key=("skip-rules", "structure:" + source_key, pr["line"])))
    return out


def _depends_text(item):
    deps = item.get("depends_on") or []
    return ", ".join(f"{d['name']} ({extract.SUBGEN}:{d['line']})" for d in deps) or "no other subgen.py function"


def _compare_entries(kind, label, code_items, spec_entries, spec_table, subgen_lines):
    """code_items: {id: item with fingerprint, line, source|test}; spec_entries: {id: entry}."""
    out = []
    for cid in sorted(code_items):
        item = code_items[cid]
        entry = spec_entries.get(cid)
        shown = item.get("source") or item.get("test") or ""
        if entry is None:
            out.append(Finding(
                category="skip-rules", name=f"{kind}-added", severity="error",
                title=f"{label} {cid} exists in the code but has no [[{spec_table}]] entry",
                where=[f"{extract.SUBGEN}:{item['line']}", f"{extract.SPEC} [[{spec_table}]] id = \"{cid}\""],
                expected=f"A [[{spec_table}]] entry with id = \"{cid}\", an `explain` text and the current fingerprint.",
                found="no entry",
                why="The page would show the code with no explanation, and later changes to it would go unnoticed.",
                fix=[f"Read the code below and the functions it calls ({_depends_text(item)}), then add the entry to {extract.SPEC} "
                     f"with a plain-language `explain` and `fingerprint = \"{item['fingerprint']}\"`.",
                     "Do not change subgen.py."],
                excerpt=shown, edit=[extract.SPEC], sort_key=("skip-rules", f"{kind}:{cid}", 1)))
            continue
        if entry.get("fingerprint") != item["fingerprint"]:
            out.append(Finding(
                category="skip-rules", name=f"{kind}-changed", severity="error",
                title=f"{label} {cid}, or a function it calls, changed since its fingerprint was recorded",
                where=[f"{extract.SUBGEN}:{item['line']}", f"{extract.SPEC} [[{spec_table}]] id = \"{cid}\""],
                expected=f"fingerprint {entry.get('fingerprint')}", found=f"fingerprint {item['fingerprint']}",
                why="The `explain` text in the spec was written against older code. If it no longer matches, the page "
                    "tells readers something the code does not do.",
                fix=[f"Re-read the source below and every function it depends on ({_depends_text(item)}). "
                     f"Update the `explain` text of this entry in {extract.SPEC} if the behaviour it describes changed.",
                     f"Only after that, set `fingerprint = \"{item['fingerprint']}\"` for this entry.",
                     "A formatting-only or comment-only change does not alter the fingerprint, so a mismatch is always a real change.",
                     "Do not change subgen.py to make the fingerprint match."],
                excerpt=shown, edit=[extract.SPEC], sort_key=("skip-rules", f"{kind}:{cid}", 2)))
        if not str(entry.get("explain", "")).strip():
            out.append(Finding(
                category="skip-rules", name=f"{kind}-added", severity="error",
                title=f"[[{spec_table}]] {cid} has no `explain` text",
                where=[f"{extract.SPEC} [[{spec_table}]] id = \"{cid}\""],
                expected="A plain-language `explain` string.", found="missing or empty",
                why="The page node would show no explanation.",
                fix=[f"Write it from the code and the functions it calls ({_depends_text(item)})."],
                edit=[extract.SPEC], sort_key=("skip-rules", f"{kind}:{cid}", 3)))
    for cid in sorted(set(spec_entries) - set(code_items)):
        if spec_entries[cid].get("group"):
            continue
        out.append(Finding(
            category="skip-rules", name=f"{kind}-removed", severity="error",
            title=f"[[{spec_table}]] {cid} in {extract.SPEC} matches no {label.lower()} in the code",
            where=[f"{extract.SPEC} [[{spec_table}]] id = \"{cid}\""],
            expected=f"Ids as extracted: {', '.join(sorted(code_items)) or 'none'}.", found=f"id {cid} only in the spec",
            why="The page would explain something the code no longer has.",
            fix=[f"If it was removed, delete the entry from {extract.SPEC}.",
                 "If it was renumbered or renamed, change the id and re-read the code before updating the fingerprint.",
                 "Do not restore it in subgen.py."],
            edit=[extract.SPEC], sort_key=("skip-rules", f"{kind}:{cid}", 4)))
    return out


def validate_skip_rules(data, spec):
    subgen_lines = data["_subgen_source"].splitlines()
    out = _structure_findings(data)
    out += _gate_key_findings(spec)
    checks = {c["id"]: c for c in data["skip"]["checks"] if not c["header_only"]}
    for c in checks.values():
        c["line"] = c["start_line"]
    spec_checks = {str(e.get("id")): e for e in spec.get("skip_check", [])}
    out += _compare_entries("check", "Skip check", checks, spec_checks, "skip_check", subgen_lines)

    # Header-only comments (group headings) are declared in the spec with `group = true`, so that a check
    # whose body disappeared is not mistaken for a heading. Checks that cannot skip declare `never_skips = true`.
    for c in data["skip"]["checks"]:
        entry = spec_checks.get(c["id"])
        if c["header_only"] and not (entry and entry.get("group")):
            out.append(Finding(
                category="skip-rules", name="structure", severity="error",
                title=f"Comment {c['id']} in should_skip_file has no statements and is not declared as a group heading",
                where=[f"{extract.SUBGEN}:{c['start_line']}", f"{extract.SPEC} [[skip_check]] id = \"{c['id']}\""],
                expected="A numbered comment is followed by its `if` block, or listed with `group = true` in the spec.",
                found="no statements below the comment",
                why="A check whose code was moved or deleted would otherwise be shown as a heading.",
                fix=["If the check moved into a helper, the extractor has to follow it: update tools/explorer/extract.py.",
                     f"If it is a heading, add `[[skip_check]] id = \"{c['id']}\" group = true` to {extract.SPEC}."],
                excerpt=c["source"], edit=["tools/explorer/extract.py", extract.SPEC],
                sort_key=("skip-rules", f"check:{c['id']}", 0)))
        elif entry and entry.get("group") and not c["header_only"]:
            out.append(Finding(
                category="skip-rules", name="structure", severity="error",
                title=f"Check {c['id']} is declared as a group heading but now has code",
                where=[f"{extract.SPEC} [[skip_check]] id = \"{c['id']}\"", f"{extract.SUBGEN}:{c['start_line']}"],
                expected="`group = true` only for comments with no statements.", found="the comment has an `if` block",
                why="The check would be shown without its explanation.",
                fix=[f"Replace the entry in {extract.SPEC} with a normal one (explain and fingerprint)."],
                excerpt=c["source"], edit=[extract.SPEC], sort_key=("skip-rules", f"check:{c['id']}", 0)))
        if not c["header_only"] and entry:
            never = bool(entry.get("never_skips"))
            if not c["returns_true"] and not never:
                out.append(Finding(
                    category="skip-rules", name="structure", severity="error",
                    title=f"Check {c['id']} has no `return True` path and is not declared `never_skips`",
                    where=[f"{extract.SUBGEN}:{c['start_line']}", f"{extract.SPEC} [[skip_check]] id = \"{c['id']}\""],
                    expected="Every check contains a `return True`, or the spec says `never_skips = true` (a lookup step).",
                    found="no `return True` in the block",
                    why="The skip may have moved into a helper or another statement, and the page would still list this check as the one that skips.",
                    fix=["If the check is a lookup that never skips, add `never_skips = true` to its entry.",
                         "If the skip moved elsewhere, update tools/explorer/extract.py to follow it. Do not change subgen.py."],
                    excerpt=c["source"], edit=["tools/explorer/extract.py", extract.SPEC],
                    sort_key=("skip-rules", f"check:{c['id']}", 5)))
            elif c["returns_true"] and never:
                out.append(Finding(
                    category="skip-rules", name="check-changed", severity="error",
                    title=f"Check {c['id']} is declared `never_skips` but now has a `return True` path",
                    where=[f"{extract.SUBGEN}:{c['start_line']}", f"{extract.SPEC} [[skip_check]] id = \"{c['id']}\""],
                    expected="`never_skips = true` only on checks without `return True`.", found="a `return True` exists",
                    why="The page would say this check never skips a file.",
                    fix=[f"Re-read the code, update `explain` and remove `never_skips` in {extract.SPEC}."],
                    excerpt=c["source"], edit=[extract.SPEC], sort_key=("skip-rules", f"check:{c['id']}", 6)))

    gates = {g["id"]: g for g in data["gates"]["gates"]}
    out += _compare_entries("gate", "Admission gate", gates, {str(e.get("id")): e for e in spec.get("gate", [])},
                            "gate", subgen_lines)
    rc = data["recheck"]
    rc_item = dict(rc, test=f"{rc['function']} (lines {rc['line']}-{rc['end_line']})")
    out += _compare_entries("recheck", "Dequeue recheck", {rc["function"]: rc_item},
                            {str(e.get("id")): e for e in spec.get("recheck", [])}, "recheck", subgen_lines)
    if not rc["call_sites"]:
        out.append(Finding(
            category="code-link", name="call-missing", severity="error",
            title=f"{rc['function']} is no longer called by anything",
            where=[f"{extract.SUBGEN}:{rc['line']}"],
            expected="A call from the queue worker that re-checks a job when it is dequeued.", found="no call site",
            why="The page shows the recheck as a step after the queue; if nothing calls it, that step does not exist.",
            fix=["If the recheck was removed or renamed, update the extractor (tools/explorer/extract.py) and the spec.",
                 "Do not change subgen.py."],
            edit=["tools/explorer/extract.py", extract.SPEC], sort_key=("code-link", rc["function"], 0)))
    return out


def validate_page_config(spec):
    page = spec.get("page") or {}
    out = []
    for key in ("repo_url", "ref", "published_url"):
        if not str(page.get(key, "")).strip():
            out.append(Finding(
                category="code-link", name="page-config-missing", severity="error",
                title=f"{extract.SPEC} [page] has no `{key}`",
                where=[f"{extract.SPEC} [page]"],
                expected="`[page]` with `repo_url` (https://github.com/<owner>/<repo>), `ref` (a branch or tag) and `published_url` (where the page is published).",
                found="missing", why="Source links are built as <repo_url>/blob/<ref>/subgen.py#L<n>; there is no git lookup.",
                fix=[f"Add `{key}` to [page] in {extract.SPEC}."], edit=[extract.SPEC],
                sort_key=("code-link", "page:" + key, 0)))
    return out


def validate_readme_link(spec, readme_text):
    url = str((spec.get("page") or {}).get("published_url", "")).strip()
    if not url or url in readme_text:
        return []
    return [Finding(
        category="readme", name="link-missing", severity="warning",
        title="README.md does not link to the published explorer page",
        where=[f"{extract.README}", f"{extract.SPEC} [page] published_url = \"{url}\""],
        expected=f"The README sentence about skipped files links to {url}.",
        found="that URL does not appear in README.md",
        why="Users find the explorer through the README.",
        fix=[f"Point the explorer link in README.md at {url}, or update published_url in {extract.SPEC} if the page moved."],
        edit=[extract.README, extract.SPEC], sort_key=("readme", "published_url", 0), needs_review=True)]


# --------------------------------------------------------------------------
# simulator: docs/explorer/assets/checks.js mirrors the skip rules; each step records the fingerprint it was written against

JS_BLOCK = re.compile(r"/\* explorer:(checks|gates|recheck):begin \*/(.*?)/\* explorer:\1:end \*/", re.S)
JS_ENTRY = re.compile(r'(?:"([\w.]+)"\s*:|const (RECHECK)\s*=)\s*\{\s*run:\s*\w+,\s*fingerprint:\s*"(sha256:[0-9a-f]+)"')
SIM_PREFIX = {"checks": "check:", "gates": "gate:"}


def js_fingerprints(js_text):
    """{"check:4": fingerprint, "gate:has_audio": ..., "recheck": ...} as written in the marked blocks of checks.js."""
    out = {}
    for m in JS_BLOCK.finditer(js_text):
        kind = m.group(1)
        for e in JS_ENTRY.finditer(m.group(2)):
            key = "recheck" if kind == "recheck" else SIM_PREFIX[kind] + e.group(1)
            out[key] = e.group(3)
    return out


def code_fingerprints(data):
    out = {"check:" + c["id"]: c["fingerprint"] for c in data["skip"]["checks"] if not c["header_only"]}
    out.update({"gate:" + g["id"]: g["fingerprint"] for g in data["gates"]["gates"]})
    out["recheck"] = data["recheck"]["fingerprint"]
    return out


def sim_label(key):
    if key == "recheck":
        return "the dequeue recheck (_planned_subtitle_exists)"
    kind, ident = key.split(":", 1)
    return f"{kind} {ident}"


def validate_simulator(data, js_text):
    js, code = js_fingerprints(js_text), code_fingerprints(data)
    out = []
    for key in sorted(set(js) | set(code)):
        label = sim_label(key)
        where = [f"{extract.CHECKS_JS} (the marked block for {label})"]
        if key not in js:
            name, title = "simulator-added", f"The simulator has no model of {label}"
            expected, found = f"An entry for {label} with its fingerprint.", "no entry"
            fix = ["Read the new code in subgen.py, add a function for it to checks.js and an entry in the marked block with the fingerprint "
                   f"{code[key]}.", "Run `python tools/build_explorer.py --test`: the parity test shows where the model and the code disagree."]
        elif key not in code:
            name, title = "simulator-removed", f"The simulator models {label}, which the code no longer has"
            expected, found = "Entries only for steps that exist in subgen.py.", "an entry for a removed step"
            fix = ["Remove the function and its entry from checks.js."]
        elif js[key] != code[key]:
            name, title = "simulator-changed", f"{label} changed since the simulator was written"
            expected, found = f"fingerprint {code[key]}", f"fingerprint {js[key]} in checks.js"
            fix = ["Read the changed Python for this step and its helpers (named in the Skip rules tab) and make the function in checks.js agree. "
                   "Only then set the fingerprint in checks.js to the expected value.",
                   "If the behaviour did not change, only the fingerprint needs updating."]
        else:
            continue
        out.append(Finding(
            category="skip-rules", name=name, severity="error", title=title, where=where, expected=expected, found=found,
            why="Until the model is checked against the code, the simulator may answer differently from Subgen. The page marks this step "
                "'may be out of date' and the parity test skips scenarios that depend on it.",
            fix=fix, edit=[extract.CHECKS_JS], sort_key=("skip-rules", "sim:" + key, 0), needs_review=True, item=("sim", key)))
    return out
