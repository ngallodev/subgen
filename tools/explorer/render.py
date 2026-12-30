"""Turn extracted data and the spec into one self-contained HTML page (a single-page app).

Nothing here knows how subgen behaves. The page is a shell plus one JSON model; the scripts in
docs/explorer/assets build every view from that model with textContent, never with innerHTML.
Output is deterministic: sorted iteration, no timestamps, `\\n` line endings, assets inlined in a fixed order.
"""

import json
import re

from . import audience, extract, faq, flows, validate

ASSETS = "docs/explorer/assets"
PAGE_PATH = "explorer.html"
BUILD_COMMAND = "python tools/build_explorer.py"

# Inlined in this order. core.js defines the router and helpers; each tab file registers itself.
CSS_FILES = ["page.css"]
# The tab bar, in order. audience: "both" shows the tab in both modes, "dev" only in Developer mode (see audience.py).
TABS = [
    {"id": "overview", "label": "Overview", "audience": "both"},
    {"id": "flows", "label": "Flows", "audience": "both"},
    {"id": "skip-rules", "label": "Skip rules", "audience": "both"},
    {"id": "simulator", "label": "Simulator", "audience": "both"},
    {"id": "check-a-file", "label": "Check a real file", "audience": "both"},
    {"id": "settings", "label": "Settings", "audience": "both"},
    {"id": "faq", "label": "FAQ", "audience": "both"},
]
JS_FILES = ["core.js", "tab-overview.js", "tab-settings.js", "tab-skip-rules.js", "checks.js", "tab-simulator.js", "tab-flows.js", "tab-check-a-file.js", "tab-faq.js", "boot.js"]

CONVERTER_NAMES = {
    "convert_to_bool": "boolean",
    "int": "integer",
    "float": "number",
    "LanguageCode.from_string": "language",
    ".lower()": "lowercased",
    ".strip()": "trimmed",
}

NOT_IN_README = "Not in the README"
OTHER_README = "Other README rows"


def plain_group(text):
    """README section heading without the emoji it starts with."""
    return re.sub(r"[^\w\s&/,().'+-]", "", text).strip()


def plain_readme(text):
    """README markdown reduced to code spans and bold, which the page draws itself. Links become their text."""
    text = re.sub(r"<br\s*/?>", " ", text)
    return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)


def show_default(setting):
    d = setting["default"]
    if d["kind"] == "literal":
        if d.get("implicit"):
            return "False"
        v = d["value"]
        if isinstance(v, bool):
            return str(v)
        return repr(v) if isinstance(v, str) else str(v)
    if d["kind"] == "computed":
        return "computed: " + d["source"]
    return "none (set elsewhere)"


def plain_default(setting):
    """The default as a user would write it in the environment, without Python quoting or source expressions."""
    d = setting["default"]
    if d["kind"] == "literal":
        v = False if d.get("implicit") else d["value"]
        if v is None:
            return "(not set)"
        if isinstance(v, str):
            return v if v != "" else "(empty)"
        return str(v)
    if d["kind"] == "computed":
        return "(worked out at startup)"
    return "(not set)"


def plain_type(setting):
    """The kind of value a user writes: the first converter that changes its type, else text."""
    for c in setting["converters"]:
        if c.startswith("list of ") or c == '.split("|")':
            return "list, separated by |"
        if c in ("convert_to_bool", "int", "float", "LanguageCode.from_string"):
            return CONVERTER_NAMES[c]
    return "text"


def show_converter(setting):
    out = []
    for c in setting["converters"]:
        if c.startswith("list of "):
            out.append("list of languages")
        elif c == '.split("|")':
            out.append("separated by |")
        else:
            out.append(CONVERTER_NAMES.get(c, c))
    return ", ".join(out) or "text"


def excerpt_model(ex):
    return {"start": ex["start"], "text": ex["text"]}


def messages_model(messages):
    return [{"level": m.get("level", "info"), "line": m["line"], "source": m["source"]} for m in messages]


# --------------------------------------------------------------------------
# settings

