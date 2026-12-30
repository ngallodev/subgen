"""Read subgen.py, launcher.py, entrypoint.sh and README.md into plain data.

Standard library only. Nothing here knows what a "correct" value is; comparing
against the README or the spec happens in validate.py.
"""

import ast
import difflib
import hashlib
import json
import re
import textwrap
from pathlib import Path

import tomllib

SUBGEN = "subgen.py"
LAUNCHER = "launcher.py"
ENTRYPOINT = "entrypoint.sh"
README = "README.md"
SPEC = "docs/explorer/spec.toml"
LANGUAGE_CODE = "language_code.py"
CHECKS_JS = "docs/explorer/assets/checks.js"

README_SECTION = "Configuration (Environment Variables)"

# Calls that convert an env value; recorded as the setting's converter.
CONVERT_CALLS = {"convert_to_bool", "int", "float", "str", "bool", "LanguageCode.from_string", "ast.literal_eval"}
# Methods that post-process an env value.
CONVERT_METHODS = {"strip", "lstrip", "rstrip", "lower", "upper", "split"}

SKIP_COMMENT = re.compile(r"^(\s*)#\s*(\d+[a-z]?)\.\s*(.*)$")


# --------------------------------------------------------------------------
# helpers

def _dotted(node):
    """'os.getenv' for Attribute/Name chains, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _src(source, node):
    text = ast.get_source_segment(source, node) or ""
    return " ".join(text.split())


COMPOUND = (ast.If, ast.While, ast.For, ast.AsyncFor, ast.With, ast.AsyncWith, ast.Try, ast.FunctionDef,
            ast.AsyncFunctionDef, ast.ClassDef)


def excerpt(lines, start, end):
    """Source lines start..end (1-based, inclusive) with the common indentation removed: {start, text}."""
    return {"start": start, "text": textwrap.dedent("\n".join(lines[start - 1:end]))}


def _stmt_of(parents, node):
    cur = node
    while cur is not None and not isinstance(cur, ast.stmt):
        cur = parents.get(id(cur))
    return cur


def stmt_excerpt(lines, stmt):
    """The statement's own source. For a compound statement (if, for, with ...) only its header, since the
    body is other statements: for `if a and b:` that is the whole condition, however many lines it spans."""
    end = stmt.end_lineno
    if isinstance(stmt, COMPOUND) and getattr(stmt, "body", None):
        end = stmt.body[0].lineno - 1
        while end > stmt.lineno and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
            end -= 1
    return dict(excerpt(lines, stmt.lineno, end), end=end)


def _parent_map(tree):
    """{id(child): parent} for every node under tree. Keep `tree` alive while the map is in use."""
    return {id(child): parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def _parent_of(parents, node):
    return parents.get(id(node))


def _enclosing_function(parents, node):
    cur = _parent_of(parents, node)
    while cur is not None:
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return cur.name
        cur = _parent_of(parents, cur)
    return None


def _const_str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _default_of(source, node):
    """A default expression as {'kind': literal|computed|none, ...}."""
    if node is None:
        return {"kind": "none"}
    if isinstance(node, ast.Constant):
        return {"kind": "literal", "value": node.value}
    return {"kind": "computed", "source": _src(source, node)}


def _canon(node):
    """Version-independent structural form of an AST node.

    ast.dump() output differs between Python releases (3.13 omits empty
    fields, for example), which would change fingerprints between the 3.11 and
    3.12 CI jobs. This walks _fields itself and drops None and empty lists, so
    the fingerprint depends only on the code's structure.
    """
    if isinstance(node, ast.AST):
        out = [type(node).__name__]
        for field in node._fields:
            value = getattr(node, field, None)
            if value is None or value == []:
                continue
            out.append([field, _canon(value)])
        return out
    if isinstance(node, list):
        return [_canon(v) for v in node]
    return [type(node).__name__, repr(node)]


# Helper-following rule. A fingerprint covers a block's own statements plus the bodies (docstrings
# dropped) of every subgen.py function the block calls, followed transitively. Only plain calls
# `name(...)` to functions defined at module level in subgen.py are followed, so builtins, logging,
# method calls (`task_queue.is_active`, `probe_cache.get_facts`) and library calls are never part of
# it. Following stops at FINGERPRINT_STOP: should_skip_file is the whole skip chain, whose checks are
# fingerprinted one by one, so a gate that calls it would otherwise change with every check.
FINGERPRINT_STOP = {"should_skip_file"}


def _body_without_doc(func):
    body = list(func.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    return body


def fingerprint(stmts, funcs=None, helpers=()):
    """Hash of the statements' structure and of the bodies of `helpers` (function names, already closed over calls)."""
    blob = [[_canon(s) for s in stmts]]
    for name in sorted(helpers):
        blob.append([name, [_canon(s) for s in _body_without_doc(funcs[name])]])
    return "sha256:" + hashlib.sha256(json.dumps(blob, separators=(",", ":")).encode()).hexdigest()


class CodeLinkError(Exception):
    """A function the extractor is built around is missing from subgen.py."""

    def __init__(self, symbol, role, near=()):
        super().__init__(f"{symbol} not found in {SUBGEN}")
        self.symbol, self.role, self.near = symbol, role, list(near)


