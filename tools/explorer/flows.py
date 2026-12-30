"""Flow diagrams: anchor every node to code in subgen.py, check the edges and scenarios, lay the grid out as SVG geometry.

A node names a `symbol` (a function, or Class.method) and a `match` string that must occur exactly once in that
symbol's source after whitespace is normalized. The line of the match is the node's source link; line numbers are
never written in the spec. An edge with `calls = true` says "the symbol of `from` calls the symbol of `to`" and is
checked against the AST. A scenario is a list of node ids that must follow edges.

Everything that can go wrong is returned as findings; the geometry is plain integers so the output is deterministic.
"""

import ast
import re

from . import audience, extract
from .validate import Finding

NODE_W, GAP_X, GAP_Y, PAD = 184, 56, 48, 24
COL_PITCH = NODE_W + GAP_X
LINE_H, WRAP_PX = 17, 160
KINDS = ("event", "decision", "action", "stop", "queue")
EXCERPT_BEFORE, EXCERPT_AFTER = 3, 9


# --------------------------------------------------------------------------
# symbols and anchors

def index_symbols(source):
    """{"name" or "Class.method": {"node", "start", "end", "name"}} for the functions of one module."""
    tree = ast.parse(source)
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = {"node": node, "start": node.lineno, "end": node.end_lineno, "name": node.name}
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out[f"{node.name}.{sub.name}"] = {"node": sub, "start": sub.lineno, "end": sub.end_lineno, "name": sub.name}
    return out


def normalized(lines, start, end):
    """(text, line numbers): the source lines with every run of whitespace collapsed to one space, and the
    source line of each character of the result."""
    chars, numbers = [], []
    pending_space = False
    for lineno in range(start, end + 1):
        for ch in lines[lineno - 1] + "\n":
            if ch.isspace():
                pending_space = True
                continue
            if pending_space and chars:
                chars.append(" ")
                numbers.append(lineno)
            pending_space = False
            chars.append(ch)
            numbers.append(lineno)
    return "".join(chars), numbers


def norm_text(text):
    return re.sub(r"\s+", " ", text).strip()


def find_match(lines, sym, match):
    """(count, first line) of `match` in the symbol's source."""
    text, numbers = normalized(lines, sym["start"], sym["end"])
    needle = norm_text(match)
    count, first, pos = 0, 0, text.find(needle)
    while pos >= 0 and needle:
        count += 1
        if count == 1:
            first = numbers[pos]
        pos = text.find(needle, pos + 1)
    return count, first


def calls_symbol(sym, callee_name):
    for n in ast.walk(sym["node"]):
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
            if name == callee_name:
                return True
    return False


def text_width(text):
    """Rough pixel width of 13px sans text: capitals, digits and underscores are wider than lowercase."""
    return sum(8.6 if (c.isupper() or c in "_@%") else 5.0 if c in " .,:;'|!ilj()" else 7.0 for c in text)


def wrap_label(label, limit):
    """Lines of at most `limit` estimated pixels. A word wider than that is split after . or _."""
    words = []
    for word in label.split():
        if text_width(word) <= limit:
            words.append(word)
            continue
        chunk = ""
        for part in re.findall(r"[^._]*[._]|[^._]+$", word):
            if chunk and text_width(chunk + part) > limit:
                words.append(chunk)
                chunk = ""
            chunk += part
        words.append(chunk)
    lines, cur = [], ""
    for word in words:
        if cur and text_width(cur + " " + word) > limit:
            lines.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    if cur:
        lines.append(cur)
    return lines


# --------------------------------------------------------------------------
# layout

def node_height(node, lines):
    base = 20 + LINE_H * len(lines)
    if node["kind"] == "decision":
        base += 12
    return max(48, base + (base % 2))


def layout(flow, nodes_by_id):
    """Fills x, y, w, h, lines and user_lines on each node and returns (width, height). Row heights follow the tallest node.
    One geometry serves both audiences: a box is as tall as the longer of its developer and end user labels."""
    rows = {}
    for n in flow["node"]:
        limit = WRAP_PX - (20 if n["kind"] == "decision" else 0)
        n["lines"] = wrap_label(n["label"], limit)
        n["user_lines"] = wrap_label(n["user_label"], limit)
        n["w"] = NODE_W
        n["h"] = node_height(n, max(n["lines"], n["user_lines"], key=len))
        rows.setdefault(n["row"], []).append(n)
    y, row_cy, row_h = PAD, {}, {}
    for r in sorted(rows):
        row_h[r] = max(n["h"] for n in rows[r])
        row_cy[r] = y + row_h[r] // 2
        y += row_h[r] + GAP_Y
    for n in flow["node"]:
        n["x"] = PAD + n["col"] * COL_PITCH
        n["cy"] = row_cy[n["row"]]
        n["y"] = n["cy"] - n["h"] // 2
    cols = max(n["col"] for n in flow["node"]) + 1
    return PAD * 2 + cols * COL_PITCH - GAP_X, y - GAP_Y + PAD, sorted(rows), row_cy, row_h


