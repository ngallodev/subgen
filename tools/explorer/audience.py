"""End user mode: the plain-language part of the page model.

The page has two audiences, chosen with the switch in its header. Developer mode draws everything in the model.
End user mode draws only model["user"], which this module builds by allow-list: each function below copies the
fields it names and nothing else, so source links, line numbers, code excerpts, function names and fingerprints
cannot reach it. Wording that differs from the developer text is hand-written in spec.toml (`user_title`,
`user_explain`, `fix`, `audience`, the [user] table); nothing here invents prose.

Every string that reaches model["user"] is checked by `code_tokens`. A string that still looks like code (a
snake_case or CamelCase name, a call such as `name()`, a dotted name such as `os.walk`) is left out, a neutral
fallback takes its place, and an `audience` finding asks for plain text. Setting names in plain text must be
settings the code reads. README descriptions are the user documentation itself and are passed through unchecked.
"""

import ast
import re

from . import extract
from . import validate
from .validate import Finding

AUDIENCES = ("both", "user", "dev")
TOKEN = re.compile(r"(?<![\w.])[A-Za-z_]\w*(?:\.\w+)*(?:\(\))?")
SETTING_NAME = re.compile(r"(?<![\w.])[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+(?![\w])")
MODULES = {"os", "sys", "self", "logging", "subprocess", "threading", "asyncio", "pathlib", "shutil", "json", "time"}
LOG_LEVELS = ("info", "warning", "error")
NO_PLAIN_TEXT = "No plain-language description yet. Developer mode shows the technical details."


def symbol_names(source):
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
    return names


def code_tokens(text, symbols, allowed=()):
    """Tokens of `text` that look like code. Plain words that happen to be function names (run, start) pass;
    names with an underscore, CamelCase names from the code, calls and module attributes do not."""
    bad = set()
    for tok in TOKEN.findall(text or ""):
        if tok in allowed:
            continue
        name = tok[:-2] if tok.endswith("()") else tok
        parts = name.split(".")
        if (tok.endswith("()")
                or (len(parts) > 1 and parts[0] in MODULES)
                or any("_" in p and re.search("[a-z]", p) for p in parts)
                or any(p in symbols and re.search(r"[a-z][A-Z]", p) for p in parts)):
            bad.add(tok)
    return sorted(bad)


def log_text(source):
    """What a logging call writes, from its source: a plain string, or an f-string with each value shown as an ellipsis."""
    try:
        node = ast.parse(source, mode="eval").body
    except SyntaxError:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(str(v.value) if isinstance(v, ast.Constant) else "\u2026" for v in node.values)
    return None


class Context:
    """Checks plain text and collects the findings. One per build; the same inputs give the same findings."""

    def __init__(self, data, spec):
        user = spec.get("user") or {}
        self.symbols = symbol_names(data["_subgen_source"])
        self.settings = {s["name"] for s in data["settings"]}
        self.allowed = set(user.get("allowed_terms", []))
        self.findings = []

    def _finding(self, name, title, where, expected, found, why, fix):
        self.findings.append(Finding(
            category="audience", name=name, severity="error", title=title, where=[where], expected=expected, found=found,
            why=why, fix=fix, edit=[extract.SPEC], sort_key=("audience", where, 0), needs_review=True))

    def text(self, where, text, fallback="", check_settings=True):
        """`text` when it reads as plain language, otherwise `fallback` (and a finding)."""
        text = text or ""
        bad = code_tokens(text, self.symbols, self.allowed)
        if bad:
            self._finding(
                "code-in-plain-text", f"End user text names code: {', '.join(bad)}", where,
                "End user text describes behaviour without function names, calls or other code.", ", ".join(bad),
                "End user mode must not show code. The page shows a neutral placeholder instead of this text.",
                [f"Add or reword the end user field (`user_title`, `user_explain`, `user_label`, `fix`) for this item in {extract.SPEC}, "
                 "describing what happens in plain words.",
                 "If the term is something a user types (a host setting, a file name), add it to [user] allowed_terms with a reason in a comment.",
                 "If it cannot be described without code, mark the item `audience = \"dev\"`."])
            return fallback
        if check_settings:
            unknown = sorted({n for n in SETTING_NAME.findall(text) if n not in self.settings and n not in self.allowed})
            if unknown:
                self._finding(
                    "setting-unknown", f"End user text names a setting nobody reads: {', '.join(unknown)}", where,
                    "Every setting named in end user text is an environment variable the code reads.", ", ".join(unknown),
                    "The page links setting names to the Settings tab; this one has no entry there.",
                    [f"Correct the name in {extract.SPEC}.", "If it is not a setting, reword the text."])
        return text

    def audience(self, where, entry):
        value = (entry or {}).get("audience", "both")
        if value not in AUDIENCES:
            self._finding("audience-invalid", f"Unknown audience {value!r}", where, "audience is one of " + ", ".join(AUDIENCES) + ".",
                          repr(value), "The page cannot tell which mode shows this item; it is shown in both.",
                          [f"Use one of {', '.join(AUDIENCES)}."])
            return "both"
        return value