# --------------------------------------------------------------------------
# env reads in a Python file

def _wrappers(source, parents, call):
    """Walk up from an env read through converters.

    Returns (converters innermost first, or-fallback default node or None,
    outermost wrapped node, variable-bearing Assign or None).
    """
    converters = []
    fallback = None
    node = call
    while True:
        parent = _parent_of(parents, node)
        grand = _parent_of(parents, parent) if parent is not None else None
        if isinstance(parent, ast.Call) and node in parent.args and _dotted(parent.func) in CONVERT_CALLS:
            converters.append(_dotted(parent.func))
            node = parent
        elif (isinstance(parent, ast.Attribute) and parent.attr in CONVERT_METHODS
              and isinstance(grand, ast.Call)
              and grand.func is parent):
            outer = grand
            arg = ", ".join(_src(source, a) for a in outer.args)
            converters.append(f".{parent.attr}({arg})")
            node = outer
        elif isinstance(parent, ast.BoolOp) and isinstance(parent.op, ast.Or) and parent.values[0] is node:
            fallback = parent.values[1] if len(parent.values) == 2 else None
            node = parent
        elif (isinstance(parent, ast.comprehension) and parent.iter is node
              and isinstance(grand, ast.ListComp)):
            converters.append("list of " + _src(source, grand.elt))
            node = grand
        else:
            break
    return converters, fallback, node


def _passed_to(source, parents, call):
    """Source of the call that receives the env value as an argument (after converters), or None."""
    node = call
    while True:
        parent = _parent_of(parents, node)
        if isinstance(parent, ast.Call) and node in parent.args:
            if _dotted(parent.func) in CONVERT_CALLS:
                node = parent
                continue
            return _dotted(parent.func) or _src(source, parent.func)
        if isinstance(parent, ast.Attribute) and isinstance(_parent_of(parents, parent), ast.Call):
            node = _parent_of(parents, parent)
            continue
        return None


def _assign_variable(parents, node):
    """Target name when node's value ends up assigned to a plain name (module level only)."""
    cur = _parent_of(parents, node)
    while cur is not None:
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return None
        if isinstance(cur, ast.Assign) and len(cur.targets) == 1 and isinstance(cur.targets[0], ast.Name):
            return cur.targets[0].id
        if isinstance(cur, ast.stmt) and not isinstance(cur, (ast.Try, ast.If, ast.Assign)):
            return None
        cur = _parent_of(parents, cur)
    return None


def _occurrence_from_call(source, parents, call, kind, lines):
    """Build one env read record; kind is 'getenv' or 'fallback'."""
    args = list(call.args)
    kw = {k.arg: k.value for k in call.keywords if k.arg}
    if kind == "getenv":
        name_node = args[0] if args else kw.get("key")
        legacy_node = None
        default_node = args[1] if len(args) > 1 else kw.get("default")
        func_conv = None
    else:
        name_node = args[0] if args else kw.get("new_name")
        legacy_node = args[1] if len(args) > 1 else kw.get("old_name")
        default_node = args[2] if len(args) > 2 else kw.get("default_value")
        func_conv = args[3] if len(args) > 3 else kw.get("convert_func")
    converters, fallback, _outer = _wrappers(source, parents, call)
    if func_conv is not None:
        converters.insert(0, _src(source, func_conv))
    default = _default_of(source, default_node)
    passed = _passed_to(source, parents, call)
    if fallback is not None:
        default = _default_of(source, fallback)
        default["via"] = "or-fallback"
    elif default["kind"] == "none" and "convert_to_bool" in converters:
        # convert_to_bool(None) is False, so no default means False.
        default = {"kind": "literal", "value": False, "implicit": True}
    if passed and default["kind"] != "none":
        default["passed_to"] = passed
    function = _enclosing_function(parents, call)
    stmt = _stmt_of(parents, call)
    default_node_used = fallback if fallback is not None else default_node
    return {
        "default_source": _src(source, default_node_used) if default_node_used is not None else "",
        "statement": stmt_excerpt(lines, stmt) if stmt is not None else None,
        "name": _const_str(name_node),
        "name_expr": _src(source, name_node) if name_node is not None else "",
        "legacy": _const_str(legacy_node) if legacy_node is not None else None,
        "default": default,
        "converters": converters,
        "variable": _assign_variable(parents, call) if function is None else None,
        "function": function,
        "line": call.lineno,
    }


def _environ_occurrence(source, parents, node):
    """os.environ[...] / os.environ.get(...) / bare os.environ."""
    parent = _parent_of(parents, node)
    grand = _parent_of(parents, parent) if parent is not None else None
    arg = None
    mode = "other"
    if isinstance(parent, ast.Subscript) and parent.value is node:
        mode = "write" if isinstance(parent.ctx, ast.Store) else "read"
        key = parent.slice
        arg = _const_str(key) or _src(source, key)
    elif isinstance(parent, ast.Call) and node in parent.args:
        mode, arg = "copy", "os.environ"  # e.g. dict(os.environ, X=...): a child process environment
    elif isinstance(parent, ast.Attribute) and isinstance(grand, ast.Call):
        call = grand
        mode = "read"
        arg = (_const_str(call.args[0]) or _src(source, call.args[0])) if call.args else "<no args>"
    else:
        arg = _src(source, parent) if parent is not None else "os.environ"
    return {"mode": mode, "arg": arg, "function": _enclosing_function(parents, node), "line": node.lineno}