def settings_model(data):
    readme_rows = {}
    for row in data["readme"]:
        for name in row["names"]:
            readme_rows.setdefault(name, row)
    by_name = {}
    for s in data["settings"]:
        by_name.setdefault(s["name"], s)

    sections = {}
    out = []
    for name in sorted(by_name):
        s = by_name[name]
        row = readme_rows.get(name)
        if row:
            section = plain_group(row["group"]) if row["group"] else OTHER_README
        else:
            section = NOT_IN_README
        sections.setdefault(section, row["line"] if row else 10 ** 9)
        if row:
            sections[section] = min(sections[section], row["line"])
        p = s["parsing"]
        out.append({
            "name": name,
            "legacy": list(s["legacy_all"]),
            "default": show_default(s),
            "plain_default": plain_default(s),
            "plain_type": plain_type(s),
            "type": show_converter(s),
            "section": section,
            "readme_line": row["line"] if row else 0,
            "description": plain_readme(row["description"]) if row else "",
            "file": s["file"],
            "line": s["line"],
            "converters": list(s["converters"]),
            "default_source": p["default_source"],
            "parse_line": p["line"],
            "statement": excerpt_model(p["statement"]) if p["statement"] else None,
            "uses": [{
                "function": u["function"],
                "doc": u["docstring"],
                "file": u["file"],
                "line": u["line"],
                "chain": [{"kind": c["kind"], "id": c["id"], "via": bool(c["via"])} for c in u["chain"]],
                "excerpt": excerpt_model(u["excerpt"]),
                "messages": messages_model(u["messages"]) if any(not c["via"] for c in u["chain"]) else [],
                "returns_skip": bool(u["returns_skip"]) and any(not c["via"] for c in u["chain"]),
            } for u in s["uses"]],
        })
    # README order first, undocumented last
    order = sorted(sections, key=lambda g: (g == NOT_IN_README, sections[g], g))
    out.sort(key=lambda s: (order.index(s["section"]), s["readme_line"], s["name"]))
    return out, order


# --------------------------------------------------------------------------
# skip rules: gates, checks, queue, recheck as one ordered chain of steps

def stale_text(marked, kind, rid):
    f = marked.get((kind, str(rid)))
    if f is None:
        return ""
    if f.name.endswith("-added"):
        return "No explanation has been written for this item yet."
    return "Explanation may be out of date: the code changed since this text was written."


def depends_model(deps):
    return [{"name": d["name"], "line": d["line"], "excerpt": excerpt_model(d["excerpt"])} for d in deps]


GATE_STOPS = {"reject": "Stops the file here when true.", "branch": "Decides how the file is queued.",
              "assign": "Sets the language used by the later steps."}


def gate_step(g, gates, explain, marked, stage, spec):
    key = validate.gate_route_keys(spec).get(g["id"], g["id"])
    step = {
        "key": "gate-" + key, "kind": "gate", "stage": stage, "ident": g["id"],
        "title": g["comment"] or g["id"], "line": g["line"], "end_line": g["end_line"],
        "comment": g["comment"], "explain": explain.get(g["id"], ""), "stale": stale_text(marked, "gate", g["id"]),
        "stops": GATE_STOPS[g["kind"]], "test": g["test"], "settings": list(g["settings"]),
        "via": list(g["settings_via_helpers"]), "messages": messages_model(g["messages"]),
        "excerpt": excerpt_model(g["excerpt"]), "depends_on": depends_model(g["depends_on"]), "inner": None,
    }
    if g["id"] == "has_audio":
        step["inner"] = {
            "steps": [{"test": s["test"], "line": s["line"], "messages": messages_model(s["messages"])}
                      for s in gates["has_audio"]["steps"]],
            "messages": messages_model(gates["is_valid_path"]["messages"]),
        }
    return step