def route(a, b, flow_rows, row_h, row_cy):
    """Orthogonal points from node a to node b, or None if the grid positions cannot be joined cleanly."""
    ax, ay = a["x"] + a["w"] // 2, a["cy"]
    bx, by = b["x"] + b["w"] // 2, b["cy"]
    if a["row"] == b["row"]:
        if a["col"] < b["col"]:
            return [(a["x"] + a["w"], ay), (b["x"], by)]
        return [(a["x"], ay), (b["x"] + b["w"], by)]
    if b["row"] < a["row"]:
        return None
    start = (ax, a["y"] + a["h"])
    end = (bx, b["y"])
    if a["col"] == b["col"]:
        return [start, end]
    # down into the gap under a's row, across, then down onto b
    nxt = min(r for r in flow_rows if r > a["row"])
    mid = row_cy[nxt] - row_h[nxt] // 2 - GAP_Y // 2
    return [start, (ax, mid), (bx, mid), end]


def crosses(points, nodes, ignore):
    """A node (other than the two ends) that the polyline passes through."""
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        lo_x, hi_x, lo_y, hi_y = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
        for n in nodes:
            if n["id"] in ignore:
                continue
            if lo_x < n["x"] + n["w"] and hi_x > n["x"] and lo_y < n["y"] + n["h"] and hi_y > n["y"]:
                return n
    return None


def label_pos(points):
    if len(points) == 4:  # label the run across, next to the turn onto the target, so edges leaving one box stay apart
        (_, _), (x2, y2), (x3, y3), _ = points
        going_right = x3 > x2
        return x3 + (-10 if going_right else 10), y2 - 6, "end" if going_right else "start"
    (x1, y1), (x2, y2) = points[0], points[1]
    if x1 == x2:
        return x1 + 6, y1 + (y2 - y1) // 2 + 4, "start"
    return (x1 + x2) // 2, y1 - 6, "middle"


# --------------------------------------------------------------------------

def _finding(name, title, where, expected, found, why, fix, sort, item=None, review=True, category="code-link", excerpt=""):
    return Finding(
        category=category, name=name, severity="error", title=title, where=where, expected=expected, found=found,
        why=why, fix=fix, excerpt=excerpt, edit=[extract.SPEC], sort_key=(category, sort, 0),
        needs_review=review, item=item or ())