def scan_env_reads(source):
    """Return (reads, others).

    reads: occurrences of os.getenv(<str>) / get_env_with_fallback(<str>, <str>)
    others: every other os.environ / os.getenv use, as {symbol, arg, ...}.
    """
    tree = ast.parse(source)
    parents = _parent_map(tree)
    lines = source.splitlines()
    reads, others = [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            dotted = _dotted(node.func)
            if dotted == "os.getenv":
                kind = "getenv"
            elif dotted == "get_env_with_fallback":
                kind = "fallback"
            else:
                continue
            occ = _occurrence_from_call(source, parents, node, kind, lines)
            if occ["name"] is None:
                others.append({"mode": "read", "arg": occ["name_expr"], "function": occ["function"], "line": occ["line"]})
            else:
                reads.append(occ)
                if kind == "fallback" and occ["legacy"] is None:
                    others.append({"mode": "read", "arg": "legacy:" + _src(source, node), "function": occ["function"], "line": occ["line"]})
        elif isinstance(node, ast.Attribute):
            dotted = _dotted(node)
            if dotted == "os.environ":
                others.append(_environ_occurrence(source, parents, node))
            elif dotted == "os.getenv" and not (isinstance(call_parent := _parent_of(parents, node), ast.Call) and call_parent.func is node):
                others.append({"mode": "reference", "arg": "os.getenv", "function": _enclosing_function(parents, node), "line": node.lineno})
    reads.sort(key=lambda o: (o["line"], o["name"]))
    others.sort(key=lambda o: (o["line"], o["arg"]))
    return reads, others


def merge_reads(reads, filename):
    """One setting per env name; keep every read as evidence."""
    by_name = {}
    for occ in reads:
        by_name.setdefault(occ["name"], []).append(occ)
    settings = []
    for name in sorted(by_name):
        occs = by_name[name]

        def rank(o):
            return (0 if o["variable"] else 1, 0 if o["default"]["kind"] != "none" else 1, o["line"])

        primary = min(occs, key=rank)
        legacy = sorted({o["legacy"] for o in occs if o["legacy"]})
        settings.append({
            "name": name,
            "legacy": legacy[0] if len(legacy) == 1 else None,
            "legacy_all": legacy,
            "default": primary["default"],
            "converters": primary["converters"],
            "variable": primary["variable"],
            "scope": "module" if primary["function"] is None else "function",
            "function": primary["function"],
            "file": filename,
            "line": primary["line"],
            "reads": [{"line": o["line"], "function": o["function"], "variable": o["variable"],
                       "default": o["default"], "statement": o["statement"]} for o in occs],
            "parsing": {"line": primary["line"], "default_source": primary["default_source"],
                        "statement": primary["statement"]},
            "uses": [],
        })
    return settings


# --------------------------------------------------------------------------
# launcher.py and entrypoint.sh

def extract_launcher(source):
    reads, _ = scan_env_reads(source)
    settings = merge_reads(reads, LAUNCHER)
    # DEBUG / APPEND: launcher.py writes a default into os.environ for subgen.py
    # (`elif 'X' not in os.environ: os.environ['X'] = 'False'`).
    tree = ast.parse(source)
    parents = _parent_map(tree)
    sets = {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Subscript) and _dotted(node.value) == "os.environ"
                and isinstance(node.ctx, ast.Store) and _const_str(node.slice)):
            parent = _parent_of(parents, node)
            value = parent.value if isinstance(parent, ast.Assign) else None
            entry = sets.setdefault(_const_str(node.slice), [])
            entry.append({"line": node.lineno,
                          "value": value.value if isinstance(value, ast.Constant) else _src(source, value) if value is not None else None})
    launcher_sets = [{"name": n, "assignments": sorted(v, key=lambda e: e["line"])} for n, v in sorted(sets.items())
                     if n in ("DEBUG", "APPEND")]
    return settings, launcher_sets


def extract_entrypoint(text):
    seen = {}
    shell_lines = text.splitlines()
    for lineno, line in enumerate(text.splitlines(), 1):
        for m in re.finditer(r"\$\{([A-Za-z_][A-Za-z0-9_]*):-([^}]*)\}", line):
            seen.setdefault(m.group(1), {"line": lineno, "default": m.group(2)})
    return [{
        "name": n,
        "legacy": None,
        "legacy_all": [],
        "default": {"kind": "literal", "value": v["default"]},
        "converters": [],
        "variable": None,
        "scope": "shell",
        "function": None,
        "file": ENTRYPOINT,
        "line": v["line"],
        "reads": [{"line": v["line"], "function": None, "variable": None,
                   "default": {"kind": "literal", "value": v["default"]}}],
        "parsing": {"line": v["line"], "default_source": v["default"],
                    "statement": excerpt(shell_lines, v["line"], v["line"])},
        "uses": [],
    } for n, v in sorted(seen.items())]


