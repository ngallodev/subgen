"""The "Check a real file" and FAQ tabs: hand-written text whose links into the code are validated.

An FAQ entry names the settings, skip steps, flow nodes and functions it talks about. The build checks each one:
a setting must be read by the code, a step must be a step of the Skip rules tab, a flow node must exist, and a
`[[faq.ref]]` (symbol plus a `match` fragment that occurs exactly once in that symbol's source) gives the line the
page links to. A broken link is a needs-review finding; the entry is shown with a "may be out of date" note.
"""
import json

from . import extract
from .flows import _finding, find_match, index_symbols

EXCERPT = 4


def _entry_where(fid, extra=""):
    return [f"{extract.SPEC} [[faq]] id = \"{fid}\"" + extra]


def resolve_faq(spec, source, setting_names, step_keys, flow_nodes):
    """(faq entries, findings). flow_nodes is the set of "flow:node" ids and "flow" ids that exist."""
    lines = source.splitlines()
    symbols = index_symbols(source)
    findings, out, seen = [], [], set()
    for e in spec.get("faq", []):
        fid = e["id"]
        item = ("faq", fid)
        stale = ""
        if fid in seen:
            findings.append(_finding("faq-structure", f"Two FAQ entries have id {fid}", _entry_where(fid), "Entry ids are unique.",
                                     "duplicate id", "Links to the entry would be ambiguous.", ["Rename one of them."], f"{fid}:dup",
                                     category="faq", item=item))
        seen.add(fid)
        for name in e.get("settings", []):
            if name not in setting_names:
                findings.append(_finding(
                    "faq-setting-unknown", f"FAQ {fid} names a setting nobody reads: {name}", _entry_where(fid),
                    "Every name in `settings` is an environment variable the code reads.", name,
                    "The entry would link to a setting that is not on the Settings tab.",
                    [f"Correct the name in {extract.SPEC}, or remove it if the setting was removed."], f"{fid}:setting:{name}",
                    category="faq", item=item))
                stale = "A setting this answer names was not found in the code."
        for key in e.get("steps", []):
            if key not in step_keys:
                findings.append(_finding(
                    "faq-step-unknown", f"FAQ {fid} links to a skip step that does not exist: {key}", _entry_where(fid),
                    "Every id in `steps` is a skip check id (1, 3a, ...), `gate-<key>` (the key of the [[gate]] entry), `queue` or `recheck`.", key,
                    "The entry would link to a step missing from the Skip rules tab.",
                    [f"Use an id from the Skip rules tab in {extract.SPEC}, or remove the link."], f"{fid}:step:{key}",
                    category="faq", item=item))
                stale = "A skip step this answer links to was not found."
        for key in e.get("flows", []):
            if key not in flow_nodes:
                findings.append(_finding(
                    "faq-flow-unknown", f"FAQ {fid} links to a flow or node that does not exist: {key}", _entry_where(fid),
                    "Every entry of `flows` is a flow id or `flow:node`.", key, "The link would lead nowhere.",
                    [f"Fix the id in {extract.SPEC}, or remove the link."], f"{fid}:flow:{key}", category="faq", item=item))
                stale = "A flow this answer links to was not found."
        refs = []
        for r in e.get("ref", []):
            where = _entry_where(fid, f" (symbol = \"{r.get('symbol')}\")")
            sym = symbols.get(r.get("symbol", ""))
            if sym is None:
                findings.append(_finding(
                    "faq-symbol-missing", f"FAQ {fid}: {r.get('symbol')} is not defined in {extract.SUBGEN}", where,
                    f"A function {r.get('symbol')} (or Class.method) in {extract.SUBGEN}.", "not found",
                    "The answer cannot link to the code it describes, and the text may describe code that moved.",
                    [f"If {r.get('symbol')} was renamed or moved, update `symbol` and check `match` in {extract.SPEC}; then re-read the answer.",
                     "If the behaviour was removed, remove the reference and fix the text. Do not change subgen.py."],
                    f"{fid}:symbol:{r.get('symbol')}", category="faq", item=item))
                stale = "The code this answer describes was not found."
                continue
            count, line = find_match(lines, sym, r.get("match", ""))
            if count != 1:
                findings.append(_finding(
                    "faq-match-missing" if count == 0 else "faq-match-ambiguous",
                    f"FAQ {fid}: match {'is not in' if count == 0 else 'occurs ' + str(count) + ' times in'} {r['symbol']}",
                    where + [f"{extract.SUBGEN}:{sym['start']} ({r['symbol']})"],
                    f"`match` occurs exactly once in the source of {r['symbol']} (whitespace is ignored).",
                    f"{count} occurrence(s) of: {r.get('match')}", "The link to the line needs exactly one match.",
                    ["Read the current " + r["symbol"] + f" in {extract.SUBGEN}, pick a short distinctive fragment of the line the answer is about, "
                     "and re-read the answer: it may no longer be true.", "If the behaviour was removed, remove the reference and fix the text."],
                    f"{fid}:match:{r['symbol']}:{r.get('match')}", category="faq", item=item,
                    excerpt="\n".join(lines[sym["start"] - 1:min(sym["end"], sym["start"] + 25)])))
                stale = "The line this answer points at was not found."
                line = sym["start"]
            refs.append({"label": r.get("label", r["symbol"]), "symbol": r["symbol"], "line": line})
        if not refs and not e.get("unanchored"):
            findings.append(_finding(
                "faq-no-anchor", f"FAQ {fid} has no link into the code", _entry_where(fid),
                "At least one [[faq.ref]], or `unanchored` with the reason there is no code to link to.", "neither",
                "An answer about behaviour should point at the code that does it.",
                [f"Add a [[faq.ref]] with a symbol and match in {extract.SPEC}."], f"{fid}:anchor", category="faq", item=item))
        out.append({"id": fid, "question": e["question"], "answer": list(e.get("answer", [])), "settings": list(e.get("settings", [])),
                    "steps": list(e.get("steps", [])), "flows": list(e.get("flows", [])), "refs": refs, "stale": stale,
                    "unanchored": e.get("unanchored", "")})
    return out, findings