def resolve(spec, source, setting_names):
    """(flows, findings). flows is the render model; a node whose anchor is broken is flagged `stale`."""
    lines = source.splitlines()
    symbols = index_symbols(source)
    names_in_code = audience.symbol_names(source)
    allowed = set((spec.get("user") or {}).get("allowed_terms", []))
    findings, out = [], []
    names = sorted(symbols)
    for flow in spec.get("flow", []):
        fid = flow["id"]
        nodes = {}
        for n in flow.get("node", []):
            n.setdefault("settings", [])
            n.setdefault("explain", "")
            n["user_label"] = audience.node_label(n, names_in_code, allowed)
            if n["id"] in nodes:
                findings.append(_finding(
                    "flow-structure", f"Flow {fid} has two nodes with id {n['id']}", [f"{extract.SPEC} [[flow.node]] id = \"{n['id']}\""],
                    "Node ids are unique within a flow.", "duplicate id", "Edges and scenarios would be ambiguous.",
                    ["Rename one of the nodes."], f"{fid}:{n['id']}:dup", review=True, category="flows"))
            if n.get("kind") not in KINDS:
                findings.append(_finding(
                    "flow-structure", f"Node {fid}:{n['id']} has kind {n.get('kind')!r}", [f"{extract.SPEC} [[flow.node]] id = \"{n['id']}\""],
                    "kind is one of " + ", ".join(KINDS) + ".", str(n.get("kind")), "The renderer draws each kind differently.",
                    ["Use one of the listed kinds."], f"{fid}:{n['id']}:kind", review=True, category="flows"))
                n["kind"] = "action"
            nodes[n["id"]] = n
        stale = {}  # node id -> reason

        for n in flow.get("node", []):
            nid = f"{fid}:{n['id']}"
            item = ("flow", nid)
            where = [f"{extract.SPEC} flow \"{fid}\" node \"{n['id']}\" (symbol = \"{n.get('symbol')}\")"]
            sym = symbols.get(n.get("symbol", ""))
            n["line"] = n["end_line"] = n["symbol_line"] = 0
            n["excerpt"] = None
            if sym is None:
                simple = str(n.get("symbol", "")).split(".")[-1]
                near = [s for s in names if simple and simple.lower() in s.lower()][:5]
                findings.append(_finding(
                    "flow-symbol-missing", f"Flow node {nid}: {n.get('symbol')} is not defined in {extract.SUBGEN}", where,
                    f"A function {n.get('symbol')} (or Class.method) in {extract.SUBGEN}.", "not found." + (f" Close matches: {', '.join(near)}." if near else ""),
                    "The node cannot link to code, and the explanation beside it may describe code that moved.",
                    [f"If {n.get('symbol')} was renamed or moved, update `symbol` (and check `match`) for this node in {extract.SPEC}.",
                     "If the step was removed from the code, remove the node, its edges and any scenario that uses it. Do not change subgen.py."],
                    f"{nid}:symbol", item=item))
                stale[n["id"]] = "The code this step describes was not found."
                continue
            n["symbol_line"] = sym["start"]
            count, line = find_match(lines, sym, n.get("match", ""))
            if count != 1:
                findings.append(_finding(
                    "flow-match-missing" if count == 0 else "flow-match-ambiguous",
                    f"Flow node {nid}: match {'is not in' if count == 0 else 'occurs ' + str(count) + ' times in'} {n['symbol']}",
                    where + [f"{extract.SUBGEN}:{sym['start']} ({n['symbol']})"],
                    f"`match` occurs exactly once in the source of {n['symbol']} (whitespace is ignored).",
                    f"{count} occurrence(s) of: {n.get('match')}",
                    "The node's source link and excerpt come from the match; without exactly one the step can't be tied to a line.",
                    ["Read the current " + n["symbol"] + f" in {extract.SUBGEN} and pick a short, distinctive fragment of the line this step describes "
                     "(it may be part of a line). Update the node's explanation if the behaviour changed.",
                     "If the step no longer exists, remove the node, its edges and any scenario that uses it."],
                    f"{nid}:match", item=item, excerpt="\n".join(lines[sym["start"] - 1:min(sym["end"], sym["start"] + 25)])))
                stale[n["id"]] = "The line this step points at was not found."
                n["line"] = sym["start"]
            else:
                n["line"] = line
            start = max(sym["start"], n["line"] - EXCERPT_BEFORE)
            end = min(sym["end"], n["line"] + EXCERPT_AFTER)
            n["excerpt"] = {"start": start, "text": "\n".join(lines[start - 1:end])}
            for name in n["settings"]:
                if name not in setting_names:
                    findings.append(Finding(
                        category="settings", name="flow-setting-unknown", severity="error",
                        title=f"Flow node {nid} names a setting nobody reads: {name}", where=where,
                        expected="Every name in `settings` is an environment variable the code reads.", found=name,
                        why="The node would link to a setting that is not on the Settings tab.",
                        fix=[f"Correct the name in {extract.SPEC}, or remove it if the setting was removed."], edit=[extract.SPEC],
                        sort_key=("settings", f"{nid}:{name}", 0), needs_review=True, item=item))

        edges, adj = [], {}
        for e in flow.get("edge", []):
            a, b = nodes.get(e.get("from")), nodes.get(e.get("to"))
            where = [f"{extract.SPEC} flow \"{fid}\" edge {e.get('from')} -> {e.get('to')}"]
            if a is None or b is None:
                findings.append(_finding(
                    "flow-structure", f"Flow {fid}: edge {e.get('from')} -> {e.get('to')} names a node that does not exist", where,
                    "Both ends of an edge are node ids of the flow.", "unknown node id", "The edge cannot be drawn.",
                    ["Fix the id or remove the edge."], f"{fid}:edge:{e.get('from')}:{e.get('to')}", review=True, category="flows"))
                continue
            adj.setdefault(a["id"], set()).add(b["id"])
            edges.append({"from": a["id"], "to": b["id"], "label": e.get("label", ""), "calls": bool(e.get("calls"))})
            if e.get("calls"):
                callee = symbols.get(b.get("symbol", ""))
                caller = symbols.get(a.get("symbol", ""))
                if callee and caller and not calls_symbol(caller, callee["name"]):
                    findings.append(_finding(
                        "flow-call-missing", f"Flow {fid}: {a['symbol']} no longer calls {b['symbol']}", where,
                        f"The code of {a['symbol']} contains a call to {callee['name']}(...).", "no such call",
                        "A call edge documents which function hands over to which; this one is not true any more.",
                        [f"Read {a['symbol']} in {extract.SUBGEN} and see what it calls now. Update the edge's target or set `calls = false` "
                         "if the nodes are only sequential.", "Update the node explanations if the hand-over changed."],
                        f"{fid}:edge:{a['id']}:{b['id']}", item=("flow", f"{fid}:{a['id']}")))
                    stale[a["id"]] = f"{a['symbol']} no longer calls {b['symbol']}."
        scenarios = []
        for sc in flow.get("scenario", []):
            path = sc.get("path", [])
            bad = None
            for u, v in zip(path, path[1:]):
                if v not in adj.get(u, ()):
                    bad = (u, v)
                    break
            unknown = [p for p in path if p not in nodes]
            if unknown or bad:
                findings.append(_finding(
                    "flow-scenario-broken", f"Flow {fid}: scenario {sc.get('id')} is not a connected path",
                    [f"{extract.SPEC} flow \"{fid}\" scenario \"{sc.get('id')}\""],
                    "Each consecutive pair of nodes in `path` is joined by an edge, in that direction.",
                    ("unknown node " + ", ".join(unknown)) if unknown else f"no edge {bad[0]} -> {bad[1]}",
                    "The scenario button would highlight a path that does not exist.",
                    ["Fix the path or add the missing edge."], f"{fid}:scenario:{sc.get('id')}", review=True, category="flows"))
                continue
            scenarios.append({"id": sc["id"], "label": sc.get("label", sc["id"]), "path": list(path)})

        width, height, rows, row_cy, row_h = layout(flow, nodes)
        for e in edges:
            a, b = nodes[e["from"]], nodes[e["to"]]
            pts = route(a, b, rows, row_h, row_cy)
            if pts is None:
                findings.append(_finding(
                    "flow-layout", f"Flow {fid}: edge {a['id']} -> {b['id']} goes upward", [f"{extract.SPEC} flow \"{fid}\""],
                    "Edges run down the grid or across a row.", f"{a['id']} is at row {a['row']}, {b['id']} at row {b['row']}",
                    "Upward edges are not drawn.", ["Move the nodes or remove the edge."], f"{fid}:layout:{a['id']}:{b['id']}",
                    review=True, category="flows"))
                pts = [(a["x"], a["cy"]), (b["x"], b["cy"])]
            else:
                hit = crosses(pts, flow["node"], {a["id"], b["id"]})
                if hit:
                    findings.append(_finding(
                        "flow-layout", f"Flow {fid}: edge {a['id']} -> {b['id']} runs through node {hit['id']}", [f"{extract.SPEC} flow \"{fid}\""],
                        "Edges do not cross nodes.", f"{hit['id']} is in the way", "The diagram would be misleading.",
                        ["Move a node to another column or row."], f"{fid}:layout:{a['id']}:{b['id']}", review=True, category="flows"))
            e["points"] = [list(p) for p in pts]
            lx, ly, anchor = label_pos(pts)
            e["lx"], e["ly"], e["anchor"] = lx, ly, anchor

        out.append({
            "id": fid, "title": flow.get("title", fid), "intro": flow.get("intro", ""), "width": width, "height": height,
            "nodes": [{
                "id": n["id"], "label": n["label"], "kind": n["kind"], "lines": n["lines"],
                "user_label": n["user_label"], "user_lines": n["user_lines"], "x": n["x"], "y": n["y"], "w": n["w"], "h": n["h"],
                "symbol": n.get("symbol", ""), "line": n["line"], "symbol_line": n["symbol_line"], "explain": n["explain"],
                "settings": n["settings"], "excerpt": n["excerpt"], "stale": stale.get(n["id"], ""),
            } for n in flow["node"]],
            "edges": edges, "scenarios": scenarios,
        })
    return out, findings