# --------------------------------------------------------------------------
# subgen.py: settings, skip checks, literals

def _module_assigned_names(tree):
    names = set()

    def visit(body):
        for st in body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(st.name) if isinstance(st, ast.ClassDef) else None
                continue
            if isinstance(st, ast.Assign):
                for t in st.targets:
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name):
                            names.add(n.id)
            elif isinstance(st, (ast.AugAssign, ast.AnnAssign)) and isinstance(st.target, ast.Name):
                names.add(st.target.id)
            for field in ("body", "orelse", "finalbody"):
                inner = getattr(st, field, None)
                if isinstance(inner, list):
                    visit(inner)
            for h in getattr(st, "handlers", []) or []:
                visit(h.body)

    visit(tree.body)
    return names


def _function_globals(func, module_names):
    """Module-level names a function loads (not shadowed by its own locals)."""
    local = {a.arg for a in func.args.args + func.args.kwonlyargs + func.args.posonlyargs}
    for a in (func.args.vararg, func.args.kwarg):
        if a:
            local.add(a.arg)
    loads = set()
    for n in ast.walk(func):
        if isinstance(n, ast.Name):
            if isinstance(n.ctx, ast.Store):
                local.add(n.id)
            else:
                loads.add(n.id)
    return {n for n in loads - local if n in module_names}


def _called_functions(stmts, func_names):
    out = set()
    for st in stmts:
        for n in ast.walk(st):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in func_names:
                out.add(n.func.id)
    return out


def _helper_closure(funcs, start):
    """Module functions reachable from `start` (names), start included, following the rule above."""
    seen, todo = set(), sorted(start)
    while todo:
        name = todo.pop()
        if name in seen or name not in funcs or name in FINGERPRINT_STOP:
            continue
        seen.add(name)
        todo.extend(_called_functions(_body_without_doc(funcs[name]), set(funcs)))
    return seen


def _helper_messages(source, funcs, closure):
    """logging.info f-string calls in the followed helpers (the skip messages of a check that moved into a helper)."""
    out = []
    for name in sorted(closure):
        for n in ast.walk(funcs[name]):
            if (isinstance(n, ast.Call) and _dotted(n.func) == "logging.info" and n.args
                    and isinstance(n.args[0], ast.JoinedStr)):
                out.append({"line": n.lineno, "source": _src(source, n.args[0]), "function": name})
    return out


def _skip_order(cid):
    m = re.fullmatch(r"(\d+)([a-z]?)", cid)
    return (int(m.group(1)), m.group(2)) if m else (10**9, cid)


def _returns_true(stmts):
    return any(isinstance(n, ast.Return) and isinstance(n.value, ast.Constant) and n.value.value is True
               for st in stmts for n in ast.walk(st))


def _require(funcs, name, role):
    if name not in funcs:
        raise CodeLinkError(name, role, difflib.get_close_matches(name, list(funcs), n=3, cutoff=0.5))
    return funcs[name]


def _dependency_info(source, funcs, module_names, var_to_setting, stmts, func_names):
    """Helpers, settings and fingerprint shared by checks, gates and the dequeue recheck."""
    globals_read = set()
    for st in stmts:
        for n in ast.walk(st):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in module_names:
                globals_read.add(n.id)
    helpers = _called_functions(stmts, func_names)
    closure = _helper_closure(funcs, helpers)
    via = set()
    for h in closure:
        via |= _function_globals(funcs[h], module_names)
    direct = sorted({var_to_setting[g] for g in globals_read if g in var_to_setting})
    indirect = sorted({var_to_setting[g] for g in via if g in var_to_setting} - set(direct))
    return {
        "globals_read": sorted(globals_read),
        "settings": direct,
        "settings_via_helpers": indirect,
        "helpers": sorted(helpers),
        "depends_on": [{"name": h, "line": funcs[h].lineno, "end_line": funcs[h].end_lineno,
                        "excerpt": excerpt(source.splitlines(), funcs[h].lineno, funcs[h].end_lineno)} for h in sorted(closure)],
        "fingerprint": fingerprint(stmts, funcs, closure),
        "_closure": closure,
    }