def skip_model(data, spec, review):
    explain = {str(e.get("id")): e.get("explain", "") for e in spec.get("skip_check", [])}
    gate_explain = {str(e.get("id")): e.get("explain", "") for e in spec.get("gate", [])}
    recheck_explain = {str(e.get("id")): e.get("explain", "") for e in spec.get("recheck", [])}
    marked = {f.item: f for f in review if f.item}
    skip, gates, rc = data["skip"], data["gates"], data["recheck"]

    ids = [g["id"] for g in gates["gates"]]
    split = ids.index("should_skip_file") if "should_skip_file" in ids else len(ids)
    before, after = gates["gates"][:split], gates["gates"][split + 1:]
    skip_gate = gates["gates"][split] if split < len(ids) else None

    steps = []
    for g in before:
        steps.append(gate_step(g, gates, gate_explain, marked, "gates", spec))
    for c in skip["checks"]:
        if c["header_only"]:
            steps.append({"key": "group-" + c["id"], "kind": "group", "stage": "checks", "ident": c["id"],
                          "title": c["comment"]})
            continue
        steps.append({
            "key": c["id"], "kind": "check", "stage": "checks", "ident": c["id"],
            "title": c["comment"], "line": c["start_line"], "end_line": c["end_line"], "comment": c["comment"],
            "explain": explain.get(c["id"], ""), "stale": stale_text(marked, "check", c["id"]),
            "never_skips": not c["returns_true"], "settings": list(c["settings"]),
            "via": list(c["settings_via_helpers"]), "messages": messages_model(c["messages"]),
            "excerpt": excerpt_model(c["excerpt"]), "depends_on": depends_model(c["depends_on"]),
            "helpers": list(c["helpers"]),
        })
    # What happens to a file that no check stopped: the tail of gen_subtitles_queue.
    queue_gates = [gate_step(g, gates, gate_explain, marked, "queue", spec) for g in after]
    steps.append({
        "key": "queue", "kind": "queue", "stage": "queue", "ident": "queue", "title": "No check fired: the file is queued",
        "line": gates["line"], "explain": "A file that no check stopped is added to the task queue, or a language detection task "
                                          "is queued first when the language is still unknown. Workers take jobs from the queue in priority order.",
        "stale": "", "gates": queue_gates,
    })
    steps.append({
        "key": "recheck", "kind": "recheck", "stage": "recheck", "ident": rc["function"],
        "title": rc["comment"] or "Recheck when the job is dequeued", "line": rc["line"], "end_line": rc["end_line"],
        "comment": rc["comment"], "explain": recheck_explain.get(rc["function"], ""),
        "stale": stale_text(marked, "recheck", rc["function"]), "settings": list(rc["settings"]),
        "via": list(rc["settings_via_helpers"]),
        "call_sites": [{"function": cs["function"], "line": cs["line"], "messages": messages_model(cs["messages"])}
                       for cs in rc["call_sites"]],
        "messages": messages_model(rc["messages"]), "excerpt": excerpt_model(rc["excerpt"]),
        "depends_on": depends_model(rc["depends_on"]),
    })
    stages = [
        {"id": "gates", "title": "Admission gates", "where": "gen_subtitles_queue", "line": gates["line"],
         "text": "Every path, from any source, passes these gates before a skip check looks at it."},
        {"id": "checks", "title": "Skip checks", "where": "should_skip_file", "line": skip["line"],
         "text": (gate_explain.get("should_skip_file") or "The skip checks run in order; the first one that fires skips the file.")},
        {"id": "queue", "title": "Queue", "where": "gen_subtitles_queue", "line": gates["line"],
         "text": "Where a file goes when no check stopped it."},
        {"id": "recheck", "title": "After waiting in the queue", "where": rc["function"], "line": rc["line"],
         "text": "A worker looks once more for an existing subtitle when it takes the job off the queue."},
    ]
    return {"stages": stages, "steps": steps, "skip_gate_line": skip_gate["line"] if skip_gate else skip["line"]}


def sim_model(data, review):
    """What the Simulator tab needs: language and extension data, the settings the modelled steps read with their code
    defaults, and which modelled steps are out of date."""
    names = set()
    for item in data["gates"]["gates"] + data["skip"]["checks"] + [data["recheck"]]:
        names.update(item["settings"], item["settings_via_helpers"])
    # name_subtitle() builds the expected output name from these; checks 4 and the recheck compare it with the folder
    names.update(["SHOW_IN_SUBNAME_SUBGEN", "SHOW_IN_SUBNAME_MODEL", "WHISPER_MODEL", "SUBTITLE_LANGUAGE_NAMING_TYPE", "SUBTITLE_LANGUAGE_NAME",
                  "TRANSCRIBE_OR_TRANSLATE"])
    by_name = {}
    for s in data["settings"]:
        by_name.setdefault(s["name"], s)
    readme = {}
    for row in data["readme"]:
        for n in row["names"]:
            readme.setdefault(n, row)
    settings = []
    for name in sorted(names):
        s = by_name[name]
        d = s["default"]
        boolean = "convert_to_bool" in s["converters"]
        if d["kind"] == "literal":
            default = bool(d["value"]) if boolean else ("" if d["value"] is None else str(d["value"]))
        else:
            default = False if boolean else ""
        if name == "WHISPER_MODEL":
            # DEFAULT_WHISPER_MODEL is 'medium-q8_0' on the CPU backend and 'medium' otherwise; the page models the default one
            m = re.search(r"^DEFAULT_WHISPER_MODEL = .* else '([^']+)'", data["_subgen_source"], re.M)
            default = m.group(1) if m else ""
        settings.append({"name": name, "kind": "bool" if boolean else "text", "default": default,
                         "computed": d["kind"] != "literal", "description": plain_readme(readme[name]["description"]) if name in readme else ""})
    stale = {f.item[1]: "This step of the model may be out of date: the code changed since it was written."
             for f in review if f.item and f.item[0] == "sim"}
    return {"languages": data["languages"], "video_extensions": data["literals"]["video_extensions"],
            "audio_extensions": data["literals"]["audio_extensions"], "subtitle_extensions": data["literals"]["subtitle_extensions"],
            "settings": settings, "stale": stale}