def _keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v)


def resolve_check_a_file(spec):
    """(model, findings). The example response must be valid JSON and show every field the text explains."""
    c = spec.get("check_a_file")
    if not c:
        return None, [_finding("check-a-file-missing", "The spec has no [check_a_file] block", [extract.SPEC], "A [check_a_file] table.", "absent",
                               "The Check a real file tab would be empty.", [f"Add the block to {extract.SPEC}."], "missing",
                               category="check-a-file", review=False)]
    findings = []
    where = [f"{extract.SPEC} [check_a_file] response"]
    try:
        example = json.loads(c.get("response", ""))
    except ValueError as err:
        findings.append(_finding("check-a-file-example-invalid", "The example /explain response is not valid JSON", where,
                                 "A JSON document.", str(err), "The annotated example is the contract users read.",
                                 ["Fix the JSON in the `response` string."], "example", category="check-a-file", item=("check-a-file", "response")))
        example = {}
    present = set(_keys(example))
    for f in c.get("field", []):
        if example and f["name"] not in present:
            findings.append(_finding(
                "check-a-file-field-missing", f"The example response does not show the field {f['name']} that the text explains", where,
                f"`{f['name']}` appears as a key in the example.", "no such key",
                "The explanation would describe a field the reader cannot see.",
                ["Add the field to the example, or remove its explanation, after reading the response shape in the add-skip-explanation design."],
                f"field:{f['name']}", category="check-a-file", item=("check-a-file", f["name"])))
    model = {k: c.get(k, "") for k in ("title", "intro", "requires", "key_intro", "curl", "powershell", "response", "response_intro", "ui_note", "errors_intro")}
    model["key_steps"] = list(c.get("key_steps", []))
    model["fields"] = [{"name": f["name"], "text": f["text"]} for f in c.get("field", [])]
    model["errors"] = [{"code": s["code"], "text": s["text"]} for s in c.get("status", [])]
    model["key_command"] = c.get("key_command", "")
    model["compose"] = c.get("compose", "")
    return model, findings


def step_keys(skip):
    """The keys of the steps on the Skip rules tab (what `steps` entries and #/skip-rules/<key> links use)."""
    return {s["key"] for s in skip["steps"] if s["kind"] != "group"}


def resolve_all(spec, data, skip, flows_model, setting_names):
    """(faq, check_a_file, findings) for both tabs."""
    nodes = set()
    for f in flows_model:
        nodes.add(f["id"])
        nodes.update(f"{f['id']}:{n['id']}" for n in f["nodes"])
    faq, findings = resolve_faq(spec, data["_subgen_source"], setting_names, step_keys(skip), nodes)
    caf, more = resolve_check_a_file(spec)
    return faq, caf, findings + more