def extract_skip_checks(source, tree, var_to_setting, funcs, module_names):
    """The numbered checks of should_skip_file.

    Structure the extractor relies on, reported in `problems` when it does not hold (never guessed):
    - a check starts at a comment `# <id>. text` at the indentation of the function body;
    - ids are unique and ascend (1, 2, 3, 3a, 3b, 4 ...);
    - a check is exactly one top-level `if` statement directly after its comment, or nothing (a group heading);
    - statements before the first comment contain no `return` (setup only);
    - the function ends with `return False`.
    """
    func = _require(funcs, "should_skip_file", "skip checks")
    lines = source.splitlines()
    indent = func.body[0].col_offset
    markers = []
    for lineno in range(func.lineno, func.end_lineno + 1):
        m = SKIP_COMMENT.match(lines[lineno - 1])
        if m and len(m.group(1)) == indent:
            markers.append([lineno, m.group(2), m.group(3).strip()])
    # Continuation comment lines directly under the numbered comment.
    for mk in markers:
        i = mk[0]
        while i < len(lines) and re.match(r"^\s*#", lines[i]) and not SKIP_COMMENT.match(lines[i]):
            mk[2] += " " + lines[i].lstrip("# ").strip()
            i += 1
    body = list(func.body)
    problems = []
    default_return = None
    if body and isinstance(body[-1], ast.Return) and isinstance(body[-1].value, ast.Constant) and body[-1].value.value is False:
        default_return = body.pop().lineno
    else:
        problems.append({"kind": "no-default-return", "line": func.end_lineno,
                         "detail": "should_skip_file does not end with `return False`; the statements after the last check would be read as part of it."})
    if not markers:
        problems.append({"kind": "no-markers", "line": func.lineno,
                         "detail": "no comment of the form `# <id>. text` found at the indentation of the function body"})
    else:
        pre = [s for s in body if s.lineno < markers[0][0] and _contains_return(s)]
        for st in pre:
            problems.append({"kind": "return-before-checks", "line": st.lineno,
                             "detail": "a statement with `return` sits before the first numbered check, so it would skip files without belonging to any check"})
    ids = [m[1] for m in markers]
    for i, cid in enumerate(ids):
        if ids.count(cid) > 1 and ids.index(cid) == i:
            problems.append({"kind": "duplicate-id", "line": markers[i][0], "detail": f"check id {cid} appears more than once"})
        if i and _skip_order(cid) <= _skip_order(ids[i - 1]) and ids.count(cid) == 1:
            problems.append({"kind": "order", "line": markers[i][0],
                             "detail": f"check {cid} comes after {ids[i - 1]} but does not sort after it (ids must ascend: 1, 2, 3, 3a, 3b, 4 ...)"})
    func_names = set(funcs)
    checks = []
    for idx, (lineno, cid, comment) in enumerate(markers):
        end_bound = markers[idx + 1][0] if idx + 1 < len(markers) else func.end_lineno + 1
        stmts = [s for s in body if lineno < s.lineno < end_bound]
        if len(stmts) > 1 or (stmts and not isinstance(stmts[0], ast.If)):
            extra = stmts[1:] if isinstance(stmts[0], ast.If) else stmts
            for st in extra:
                problems.append({"kind": "unassigned-statement", "line": st.lineno,
                                 "detail": f"statement after the comment for check {cid} that is not that check's single `if` block"})
        dep = _dependency_info(source, funcs, module_names, var_to_setting, stmts, func_names)
        messages = []
        for st in stmts:
            for n in ast.walk(st):
                if (isinstance(n, ast.Call) and _dotted(n.func) == "logging.info" and n.args
                        and isinstance(n.args[0], ast.JoinedStr)):
                    messages.append({"line": n.lineno, "source": _src(source, n.args[0]), "function": "should_skip_file"})
        messages += _helper_messages(source, funcs, dep["_closure"])
        end_line = max([s.end_lineno for s in stmts], default=lineno)
        checks.append({
            "id": cid,
            "comment": comment,
            "start_line": lineno,
            "end_line": end_line,
            "header_only": not stmts,
            "returns_true": _returns_true(stmts),
            "fingerprint": dep["fingerprint"] if stmts else None,
            "globals_read": dep["globals_read"],
            "settings": dep["settings"],
            "settings_via_helpers": dep["settings_via_helpers"],
            "helpers": dep["helpers"],
            "depends_on": dep["depends_on"],
            "messages": messages,
            "source": "\n".join(lines[lineno - 1:end_line]),
            "excerpt": excerpt(lines, lineno, end_line),
        })
    return {
        "function": "should_skip_file",
        "line": func.lineno,
        "end_line": func.end_lineno,
        "default_return_line": default_return,
        "checks": checks,
        "problems": problems,
    }


def _contains_return(stmt):
    return any(isinstance(n, ast.Return) for n in ast.walk(stmt))


def _log_calls(source, stmts):
    """logging.<level>(<text>) calls under stmts, as {level, line, source}; text must be a string or f-string."""
    out = []
    for st in stmts:
        for n in ast.walk(st):
            if (isinstance(n, ast.Call) and (_dotted(n.func) or "").startswith("logging.") and n.args
                    and isinstance(n.args[0], (ast.JoinedStr, ast.Constant))):
                out.append({"level": (_dotted(n.func) or "").split(".")[1], "line": n.lineno, "source": _src(source, n.args[0])})
    return sorted(out, key=lambda m: m["line"])


def _comment_above(lines, lineno):
    """Text of the comment lines directly above a statement (1-based lineno), or ''."""
    parts, i = [], lineno - 2
    while i >= 0 and lines[i].lstrip().startswith("#"):
        parts.insert(0, lines[i].lstrip("# ").strip())
        i -= 1
    return " ".join(parts)


def _test_calls(test):
    """Dotted names of the calls in an expression, in source order."""
    calls = [n for n in ast.walk(test) if isinstance(n, ast.Call)]
    calls.sort(key=lambda n: (n.lineno, n.col_offset))
    return [d for d in (_dotted(n.func) for n in calls) if d]