def review_model(review):
    return [{"category": f.category, "name": f.name, "title": f.title, "where": f.where[0] if f.where else "",
             "item": list(f.item)} for f in sorted(review, key=lambda f: (f.sort_key, f.title))]


# --------------------------------------------------------------------------

def read_asset(root, name):
    text = (root / ASSETS / name).read_text(encoding="utf-8")
    return text.replace("\r\n", "\n").rstrip("\n") + "\n"


def model_json(model):
    """JSON safe to put inside a <script> element: no raw <, > or &, nothing outside ASCII."""
    text = json.dumps(model, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def build_model(data, spec, source, review):
    model = dev_model(data, spec, source, review)
    ctx = audience.Context(data, spec)
    model["tabs"] = TABS
    model["user"] = audience.build(ctx, model, spec, [t["id"] for t in TABS if t["audience"] != "dev"])
    return model


def user_findings(data, spec):
    """The audience findings of a build (validate.py reports them; the page uses the same checks)."""
    ctx = audience.Context(data, spec)
    blank = {"sha256": "", "repo_url": "", "ref": "", "published_url": ""}
    audience.build(ctx, dev_model(data, spec, blank, []), spec, [t["id"] for t in TABS if t["audience"] != "dev"])
    return ctx.findings


def dev_model(data, spec, source, review):
    """Everything the page shows in Developer mode."""
    source = dict(source, subgen_text=data["_subgen_source"])
    settings, sections = settings_model(data)
    skip = skip_model(data, spec, review)
    flows_model = flows.resolve(spec, source["subgen_text"], {s["name"] for s in settings})[0]
    faq_model, check_a_file, _ = faq.resolve_all(spec, data, skip, flows_model, {s["name"] for s in settings})
    return {
        "meta": {"sha256": source["sha256"], "repo_url": source["repo_url"], "ref": source["ref"],
                 "published_url": source["published_url"], "subgen_file": extract.SUBGEN,
                 "build_command": BUILD_COMMAND + " --out explorer.html"},
        "settings": settings,
        "sections": sections,
        "skip": skip,
        "review": review_model(review),
        "sim": sim_model(data, review),
        "flows": flows_model,
        "faq": faq_model,
        "check_a_file": check_a_file,
    }


def render_page(data, spec, root, source, review=()):
    """source: {"sha256": hash of subgen.py, "repo_url": ..., "ref": ..., "published_url": ...}."""
    css = "".join(read_asset(root, name) for name in CSS_FILES)
    scripts = "".join(f"/* {name} */\n" + read_asset(root, name) for name in JS_FILES)
    banner = (f"<!-- Generated file. Built by `{BUILD_COMMAND}` from {extract.SUBGEN}, {extract.README}, "
              f"{extract.SPEC} and {ASSETS}/*. Do not edit this file by hand: change the inputs and rebuild. -->")
    model = build_model(data, spec, source, review)
    return "\n".join([
        banner,
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        "<title>Subgen logic explorer</title>",
        "<style>",
        css.rstrip("\n"),
        "</style>",
        "</head>",
        "<body>",
        '<div id="app"><p>This page needs JavaScript to show the explorer.</p></div>',
        f'<script type="application/json" id="model">{model_json(model)}</script>',
        "<script>",
        scripts.rstrip("\n"),
        "</script>",
        "</body>",
        "</html>",
        "",
    ])