def logs(ctx, messages):
    out = []
    for m in messages or []:
        text = log_text(m["source"])
        if text is None or m.get("level", "info") not in LOG_LEVELS or code_tokens(text, ctx.symbols, ctx.allowed):
            continue
        if not any(x["text"] == text for x in out):
            out.append({"level": m.get("level", "info"), "text": text})
    return out


# --------------------------------------------------------------------------
# per tab

def tabs_user(ctx, spec, tab_ids):
    user = spec.get("user") or {}
    leads = user.get("lead") or {}
    out = {tid: "" for tid in tab_ids}
    for tid, lead in leads.items():
        if tid not in out:
            ctx._finding("lead-unknown", f"End user introduction targets unknown tab {tid}", f"{extract.SPEC} [user.lead] {tid}",
                         "A lead key matches a tab id.", tid,
                         "The introduction has no tab to appear on.", [f"Remove `{tid}` or use a tab id in [user.lead] in {extract.SPEC}."])
        elif lead:
            out[tid] = ctx.text(f"{extract.SPEC} [user.lead] {tid}", lead)
    return out


def overview_user(ctx, spec, ref):
    user = spec.get("user") or {}
    version_template = ctx.text(f"{extract.SPEC} [user] version_note", user.get("version_note", ""))
    return {"intro": ctx.text(f"{extract.SPEC} [user] intro", user.get("intro", "")),
            "version_note": version_template.format(ref=ref)}


def _spec_entries(spec):
    out = {}
    for table, kind in (("skip_check", "check"), ("gate", "gate"), ("recheck", "recheck")):
        for e in spec.get(table, []):
            out[(kind, str(e.get("id")))] = (table, e)
    return out


GENERIC_TITLE = {"check": "Skip check {ident}", "gate": "Admission step", "group": "Group of checks {ident}",
                 "recheck": "Look again before starting", "queue": "The file is queued"}


def _step_user(ctx, s, entries):
    kind = "check" if s["kind"] in ("check", "group") else s["kind"]
    table, e = entries.get((kind, s["ident"]), (None, {}))
    where = f"{extract.SPEC} [[{table or kind}]] id = \"{s['ident']}\""
    if ctx.audience(where, e) == "dev":
        return None
    title = ctx.text(where + " user_title", e.get("user_title") or s["title"], GENERIC_TITLE[s["kind"]].format(ident=s["ident"]))
    step = {"key": s["key"], "kind": s["kind"], "stage": s["stage"], "title": title}
    if s["kind"] == "check":
        step["ident"] = s["ident"]
    if s["kind"] == "group":
        return step
    explain_src = e.get("user_explain") or s.get("explain", "")
    explain = ctx.text(where + (" user_explain" if e.get("user_explain") else " explain"), explain_src)
    names = []
    for n in list(s.get("settings") or []) + list(s.get("via") or []):
        if n not in names:
            names.append(n)
    step.update({
        "explain": explain, "no_plain": bool(explain_src) and not explain,
        "fix": ctx.text(where + " fix", e.get("fix", "")),
        "settings": names, "logs": logs(ctx, s.get("messages")),
        "stale": s.get("stale", ""), "never_skips": bool(s.get("never_skips")),
    })
    if s["kind"] == "queue":
        step["gates"] = [g for g in (_step_user(ctx, g, entries) for g in s.get("gates", [])) if g]
    return step