def extract_gates(source, funcs, module_names, var_to_setting):
    """Admission gates of gen_subtitles_queue in source order, plus the steps inside has_audio.

    A gate is a top-level `if` of the function that ends in `return` (False = the file is rejected, anything
    else = a branch), or an assignment to one of the function's own parameters. Its id is the first call in
    the `if` test or in the assigned value (`task_queue.is_active`, `has_audio`, `should_skip_file`,
    `choose_transcribe_language`); for a test with no call, the string `detect...` in its body (the task type).
    A gate with no such identifier is reported in `problems`; no line-number id is invented.
    """
    func = _require(funcs, "gen_subtitles_queue", "admission gates")
    lines = source.splitlines()
    params = {a.arg for a in func.args.args + func.args.kwonlyargs}
    func_names = set(funcs)
    gates, problems = [], []
    for st in func.body:
        gid = None
        if isinstance(st, ast.If):
            ret = st.body[-1] if st.body and isinstance(st.body[-1], ast.Return) else None
            if ret is None:
                continue
            calls = _test_calls(st.test)
            kind = "reject" if isinstance(ret.value, ast.Constant) and ret.value.value is False else "branch"
            if calls:
                gid = calls[0]
            else:
                names = sorted({n.value for b in st.body for n in ast.walk(b)
                                if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("detect")})
                gid = names[0] if names else None
            gate = {"id": gid, "kind": kind, "test": _src(source, st.test), "line": st.lineno}
        elif isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id in params for t in st.targets):
            calls = _test_calls(st.value)
            gid = calls[0] if calls else None
            gate = {"id": gid, "kind": "assign", "test": _src(source, st), "line": st.lineno}
        else:
            continue
        if gid is None:
            problems.append({"kind": "gate-unidentified", "line": st.lineno,
                             "detail": f"gate `{gate['test']}` has no call in its condition and no `detect...` task type to name it by"})
            continue
        if any(g["id"] == gid for g in gates):
            problems.append({"kind": "gate-duplicate", "line": st.lineno, "detail": f"a second gate is identified as `{gid}`"})
            continue
        dep = _dependency_info(source, funcs, module_names, var_to_setting, [st], func_names)
        gate.update({
            "end_line": st.end_lineno,
            "excerpt": excerpt(lines, st.lineno, st.end_lineno),
            "comment": _comment_above(lines, st.lineno),
            "messages": _log_calls(source, [st]),
            "settings": dep["settings"],
            "settings_via_helpers": dep["settings_via_helpers"],
            "helpers": dep["helpers"],
            "depends_on": dep["depends_on"],
            "fingerprint": dep["fingerprint"],
        })
        gates.append(gate)

    steps = []
    ha = funcs.get("has_audio")
    if ha is not None:
        for st in ha.body:
            if isinstance(st, ast.If):
                steps.append({"line": st.lineno, "test": _src(source, st.test), "messages": _log_calls(source, [st])})
            elif isinstance(st, ast.For):
                steps.append({"line": st.lineno, "test": "for " + _src(source, st.iter), "messages": _log_calls(source, [st])})
    valid = funcs.get("is_valid_path")
    return {
        "function": "gen_subtitles_queue",
        "line": func.lineno,
        "gates": gates,
        "problems": problems,
        "has_audio": {"line": ha.lineno if ha else None, "steps": steps},
        "is_valid_path": {"line": valid.lineno if valid else None,
                          "messages": _log_calls(source, [valid]) if valid else []},
    }


def extract_recheck(source, tree, funcs, module_names, var_to_setting):
    """The recheck a worker runs when a job is dequeued: `_planned_subtitle_exists` and where it is called.

    The call site is any call to it outside its own body; the log messages of the `if` that contains the
    call are the worker's skip message.
    """
    name = "_planned_subtitle_exists"
    func = _require(funcs, name, "dequeue recheck")
    parents = _parent_map(tree)
    sites = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == name and not (func.lineno <= n.lineno <= func.end_lineno):
            cur = n
            while cur is not None and not isinstance(cur, ast.If):
                cur = _parent_of(parents, cur)
            sites.append({"function": _enclosing_function(parents, n), "line": n.lineno,
                          "messages": _log_calls(source, cur.body) if cur is not None else []})
    sites.sort(key=lambda x: x["line"])
    doc = ast.get_docstring(func) or ""
    dep = _dependency_info(source, funcs, module_names, var_to_setting, _body_without_doc(func), set(funcs))
    return {
        "function": name,
        "line": func.lineno,
        "end_line": func.end_lineno,
        "excerpt": excerpt(source.splitlines(), func.lineno, func.end_lineno),
        "comment": " ".join(doc.split()),
        "call_sites": sites,
        "settings": dep["settings"],
        "settings_via_helpers": dep["settings_via_helpers"],
        "helpers": dep["helpers"],
        "depends_on": dep["depends_on"],
        "messages": _helper_messages(source, funcs, dep["_closure"] - {name}),
        "fingerprint": dep["fingerprint"],
    }


def extract_subgen(source):
    reads, others = scan_env_reads(source)
    settings = merge_reads(reads, SUBGEN)
    tree = ast.parse(source)
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    module_names = _module_assigned_names(tree)
    var_to_setting = {}
    for s in settings:
        for r in s["reads"]:
            if r["variable"]:
                var_to_setting.setdefault(r["variable"], s["name"])
    skip = extract_skip_checks(source, tree, var_to_setting, funcs, module_names)
    gates = extract_gates(source, funcs, module_names, var_to_setting)
    recheck = extract_recheck(source, tree, funcs, module_names, var_to_setting)
    return settings, others, skip, gates, recheck



