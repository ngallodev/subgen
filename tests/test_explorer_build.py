"""The logic explorer build (tools/build_explorer.py) must run to the end on the repo as it is.

Opt-in: documentation never blocks a contributor, so this only runs with SUBGEN_EXPLORER_TESTS=1
(python tools/build_explorer.py --test sets it; so does the manual "Explorer page" workflow).

It runs the way the Docker image build will (--ci) and writes to a temp file. Drift between the code and the
hand-written explanations is reported but is not a failure; this only fails when the generator itself can no
longer read subgen.py, or the page stops being self-contained or deterministic.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

if os.environ.get("SUBGEN_EXPLORER_TESTS") != "1":
    pytest.skip("explorer tests are opt-in: run `python tools/build_explorer.py --test` "
                "or set SUBGEN_EXPLORER_TESTS=1", allow_module_level=True)

ROOT = Path(__file__).resolve().parent.parent


def build(out, ref=None):
    args = [sys.executable, str(ROOT / "tools" / "build_explorer.py"), "--ci", "--out", str(out)]
    if ref is not None:
        args.extend(("--ref", ref))
    return subprocess.run(
        args,
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )


def test_explorer_builds_in_ci_mode(tmp_path):
    out = tmp_path / "explorer.html"
    result = build(out)
    assert result.returncode == 0, result.stderr
    assert out.read_text(encoding="utf-8").startswith("<!-- Generated file.")


def test_two_builds_are_byte_identical(tmp_path):
    a, b = tmp_path / "a.html", tmp_path / "b.html"
    assert build(a).returncode == 0 and build(b).returncode == 0
    assert a.read_bytes() == b.read_bytes()


def test_ref_overrides_source_links_and_version_note_and_defaults_to_main(tmp_path):
    custom, default = tmp_path / "custom.html", tmp_path / "default.html"
    assert build(custom, "X").returncode == 0
    custom_page = custom.read_text(encoding="utf-8")
    custom_model = _model(custom_page)
    custom_user = custom_model["user"]
    source_prefix = custom_model["meta"]["repo_url"] + "/blob/" + custom_model["meta"]["ref"] + "/"
    assert source_prefix.endswith("/blob/X/")
    assert 'm.repo_url + "/blob/" + m.ref + "/"' in custom_page
    assert custom_user["overview"]["version_note"].startswith("This page was built from Subgen's X branch")
    assert build(default).returncode == 0
    default_model = _model(default.read_text(encoding="utf-8"))
    assert (default_model["meta"]["repo_url"] + "/blob/" + default_model["meta"]["ref"] + "/").endswith("/blob/main/")


def test_page_is_self_contained_and_never_uses_innerhtml(tmp_path):
    out = tmp_path / "explorer.html"
    assert build(out).returncode == 0
    page = out.read_text(encoding="utf-8")
    assert "innerHTML" not in page and "outerHTML" not in page and "insertAdjacentHTML" not in page
    assert not re.search(r"<script[^>]+src=|<link\b|@import|url\((?!#|\x27#)|\bfetch\(|XMLHttpRequest|WebSocket", page)


def test_flow_anchors_resolve_on_the_current_code():
    result = subprocess.run([sys.executable, str(ROOT / "tools" / "build_explorer.py"), "--check"],
                            cwd=ROOT, capture_output=True, text=True, timeout=120)
    for category in ("[code-link ", "[flows ", "[faq ", "[check-a-file "):
        assert category not in result.stderr, result.stderr


def test_a_broken_flow_anchor_is_reported_and_the_ci_page_marks_the_node(tmp_path):
    """Copy the generator and its inputs, rename a symbol in the spec, and see both modes."""
    import shutil
    for name in ("subgen.py", "language_code.py", "launcher.py", "entrypoint.sh", "README.md"):
        shutil.copy(ROOT / name, tmp_path / name)
    shutil.copytree(ROOT / "tools", tmp_path / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "docs" / "explorer", tmp_path / "docs" / "explorer")
    spec = tmp_path / "docs" / "explorer" / "spec.toml"
    text = spec.read_text(encoding="utf-8")
    assert 'symbol = "restore_queue"' in text
    spec.write_text(text.replace('symbol = "restore_queue"', 'symbol = "restore_the_queue"', 1), encoding="utf-8")
    script = str(tmp_path / "tools" / "build_explorer.py")
    strict = subprocess.run([sys.executable, script, "--check"], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert strict.returncode == 1
    assert "flow-symbol-missing" in strict.stderr and "restore_the_queue" in strict.stderr
    assert (tmp_path / "explorer-fix-prompt.md").exists()
    out = tmp_path / "ci.html"
    ci = subprocess.run([sys.executable, script, "--ci", "--out", str(out)], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert ci.returncode == 0, ci.stderr
    assert "The code this step describes was not found." in out.read_text(encoding="utf-8")
# --------------------------------------------------------------------------
# Simulator fingerprint drift

def test_an_out_of_date_simulator_step_is_reported_and_the_ci_page_marks_it(tmp_path):
    """Change a recorded fingerprint in a copy of checks.js: the build reports it, --ci still builds."""
    import shutil
    for name in ("subgen.py", "language_code.py", "launcher.py", "entrypoint.sh", "README.md"):
        shutil.copy(ROOT / name, tmp_path / name)
    shutil.copytree(ROOT / "tools", tmp_path / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "docs" / "explorer", tmp_path / "docs" / "explorer")
    js = tmp_path / "docs" / "explorer" / "assets" / "checks.js"
    text = js.read_text(encoding="utf-8")
    assert '"3b": { run: check3b, fingerprint: "sha256:' in text
    js.write_text(re.sub(r'("3b": \{ run: check3b, fingerprint: "sha256:)[0-9a-f]{4}', r"\g<1>0000", text, count=1), encoding="utf-8")
    script = str(tmp_path / "tools" / "build_explorer.py")
    strict = subprocess.run([sys.executable, script, "--check"], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert strict.returncode == 1 and "simulator-changed" in strict.stderr
    out = tmp_path / "ci.html"
    ci = subprocess.run([sys.executable, script, "--ci", "--out", str(out)], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert ci.returncode == 0, ci.stderr
    assert "may be out of date" in out.read_text(encoding="utf-8")


def _copy_inputs(tmp_path):
    import shutil
    for name in ("subgen.py", "language_code.py", "launcher.py", "entrypoint.sh", "README.md"):
        shutil.copy(ROOT / name, tmp_path / name)
    shutil.copytree(ROOT / "tools", tmp_path / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "docs" / "explorer", tmp_path / "docs" / "explorer")
    return tmp_path / "docs" / "explorer" / "spec.toml", str(tmp_path / "tools" / "build_explorer.py")


def test_broken_faq_links_and_example_are_reported_and_the_ci_page_marks_the_entry(tmp_path):
    spec, script = _copy_inputs(tmp_path)
    text = spec.read_text(encoding="utf-8")
    ref = 'symbol = "restore_queue"\nmatch = "saved = task_queue.take_saved()"\nlabel = "Saved jobs are admitted again at startup"'
    assert ref in text
    assert 'settings = ["QUEUE_FILE", "PROBE_CACHE_PATH", "SKIP_STARTUP_SCAN"]' in text
    assert '"forceable": true,' in text
    text = text.replace(ref, ref.replace("take_saved()", "nothing()"), 1)
    text = text.replace('settings = ["QUEUE_FILE", "PROBE_CACHE_PATH", "SKIP_STARTUP_SCAN"]', 'settings = ["QUEUE_FILE", "NO_SUCH_SETTING"]', 1)
    text = text.replace('"forceable": true,', '"forceable": true', 1)  # no longer valid JSON
    spec.write_text(text, encoding="utf-8")
    strict = subprocess.run([sys.executable, script, "--check"], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert strict.returncode == 1
    for name in ("faq-match-missing", "faq-setting-unknown", "check-a-file-example-invalid"):
        assert name in strict.stderr, strict.stderr
    out = tmp_path / "ci.html"
    ci = subprocess.run([sys.executable, script, "--ci", "--out", str(out)], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert ci.returncode == 0, ci.stderr
    page = out.read_text(encoding="utf-8")
    assert "The line this answer points at was not found." in page


# --------------------------------------------------------------------------
# Audience modes. End user mode draws only model["user"], which tools/explorer/audience.py builds by allow-list.
# --------------------------------------------------------------------------

CODE_KEYS = {"line", "end_line", "parse_line", "excerpt", "statement", "file", "symbol", "symbol_line", "fingerprint", "uses",
             "depends_on", "helpers", "call_sites", "inner", "test", "source", "refs", "converters", "default_source", "messages", "where"}


def _model(page):
    import json
    return json.loads(re.search(r'<script type="application/json" id="model">(.*?)</script>', page, re.S).group(1))


def _strings(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, f"{path}[{i}]")
    elif isinstance(node, str):
        yield path, node


def _keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from _keys(v)


def test_end_user_part_of_the_model_has_no_code(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    from explorer import audience, extract
    out = tmp_path / "explorer.html"
    assert build(out).returncode == 0
    model = _model(out.read_text(encoding="utf-8"))
    user = model["user"]
    assert not (set(_keys(user)) & CODE_KEYS), set(_keys(user)) & CODE_KEYS
    spec = extract.load_spec(ROOT)
    symbols = audience.symbol_names((ROOT / "subgen.py").read_text(encoding="utf-8"))
    allowed = set(spec["user"]["allowed_terms"])
    for path, text in _strings(user):
        assert "/blob/" not in text and not re.search(r"\.py:\d|#L\d", text), (path, text)
        if path.endswith(".description") or path in {".check_a_file.response", ".check_a_file.key_command", ".check_a_file.compose", ".check_a_file.curl", ".check_a_file.powershell"}:
            continue  # command examples and the example response are what the user types and receives
        if re.search(r"\.(ident|id|stage|kind|level|section|from|to|anchor)$|\.(affects|path)\[\d+\]$", path):
            continue  # ids that address an item in the URL (shared by both modes so links can switch); never drawn as text
        assert audience.code_tokens(text, symbols, allowed) == [], (path, text)
    assert all("refs" not in entry for entry in user["faq"])
    shown = {t["id"] for t in model["tabs"] if t["audience"] != "dev"}
    assert set(user["lead"]) <= shown
    # every setting is in end user mode; developer-only skip steps are not
    assert {s["name"] for s in user["settings"]["settings"]} == {s["name"] for s in model["settings"]}
    hidden = {s["key"] for s in model["skip"]["steps"]} - {s["key"] for s in user["skip"]["steps"]}
    assert "3" in hidden
    assert [f["id"] for f in user["flows"]] == [f["id"] for f in model["flows"] if f["id"] != "storage"]
    for uf in user["flows"]:
        df = [f for f in model["flows"] if f["id"] == uf["id"]][0]
        assert [n["id"] for n in uf["nodes"]] == [n["id"] for n in df["nodes"]]
        assert all(n["h"] >= 48 and len(n["lines"]) for n in uf["nodes"])


def test_gate_route_keys_are_plain_unique_and_invalid_keys_fall_back():
    sys.path.insert(0, str(ROOT / "tools"))
    from explorer import validate

    spec = {"gate": [
        {"id": "one", "key": "safe-key"},
        {"id": "two", "key": "bad_name"},
        {"id": "three"},
        {"id": "four", "key": "dupe"},
        {"id": "five", "key": "dupe"},
    ]}
    assert validate.gate_route_keys(spec) == {
        "one": "safe-key", "two": "two", "three": "three", "four": "four", "five": "five",
    }
    findings = validate._gate_key_findings(spec)
    assert [f.name for f in findings] == ["gate-key-invalid", "gate-key-missing", "gate-key-duplicate", "gate-key-duplicate"]
    assert all(f.needs_review for f in findings)


def test_end_user_text_is_plain_on_the_current_spec():
    result = subprocess.run([sys.executable, str(ROOT / "tools" / "build_explorer.py"), "--check"],
                            cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert "[audience " not in result.stderr, result.stderr


def test_code_in_end_user_text_is_reported_and_left_out_of_the_page(tmp_path):
    spec, script = _copy_inputs(tmp_path)
    text = spec.read_text(encoding="utf-8")
    old = 'fix = "Remove the file\'s audio language from SKIP_IF_AUDIO_LANGUAGES."'
    assert old in text
    spec.write_text(text.replace(old, 'fix = "Remove that language from SKIP_IF_AUDIO_LANGUAGES; see get_audio_languages()."', 1), encoding="utf-8")
    strict = subprocess.run([sys.executable, script, "--check"], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert strict.returncode == 1 and "code-in-plain-text" in strict.stderr and "get_audio_languages()" in strict.stderr
    out = tmp_path / "ci.html"
    ci = subprocess.run([sys.executable, script, "--ci", "--out", str(out)], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert ci.returncode == 0, ci.stderr
    user = _model(out.read_text(encoding="utf-8"))["user"]
    step = [s for s in user["skip"]["steps"] if s["key"] == "3b"][0]
    assert step["fix"] == "" and "get_audio_languages" not in str(user)


def user_routes(model):
    """Every tab end user mode shows, and every detail it can open there."""
    user = model["user"]
    routes = [(t["id"], []) for t in model["tabs"] if t["audience"] != "dev"]
    routes += [("skip-rules", [s["key"]]) for s in user["skip"]["steps"] if s["kind"] != "group"]
    routes += [("settings", [s["name"]]) for s in user["settings"]["settings"] if s["affects"]]
    routes += [("flows", [f["id"], n["id"]]) for f in user["flows"] for n in f["nodes"]]
    routes += [("faq", [e["id"]]) for e in user["faq"]]
    return routes


LEAKS_JS = """() => {
  const shown = (el) => !el.closest('[hidden]');
  const out = [];
  for (const el of document.querySelectorAll('a.src, a.ln, pre.excerpt')) if (shown(el)) out.push(el.className + ': ' + el.textContent.slice(0, 60));
  for (const a of document.querySelectorAll('a[href*="/blob/"]')) if (shown(a)) out.push('source link ' + a.getAttribute('href'));
  if (/subgen\\.py:\\d+/.test(document.querySelector('main').innerText)) out.push('file:line text');
  return out;
}"""


def test_end_user_mode_in_a_browser_shows_no_source_links_line_numbers_or_excerpts(tmp_path):
    sync = pytest.importorskip("playwright.sync_api", reason="needs playwright to drive a browser")
    out = tmp_path / "explorer.html"
    assert build(out).returncode == 0
    model = _model(out.read_text(encoding="utf-8"))
    url = out.as_uri()
    with sync.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no headless Chromium for playwright: {exc}")
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        for tab, parts in user_routes(model):
            page.goto(url + "#/" + "/".join([tab] + parts) + "?mode=user")
            page.wait_for_function("document.documentElement.getAttribute('data-mode') === 'user'")
            assert page.evaluate(LEAKS_JS) == [], (tab, parts)
        sys.path.insert(0, str(ROOT / "tools"))
        from explorer import audience, extract
        spec = extract.load_spec(ROOT)
        symbols = audience.symbol_names((ROOT / "subgen.py").read_text(encoding="utf-8"))
        allowed = set(spec["user"]["allowed_terms"])
        page.goto(url + "#/simulator?mode=user")
        page.wait_for_function("document.documentElement.getAttribute('data-mode') === 'user'")
        presets = page.locator(".sim-form .chips button")
        for i in range(presets.count()):
            presets.nth(i).click()
            assert page.evaluate(LEAKS_JS) == [], ("simulator preset", i)
            result_text = page.locator(".sim-results").inner_text()
            assert audience.code_tokens(result_text, symbols, allowed) == [], (i, result_text)
        # search finds settings and plain steps, never function names
        page.fill("#search-input", "should_skip_file")
        assert page.evaluate("document.querySelectorAll('#search-results a').length") == 0
        page.fill("#search-input", "SKIP_UNKNOWN_LANGUAGE")
        assert page.evaluate("document.querySelectorAll('#search-results a').length") > 0
        # the same page in Developer mode does have source links and excerpts
        page.goto(url + "#/skip-rules/4?mode=dev")
        page.wait_for_function("document.documentElement.getAttribute('data-mode') === 'dev'")
        assert page.evaluate("document.querySelectorAll('a.src, pre.excerpt').length") > 0
        # a link to a developer-only step or flow switches to Developer mode and says so
        for link in ("#/skip-rules/3?mode=user", "#/flows/storage/need?mode=user"):
            page.goto(url + "#/overview?mode=user")
            page.goto(url + link)
            page.wait_for_function("document.documentElement.getAttribute('data-mode') === 'dev'")
            assert "Developer mode" in page.text_content("#mode-note") and page.evaluate("location.hash").endswith("?mode=dev")
        # the choice is saved: a bare link opens in the mode last chosen
        page.click(".mode-switch button[data-mode=dev]")
        page.goto(url + "#/settings")
        page.reload()
        page.wait_for_function("document.documentElement.getAttribute('data-mode') === 'dev'")
        browser.close()
    assert errors == []