def skip_user(ctx, skip, spec):
    entries = _spec_entries(spec)
    steps = [st for st in (_step_user(ctx, s, entries) for s in skip["steps"]) if st]
    # a group heading with no visible check under it is dropped
    keep = []
    for i, st in enumerate(steps):
        if st["kind"] == "group" and not (i + 1 < len(steps) and steps[i + 1]["kind"] == "check"):
            continue
        keep.append(st)
    stages = [{"id": st["id"], "title": ctx.text(f"skip stage {st['id']} title", st["title"], st["id"]),
               "text": ctx.text(f"skip stage {st['id']} text", st["text"])} for st in skip["stages"]]
    return {"stages": stages, "steps": keep}


def settings_user(settings, sections, skip_steps, spec):
    visible = [s["key"] for s in skip_steps if s["kind"] != "group"]
    gate_keys = validate.gate_route_keys(spec)
    out = []
    for s in settings:
        affects = []
        for u in s["uses"]:
            for c in u["chain"]:  # a use inside a helper the step calls affects that step too
                key = c["id"] if c["kind"] == "check" else "recheck" if c["kind"] == "recheck" else "gate-" + gate_keys.get(c["id"], c["id"])
                if key in visible and key not in affects:
                    affects.append(key)
        affects.sort(key=visible.index)
        out.append({"name": s["name"], "legacy": list(s["legacy"]), "default": s["plain_default"], "type": s["plain_type"],
                    "section": s["section"], "description": s["description"], "affects": affects})
    return {"settings": out, "sections": list(sections)}


GENERIC_NODE = {"event": "Start", "decision": "Decision", "action": "Step", "stop": "Stops here", "queue": "Queue"}


def node_label(node, symbols, allowed):
    """The end user label of a flow node; flows.py lays the diagram out with it. A label that names code falls back to
    the kind of step (flows_user reports it)."""
    text = node.get("user_label") or node.get("label", "")
    return GENERIC_NODE.get(node.get("kind"), "Step") if code_tokens(text, symbols, allowed) else text


def flows_user(ctx, flows_model, spec):
    """Flows end users see: plain labels, explanations, settings and the shared geometry. No symbol, line or excerpt.
    A flow marked audience = "dev" is left out whole; nodes are never hidden one by one."""
    spec_flows = {f.get("id"): f for f in spec.get("flow", [])}
    out = []
    for f in flows_model:
        sf = spec_flows.get(f["id"], {})
        where = f"{extract.SPEC} [[flow]] id = \"{f['id']}\""
        if ctx.audience(where, sf) == "dev":
            continue
        snodes = {n.get("id"): n for n in sf.get("node", [])}
        nodes = []
        for n in f["nodes"]:
            sn = snodes.get(n["id"], {})
            nw = f"{extract.SPEC} flow \"{f['id']}\" node \"{n['id']}\""
            if "audience" in sn:
                ctx._finding("node-audience", f"Flow node {f['id']}:{n['id']} sets audience", nw,
                             "audience is set on a whole flow, not on one node.", repr(sn["audience"]),
                             "Hiding one node would leave a hole in the diagram and break its edges; the node is shown.",
                             ["Remove `audience` from the node and give it plain `user_label` / `user_explain` text, "
                              "or mark the whole flow audience = \"dev\"."])
            ctx.text(nw + (" user_label" if sn.get("user_label") else " label"), sn.get("user_label") or n["label"])
            explain_src = sn.get("user_explain") or n["explain"]
            explain = ctx.text(nw + (" user_explain" if sn.get("user_explain") else " explain"), explain_src)
            nodes.append({"id": n["id"], "kind": n["kind"], "x": n["x"], "y": n["y"], "w": n["w"], "h": n["h"],
                          "label": n["user_label"], "lines": n["user_lines"], "explain": explain,
                          "no_plain": bool(explain_src) and not explain, "settings": list(n["settings"]), "stale": n["stale"]})
        sedges = {(e.get("from"), e.get("to")): e for e in sf.get("edge", [])}
        edges = []
        for e in f["edges"]:
            se = sedges.get((e["from"], e["to"]), {})
            edges.append({"from": e["from"], "to": e["to"], "points": e["points"], "lx": e["lx"], "ly": e["ly"], "anchor": e["anchor"],
                          "label": ctx.text(f"{where} edge {e['from']} -> {e['to']} label", se.get("user_label") or e["label"])})
        sscen = {sc.get("id"): sc for sc in sf.get("scenario", [])}
        scenarios = [{"id": sc["id"], "path": list(sc["path"]),
                      "label": ctx.text(f"{where} scenario \"{sc['id']}\" label", sscen.get(sc["id"], {}).get("user_label") or sc["label"],
                                        "Path " + str(i + 1))}
                     for i, sc in enumerate(f["scenarios"])]
        out.append({"id": f["id"], "width": f["width"], "height": f["height"],
                    "title": ctx.text(where + " title", sf.get("user_title") or f["title"], "Flow " + str(len(out) + 1)),
                    "intro": ctx.text(where + (" user_intro" if sf.get("user_intro") else " intro"), sf.get("user_intro") or f["intro"]),
                    "nodes": nodes, "edges": edges, "scenarios": scenarios})
    return out