# --------------------------------------------------------------------------
# where each setting is used

def _function_chain(parents, node):
    """Enclosing function nodes of `node`, innermost first (lambdas skipped)."""
    out, cur = [], parents.get(id(node))
    while cur is not None:
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(cur)
        cur = parents.get(id(cur))
    return out


def _qualified(parents, func):
    cls = parents.get(id(func))
    return f"{cls.name}.{func.name}" if isinstance(cls, ast.ClassDef) else func.name


def _is_local(func, name):
    """True when `name` is a parameter or assigned in `func` without a `global` declaration."""
    declared = {n for st in ast.walk(func) if isinstance(st, ast.Global) for n in st.names}
    if name in declared:
        return False
    args = func.args
    params = {a.arg for a in args.args + args.kwonlyargs + args.posonlyargs}
    params |= {a.arg for a in (args.vararg, args.kwarg) if a}
    if name in params:
        return True
    return any(isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Store) for n in ast.walk(func))


def _skip_branch(source_lines, stmt, source):
    """For an `if` that tests a setting: the log messages in its body and whether the body returns True (skips)."""
    if not isinstance(stmt, ast.If):
        return [], None
    messages = []
    for st in stmt.body:
        for n in ast.walk(st):
            if (isinstance(n, ast.Call) and _dotted(n.func) == "logging.info" and n.args
                    and isinstance(n.args[0], ast.JoinedStr)):
                messages.append({"line": n.lineno, "source": _src(source, n.args[0])})
    return messages, _returns_true(stmt.body)


def find_uses(source, filename, settings, chains=()):
    """Fill settings[i]["uses"]: every place the setting's value is used, in `filename`.

    A use is a load of the Python variable the setting was read into (`ast.Name`, not shadowed by a local),
    or an `os.getenv` of the setting inside a function. Each use is {file, function, docstring, line,
    excerpt, chain, messages, returns_skip}: the enclosing function, the first line of its docstring, the
    exact statement (header only for compound statements), and the skip check, gate or recheck it is in
    (`via` is true when the use is in a helper that one of them calls). Uses in the statement that defines
    the variable are not counted. Sorted by line.
    """
    tree = ast.parse(source)
    parents = _parent_map(tree)
    lines = source.splitlines()
    by_var = {}
    for s in settings:
        for r in s["reads"]:
            if r["variable"]:
                by_var.setdefault(r["variable"], set()).add(s["name"])
    by_name = {s["name"]: s for s in settings}
    found = {s["name"]: {} for s in settings}

    def add(name, node, func_nodes):
        stmt = _stmt_of(parents, node)
        if stmt is None:
            return
        func = func_nodes[0] if func_nodes else None
        fname = _qualified(parents, func) if func else "<module>"
        key = (fname, stmt.lineno)
        if key in found[name]:
            return
        ex = stmt_excerpt(lines, stmt)
        chain = []
        for c in chains:
            if c["file"] != filename:
                continue
            if c["start"] <= stmt.lineno <= c["end"]:
                chain.append({"kind": c["kind"], "id": c["id"], "via": False})
            elif fname.split(".")[-1] in c["depends"] or (func and any(f.name in c["depends"] for f in func_nodes)):
                chain.append({"kind": c["kind"], "id": c["id"], "via": True})
        messages, returns_skip = ([], None)
        if any(not c["via"] for c in chain):
            messages, returns_skip = _skip_branch(lines, stmt, source)
        found[name][key] = {
            "file": filename, "function": fname,
            "docstring": (ast.get_docstring(func) or "").strip().split("\n")[0] if func else "",
            "line": stmt.lineno, "excerpt": ex, "chain": chain,
            "messages": messages, "returns_skip": returns_skip,
        }

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in by_var:
            funcs_ = _function_chain(parents, node)
            if funcs_ and _is_local(funcs_[0], node.id):
                continue
            stmt = _stmt_of(parents, node)
            for name in by_var[node.id]:
                reads = by_name[name]["reads"]
                # the statement that reads the env value into the variable is the definition, not a use
                if stmt is not None and any(r["variable"] == node.id and stmt.lineno <= r["line"] <= stmt.end_lineno
                                            for r in reads):
                    continue
                add(name, node, funcs_)
    for s in settings:
        for r in s["reads"]:
            if r["function"] is None:
                continue
            # a read inside a function is itself a use; locate its node by line
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and node.lineno == r["line"] and _dotted(node.func) in ("os.getenv", "get_env_with_fallback")
                        and node.args and _const_str(node.args[0]) == s["name"]):
                    add(s["name"], node, _function_chain(parents, node))
                    break
    for s in settings:
        s["uses"] = sorted(found[s["name"]].values(), key=lambda u: (u["line"], u["function"]))


def skip_chains(skip, gates, recheck):
    """Line ranges of the checks, gates and recheck in subgen.py, with the helper functions each depends on."""
    chains = []
    for c in skip["checks"]:
        if not c["header_only"]:
            chains.append({"file": SUBGEN, "kind": "check", "id": c["id"], "start": c["start_line"], "end": c["end_line"],
                           "depends": {d["name"] for d in c["depends_on"]}})
    for g in gates["gates"]:
        if g["id"] != "should_skip_file":
            chains.append({"file": SUBGEN, "kind": "gate", "id": g["id"], "start": g["line"], "end": g["end_line"],
                           "depends": {d["name"] for d in g["depends_on"]}})
    chains.append({"file": SUBGEN, "kind": "recheck", "id": recheck["function"], "start": recheck["line"],
                   "end": recheck["end_line"], "depends": {d["name"] for d in recheck["depends_on"]}})
    return chains

# --------------------------------------------------------------------------
# README

def _split_row(line):
    cells, cur, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line) and line[i + 1] == "|":
            cur.append("\\|")
            i += 2
            continue
        if ch == "|":
            cells.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    cells.append("".join(cur))
    return [c.strip() for c in cells[1:-1]] if line.rstrip().endswith("|") else [c.strip() for c in cells[1:]]


def extract_readme(text):
    rows = []
    in_section = False
    group = None
    header_seen = False
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            in_section = README_SECTION in line
            group = None
            header_seen = False
            continue
        if not in_section:
            continue
        if line.startswith("### "):
            group = line[4:].strip()
            header_seen = False
            continue
        if not line.startswith("|"):
            header_seen = False if not line.strip() else header_seen
            continue
        cells = _split_row(line)
        if cells and cells[0] == "Variable":
            header_seen = True
            continue
        if not header_seen or all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        names = re.findall(r"`([^`]+)`", cells[0]) if cells else []
        if not names or len(cells) < 2:
            continue
        rows.append({
            "names": names,
            "default": cells[1],
            "description": "|".join(cells[2:]),
            "group": group,
            "line": lineno,
        })
    return rows


# --------------------------------------------------------------------------
# spec.toml (only the parts phase 1 needs)

def _literal_assign(tree, name):
    for st in tree.body:
        if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name) and st.targets[0].id == name:
            value = ast.literal_eval(st.value)
            return list(value) if isinstance(value, tuple) else value
    raise ValueError(f"module-level literal {name} not found in subgen.py")


def extract_literals(source):
    """The extension lists the simulator needs, read from subgen.py as literals."""
    tree = ast.parse(source)
    return {"video_extensions": _literal_assign(tree, "VIDEO_EXTENSIONS"),
            "audio_extensions": _literal_assign(tree, "AUDIO_EXTENSIONS"),
            "subtitle_extensions": _literal_assign(tree, "_SUBTITLE_EXTENSIONS")}


def extract_languages(source):
    """Rows of the LanguageCode enum in file order: name, iso_639_1, iso_639_2_t, iso_639_2_b, name_en, name_native.

    The NONE member (all None) is left out; callers treat "no language" separately.
    """
    tree = ast.parse(source)
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LanguageCode"), None)
    if cls is None:
        raise ValueError(f"class LanguageCode not found in {LANGUAGE_CODE}")
    rows = []
    for st in cls.body:
        if (isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name)
                and isinstance(st.value, ast.Tuple) and len(st.value.elts) == 5
                and all(isinstance(e, ast.Constant) for e in st.value.elts)):
            values = [e.value for e in st.value.elts]
            if all(v is None for v in values):
                continue
            rows.append([st.targets[0].id] + values)
    return rows


def load_spec(root):
    path = Path(root) / SPEC
    with open(path, "rb") as fh:
        return tomllib.load(fh)


# --------------------------------------------------------------------------

def extract_all(root, readme_path=None):
    root = Path(root)
    subgen_src = (root / SUBGEN).read_text(encoding="utf-8")
    settings, others, skip, gates, recheck = extract_subgen(subgen_src)
    find_uses(subgen_src, SUBGEN, settings, skip_chains(skip, gates, recheck))
    launcher_src = (root / LAUNCHER).read_text(encoding="utf-8")
    launcher_settings, launcher_sets = extract_launcher(launcher_src)
    find_uses(launcher_src, LAUNCHER, launcher_settings)
    entry_settings = extract_entrypoint((root / ENTRYPOINT).read_text(encoding="utf-8"))
    readme_rows = extract_readme(Path(readme_path or root / README).read_text(encoding="utf-8"))
    all_settings = settings + launcher_settings + entry_settings
    # A [settings.ignore] key without ":" is an env name that is read but is not a Subgen setting.
    ignore = (load_spec(root).get("settings") or {}).get("ignore") or {}
    ignored_names = sorted(s["name"] for s in all_settings if s["name"] in ignore)
    all_settings = [s for s in all_settings if s["name"] not in ignore]
    return {
        "settings": all_settings,
        "ignored_settings": ignored_names,
        "unparsed_env_uses": others,
        "launcher_sets": launcher_sets,
        "skip": skip,
        "gates": gates,
        "recheck": recheck,
        "readme": readme_rows,
        "languages": extract_languages((root / LANGUAGE_CODE).read_text(encoding="utf-8")),
        "literals": extract_literals(subgen_src),
        "_subgen_source": subgen_src,
    }