def faq_user(ctx, faq_model, spec, user_skip_keys, user_flow_ids):
    entries = {e.get("id"): e for e in spec.get("faq", [])}
    out = []
    for item in faq_model:
        source = entries.get(item["id"], {})
        where = f'{extract.SPEC} [[faq]] id = "{item["id"]}"'
        if ctx.audience(where, source) == "dev":
            continue
        question_src = source.get("user_question") or item["question"]
        question = ctx.text(where + " user_question", question_src, "Question pending plain-language review.")
        answer_src = source.get("user_answer") or item["answer"]
        answer = [ctx.text(f"{where} user_answer paragraph {i + 1}", p,
                           "No plain-language answer has been written for this yet. Developer mode has the technical one.")
                  for i, p in enumerate(answer_src)]
        settings = [ctx.text(f"{where} setting {name}", name) for name in item["settings"]]
        steps = [key for key in item["steps"] if key in user_skip_keys]
        flows = [key for key in item["flows"] if key.partition(":")[0] in user_flow_ids]
        stale = ctx.text(where + " stale", item.get("stale", ""))
        entry = {"id": item["id"], "question": question, "answer": answer, "settings": settings,
                 "steps": steps, "flows": flows, "stale": stale}
        if item.get("unanchored"):
            unanchored = ctx.text(where + " unanchored", item["unanchored"])
            if unanchored:
                entry["unanchored"] = unanchored
        out.append(entry)
    return out


def check_a_file_user(ctx, caf):
    if not caf:
        return None
    out = dict(caf)
    for key in ("intro", "requires", "key_intro", "response_intro", "errors_intro", "ui_note"):
        out[key] = ctx.text(f"{extract.SPEC} [check_a_file] {key}", caf.get(key, ""))
    out["key_steps"] = [ctx.text(f"{extract.SPEC} [check_a_file] key_steps paragraph {i + 1}", p)
                        for i, p in enumerate(caf.get("key_steps", []))]
    out["fields"] = [{"name": f["name"], "text": ctx.text(f"{extract.SPEC} [[check_a_file.field]] {f['name']}", f["text"])}
                     for f in caf.get("fields", [])]
    out["errors"] = [{"code": e["code"], "text": ctx.text(f"{extract.SPEC} [[check_a_file.status]] {e['code']}", e["text"])}
                     for e in caf.get("errors", [])]
    return out


def build(ctx, model, spec, tab_ids):
    """model is the developer model render.py built; returns model["user"]."""
    skip = skip_user(ctx, model["skip"], spec)
    flows = flows_user(ctx, model["flows"], spec)
    user_skip_keys = {s["key"] for s in skip["steps"] if s["kind"] != "group"}
    return {
        "lead": tabs_user(ctx, spec, tab_ids),
        "overview": overview_user(ctx, spec, model["meta"]["ref"]),
        "skip": skip,
        "settings": settings_user(model["settings"], model["sections"], skip["steps"], spec),
        "flows": flows,
        "faq": faq_user(ctx, model["faq"], spec, user_skip_keys, {f["id"] for f in flows}),
        "check_a_file": check_a_file_user(ctx, model["check_a_file"]),
    }
