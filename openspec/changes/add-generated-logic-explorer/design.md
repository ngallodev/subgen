# Logic explorer design

## Files

| Path | Role |
| --- | --- |
| `tools/build_explorer.py` | Entry point. `python tools/build_explorer.py` writes the page; `--check` exits non-zero if the committed page is stale; `--strict` turns warnings into errors; `--prompt-file PATH` also writes the agent prompt to a file. |
| `tools/explorer/extract.py` | Reads `subgen.py`, `launcher.py`, `entrypoint.sh` and `README.md` into plain data. |
| `tools/explorer/validate.py` | Compares the spec against the extracted data and produces findings. |
| `tools/explorer/render.py` | Turns data into HTML/SVG. No logic about subgen itself. |
| `tools/explorer/report.py` | Formats findings and the agent prompt. |
| `docs/explorer/spec.toml` | The only hand-written input: flow graphs, grid positions, scenario paths, FAQ, and the fingerprints of the skip checks. |
| `docs/explorer/assets/{page.css,page.js,checks.js}` | Static assets inlined into the page. `checks.js` holds the simulator's per-check logic. |
| `docs/subgen-explorer.html` | Generated and committed. Never edited by hand; the first line says so and names the command that builds it. |

Python 3.11+ (uses `tomllib`), matching the CI matrix. No third-party packages.

## What is extracted from code (never typed by hand)

**Settings.** Module-level assignments that call `os.getenv` or `get_env_with_fallback`, plus `os.getenv` inside functions (`MERMEOW_*`, `WATCH_MODE`, `WATCH_SETTLE_SECONDS`, `PROBE_WORKERS`, `PROBE_CACHE_PATH`, `WHISPER_VAD_CLI_PATH`). For each one: env name, legacy alias, default as a literal or as "computed" with its source expression, converter (`convert_to_bool`, `int`, `float`, `LanguageCode.from_string`, pipe-split list), Python variable and line. Settings read only by `launcher.py` (`UPDATE`, `LAUNCHER_UPDATE`, `BRANCH`) and `entrypoint.sh` (`PUID`, `PGID`) are extracted from those files the same way, with a simple regex for the shell script.

Every `os.getenv`/`os.environ` call in `subgen.py` must be either extracted or listed in `spec.toml` `[settings.ignore]` with a reason (for example `KMP_DUPLICATE_LIB_OK` is written, not read, and line 5621 loops over removed names). That way a new read pattern can't drop out of the reference without anyone noticing.

**Skip checks.** The `if` blocks of `should_skip_file`, grouped by their numbered comments (`# 1.`, `# 2.`, `# 3a.` …). For each one: id, comment text, the module globals it reads (which map back to settings), the helpers it calls, the `logging.info` message as a pattern, and a fingerprint (SHA-256 of `ast.dump` of the block, so formatting and comments don't change it).

**Admission gates** before `should_skip_file`, taken in order from `gen_subtitles_queue` ([subgen.py:3960](../../../subgen.py#L3960)): `task_queue.is_active`, `has_audio` (which itself runs `is_valid_path`, the extension tuples and the probe for an audio codec), `choose_transcribe_language`, then the detect-language fork. The extension tuples and `SKIP_MARKER` are read as literals.

**Links to source.** GitHub URLs on the fork, built as `blob/<commit>/subgen.py#L<n>` from the extracted line. The commit comes from `git rev-parse HEAD` when available. Otherwise the URL points at `dev` and the page shows the `subgen.py` hash instead. The page never shows a build time.

## What `spec.toml` holds

```toml
[[flow]]
id = "admission"
title = "Queue admission"

[[flow.node]]
id = "dedupe"
col = 1
row = 0
kind = "decision"
label = "Already queued?"
symbol = "gen_subtitles_queue"
match = "task_queue.is_active(file_path)"
settings = []
explain = "A path that is queued or running is ignored. Webhooks and scans firing for the same file don't double-queue it."

[[flow.edge]]
from = "dedupe"
to = "has_audio"
label = "no"
calls = false

[[skip_check]]
id = "4"
fingerprint = "sha256:…"
explain = "…"

[[faq]]
q = "Why was my file skipped even though no subtitle exists?"
a = "…markdown…"
settings = ["SKIP_IF_AUDIO_LANGUAGES", "LIMIT_TO_PREFERRED_AUDIO_LANGUAGE"]
symbols = ["should_skip_file"]
```

- `symbol` and `match` tie a node to code. `match` must occur exactly once in that symbol's source after whitespace is normalized. Its line becomes the node's link. Line numbers are never written in the spec.
- `calls = true` on an edge means "`from.symbol` calls `to.symbol`", and the build checks that against the AST.
- The skip-rule flow is not hand-placed. It is drawn as a vertical chain with one node per extracted skip check, so a new check shows up automatically. Its text comes from the code comment plus the spec's `explain`.
- Other flows use hand-set `col`/`row`. The renderer computes the coordinates, box sizes and orthogonal edge routes from the grid.

## Content carried over from the drafts

From `scan-queue-watcher-flowchart*.html` and `scan-queue-watcher-sqlite.html`, kept as spec flows with code anchors:

1. Startup: lifespan, `restore_queue`, `MONITOR` and roots, `SKIP_STARTUP_SCAN`, `transcribe_existing`, `_walk_unskipped` pruning at `.subgen_skip`, probe prefetch (`PROBE_WORKERS`).
2. Watcher: `_watch_backend` choosing events or polling, `_settle_files`, `_admit_settled` (re-checking file state, the file lock, a newer event winning), `NewFileHandler.create_subtitle`.
3. Admission, queue and worker: dedupe, `has_audio`, language choice, `should_skip_file`, the detect-language fork, `DeduplicatedQueue.put` priority, worker completion.
4. Storage boundary: SQLite probe cache (keyed by path, size and mtime; stores facts, never skip decisions) vs the queue JSON snapshot (`QUEUE_FILE`), and what each one restores after a restart.

Each draft's "scenario" buttons become `[[flow.scenario]]` entries that list node ids. The build checks that each scenario is a connected path.

## Simulator accuracy

`checks.js` exports one function per skip check id. Three guards keep it in line with Python:

1. **Coverage.** Every extracted check id has a JS function, and JS has no ids the code lacks.
2. **Fingerprint.** If a check's AST fingerprint differs from `spec.toml`, the build fails with that check's old and new source side by side. The fix is to update `checks.js`, then the fingerprint. The agent prompt says that order explicitly.
3. **Parity.** `tests/test_explorer_parity.py` builds a fixed scenario matrix. Each scenario sets the settings, the audio and subtitle streams (with forced flags), the sidecar file names in a real temp folder, and the extension. It runs the real `should_skip_file` on those inputs, with probe facts injected as `tests/test_skip_logic.py` does, and runs `checks.js` under Node on the same inputs. The test compares the outcome, which check fired and the message. If `node` is missing the test is skipped and says why. It runs in fork CI; upstream CI is optional.

## Findings, messages and the agent prompt

Each finding has: a code, a severity, a title, **where** (spec location as `spec.toml` plus the TOML path, and code location as `file:line` when there is one), **what was expected vs found**, **why it matters**, and **how to fix**, usually two or three named options. Examples:

| Code | Severity | Trigger |
| --- | --- | --- |
| `E101 symbol-missing` | error | `symbol` not found in `subgen.py` (shows close matches) |
| `E102 match-not-found` / `E103 match-ambiguous` | error | `match` occurs 0 or more than 1 times in the symbol |
| `E104 call-edge-missing` | error | `calls = true` but no such call |
| `E201 skip-check-uncovered` | error | new check id in code, no spec/JS entry |
| `E202 skip-check-changed` | error | fingerprint mismatch (prints both sources) |
| `E203 skip-check-removed` | error | spec or JS lists an id no longer in code |
| `E301 setting-unknown` | error | FAQ, node or spec names an env var nobody reads |
| `E302 getenv-unclassified` | error | an env read the extractor can't parse and that isn't in `[settings.ignore]` |
| `W401 readme-default-mismatch` | warning (error with `--strict`) | README default differs from the code default |
| `W402 readme-missing-setting` / `W403 readme-extra-setting` | warning | setting not documented / documented but not read |
| `E501 stale-output` | error (`--check`) | committed page differs from a fresh build; prints a short diff |
| `E502 scenario-broken` | error | scenario path not connected |

Output goes to stderr, grouped by severity and sorted by code then location, so it is identical between runs. After the list, if there are any errors (or warnings under `--strict`), the tool prints one fenced **agent prompt**. It contains:

- each finding with its exact locations and the relevant code excerpt
- the rules:
  - Edit only `docs/explorer/spec.toml`, `docs/explorer/assets/*`, `tools/explorer/*` or `README.md`, as each finding directs.
  - Never edit `docs/subgen-explorer.html`; rebuild it.
  - Never change `subgen.py` behavior to make the docs pass. If the code looks wrong, stop and report it.
  - Never write line numbers, defaults or setting lists into the spec or assets. Those come from extraction.
  - Never update a fingerprint before reading the changed Python and updating `checks.js` to match.
  - Never add to `[settings.ignore]` without a one-line reason taken from the code.
  - Never delete a FAQ entry or flow node to clear an error unless the code it describes is gone.
- the commands that must pass: `python tools/build_explorer.py --check --strict` and `pytest tests/test_explorer_parity.py`

## README

Phase 1 produces the full W401–W403 report. The README tables are then fixed by hand from the code, in a separate commit that can go upstream on its own. After that, `--strict` keeps them aligned. The README stays the source of the descriptions; the generator doesn't rewrite it.

## Determinism

Sorted iteration everywhere, a fixed float format for coordinates, `\n` line endings, no timestamps, no random ids, and assets inlined in a fixed order. `--check` builds in memory and compares bytes.

## Review decisions (2026-12-29)

- **Stable links:** source links use `[page] repo_url` and `ref` from `spec.toml` (fork: `https://github.com/ngallodev/subgen`, `dev`; changed to McCloudS for an upstream PR), never `git rev-parse HEAD`. Committing the page no longer changes its own content, and `--check` passes on a clean checkout. CI's `--check` forces a rebuild whenever `subgen.py` changes, so line numbers on `ref` stay right. A test runs `--check` on a clean committed tree.
- **Fingerprints cover helpers:** each skip check's fingerprint includes the bodies of the helper functions it calls, followed transitively within `subgen.py` (for check 4: `_target_subtitle_exists`, `subtitle_exists_in_language`, `has_internal_subtitle_in_language`, `has_external_subtitle_in_language`, `is_valid_subtitle_language`, `name_subtitle`). A change in any of them fails the build with E202 for every check that uses it. Admission gates get fingerprints the same way. The parity matrix adds cases at each helper boundary.
- **Dequeue recheck:** on `dev` the worker re-runs checks 1 and 4 via `_planned_subtitle_exists` before transcribing. The skip flow shows it as a separate step after the queue.

## Scope decisions (2026-12-29, user)

- **No JavaScript skip engine.** `checks.js` and the parity test are dropped. The static page carries the generated settings reference, the generated skip-rule chain (admission gates, `should_skip_file` checks, dequeue recheck), flows and FAQ. The exact "why was this file skipped" answer comes only from `GET /explain` on the page Subgen serves (`add-skip-explanation`). There is one decision engine, the Python code.
- **Fingerprints stay,** with a different job: they guard the hand-written `explain` text in `spec.toml`. When a check or one of its helpers changes, E202 asks for that text to be reviewed against the new source before the fingerprint is updated.
- **Findings trimmed:** codes collapse into a few categories: `code-link` (symbol, match or call missing), `skip-rules` (check added, changed or removed), `settings` (unclassified read, stale ignore), `readme` (default mismatch, missing or extra row) and `stale-page`. Each finding keeps its detailed where / expected / found / why / how-to-fix text. The agent prompt prints by default whenever the build fails; `--prompt-file` is dropped and `--strict` stays.

## Automation, no maintainer overhead (2026-12-29)

Goal: the explorer never asks a maintainer or an unrelated contributor to do anything.

- **The bot regenerates the page.** `.github/workflows/explorer_page.yml` runs on push to `main` and `dev` when `subgen.py`, `launcher.py`, `entrypoint.sh`, `README.md`, `language_code.py`, `docs/explorer/**` or `tools/explorer/**` change. It runs the build and commits `docs/subgen-explorer.html` as `github-actions[bot]` when it changed, with the same structure and loop guard as `template_changelog.yml` (`permissions: contents: write`; pushes made with `GITHUB_TOKEN` don't start workflows).
- **Drift never fails a PR.** There is no `--check` gate in CI. On pull requests, the same workflow runs the build in report mode and writes the findings and the agent prompt to the job summary (`$GITHUB_STEP_SUMMARY`), with exit code 0.
- **The page degrades instead of failing.** Findings that need hand-written text (a skip check or gate changed since its `explain` text was written, a new check with no text, a setting missing from the README) don't stop the build in bot mode (`--ci`). The page renders the code-derived parts, marks the affected item "explanation may be out of date — code changed since this text was written", and lists it in a "Needs review" section. Hard errors, meaning the extractor can't make sense of `subgen.py`, still exit non-zero.
- **Only extractor crashes are caught by the test suite.** `tests/test_explorer_build.py` runs the build in `--ci` mode as a subprocess and asserts it exits 0. The existing pytest job runs it automatically, and it fails only when the extractor itself breaks.
- **Lint coverage:** the existing ruff steps in `lint.yml` also cover `tools/` (and `subgen_api_key.py` in the auth stack).
- **Local use stays optional:** `--check` and `--strict` remain for anyone who wants them, along with the agent prompt. Nothing requires running them.

## Page feedback (2026-12-29, user)

- **Links point upstream:** `[page] repo_url = "https://github.com/McCloudS/subgen"`, `ref = "dev"`. The explorer stack doesn't modify `subgen.py`, so line numbers match upstream `dev` at the base commit, and the bot workflow keeps them current after merge.
- **"Used in" column, filled for every setting:** for each setting, extraction finds every function in `subgen.py`, `launcher.py` and `language_code.py` that reads its Python variable (an `ast.Name` load of the module global, or the in-function `os.getenv` itself). Each entry shows the function name, plus the skip check or gate id when the use is inside one, linked to the line. Settings read only at startup show the function that consumes them (for example `resolve_transcribe_backend`). More than five uses collapse into "N more", which expands.
- **Technical drill-down, derived from code only:** each settings row expands to show:
  - **Parsing:** env name, legacy alias, converter chain, and the exact default expression (source segment), linked.
  - **Uses:** for each use, the enclosing function with the first line of its docstring, and the exact source lines of the statement that reads the variable (the full `if` condition, assignment or call, via `ast.get_source_segment`, trimmed to 12 lines with a "show more" toggle), linked. For uses inside a skip check: the check id, the `logging.info` message, and that the branch returns skip.
  - **README text,** clearly labelled as the README description.

  No generated natural-language claims about behavior: the code excerpts are the technical explanation. They are deterministic and change only when the code does.
- **Skip-rule chain** nodes get the same drill-down: the full source of the check and its helpers, collapsible, with links.

## Revised scope (2026-12-29, user, supersedes "Scope decisions" and the bot-commit part of "Automation")

- **Published, not committed:** `docs/subgen-explorer.html` is not in git. `.github/workflows/explorer_page.yml` builds the page on push to `main`/`dev` and deploys it with `actions/upload-pages-artifact` + `actions/deploy-pages` (the maintainer enables Pages once: Settings → Pages → Source: GitHub Actions). On pull requests it builds in report mode and writes findings and the agent prompt to the job summary, never failing for drift. The Docker image builds its own copy at image build time (stdlib generator) for the served `/explorer`.
- **Single-page app:** one self-contained HTML file with hash routing (`#/overview`, `#/flows`, `#/skip-rules`, `#/simulator`, `#/check-a-file`, `#/settings`, `#/faq`). No framework, no network. A persistent header holds the tabs and a global search that jumps across tabs. Deep links and the back button work.
- **Simulator restored:** `checks.js` mirrors the skip rules, labelled on the page as a what-if tool, with `/explain` named as the exact answer for a real file.
  - **Parity test drives real code with real files:** `tests/test_explorer_parity.py` generates real media with ffmpeg (audio and subtitle streams with language tags and forced dispositions), creates real sidecar files in temp folders, and runs them through the real `gen_subtitles_queue` admission path with workers held. Nothing internal is patched; only the queue is observed. The JS side runs the same scenario description under node.
  - **Never blocks contributors:** each JS check carries the fingerprint it was written against. If the Python fingerprint differs, the page marks that check "may be out of date" in the simulator, and the parity test skips that check's scenarios with the reason. Parity is enforced only for checks whose JS and fingerprint were updated together.
- **"Check a real file" tab:** how to set a key (`subgen_api_key.py`), `curl` and PowerShell examples for `GET /explain` with the auth header, an annotated example response, and a pointer to the path checker at `http://<your-subgen>:9000/explorer`. The served variant renders the path checker there instead.
- **Flows:** the draft diagrams (startup and scan, watcher, admission/queue/worker, probe cache vs queue file) are rebuilt from `[[flow]]` entries in `spec.toml`. Each node has a `symbol` plus a `match` excerpt that the build validates, a hand-set grid position, and edges, some marked `calls = true` and checked against the AST. Scenario buttons highlight paths. Clicking a node opens the same code drill-down as the settings tab. A node whose anchor breaks is a `code-link` finding; in `--ci` mode it renders with a "may be out of date" mark.

PR stack: 1 extract-report → 2 spa (shell, settings, skip rules, Pages workflow) → 3 flows → 4 simulator (with parity) → 5 check-a-file + FAQ.

## Manual-only automation (2026-12-29, user, supersedes all earlier CI wording)

Documentation must never become a task for contributors, and nothing docs-related runs automatically.

- **The local script is the primary tool.** `python tools/build_explorer.py` writes `explorer.html` (git-ignored). `--serve [--port] [--host]` serves it, on 127.0.0.1 by default; `--host 0.0.0.0` shares it on a LAN with a warning. When findings fail the build it writes `explorer-fix-prompt.md` for an LLM, then the maintainer re-runs. `--test` runs ruff over `tools/`, the opt-in explorer tests and the build in one go.
- **The CI workflow is `workflow_dispatch` only.** The maintainer triggers "Explorer page" after a satisfactory local run. It lints `tools/`, runs the explorer tests, builds `--strict` and deploys to Pages. There are no push or PR triggers and no automatic summaries. `lint.yml` is unchanged.
- **Opt-in tests:** the explorer build and parity tests skip unless `SUBGEN_EXPLORER_TESTS=1`, so the normal pytest job never runs them.
- **The Docker image never fails because of docs:** the image build runs the generator with `--ci` and `|| true` (logging a line). When the file is absent, `/explorer` redirects (302) to the published upstream page.

## Audience switch (2026-12-29, user)

A persistent switch in the page header picks the audience: **End user** (the default) or **Developer**.

- **Developer** shows everything described above.
- **End user** shows what someone running Subgen needs: what each setting does and its default, why a file was or was not processed and how to change that, the simulator, "Check a real file", the FAQ and plain flow diagrams. It hides source links, line numbers, code excerpts, function names, fingerprints, the "Used in" column, the technical drill-downs, the needs-review list and build facts.
- **Data, not DOM hiding.** `tools/explorer/audience.py` builds `model["user"]` by allow-list from the developer model plus hand-written text, and the End user views read only that part. Wording that differs is written in `spec.toml`: `audience = "dev"` hides an item, `user_title` / `user_explain` / `user_label` replace developer wording, `fix` says how a user changes the outcome of a skip step, and `[user]` holds the overview text and each tab's introduction. Nothing is invented at render time.
- **Checked like the rest.** Every string in `model["user"]` passes a code-token check (no snake_case or CamelCase names from the code, no calls, no `module.attr`), and every setting it names must exist. A failure is an `audience` finding: it needs review, so `--ci` still builds, and the page shows a neutral placeholder instead of the text. README descriptions are the user documentation and are shown as written. Log lines are shown as the user sees them, with each value replaced by an ellipsis.
- **URL and persistence.** The mode is part of the address (`#/settings/QUEUE_FILE?mode=dev`; `?mode=` before the hash also works), then the last choice saved in `localStorage`, then End user. The address always carries the mode, so a link opens as it was shared. A link to something only Developer mode has (a developer-only tab, flow or step) switches to Developer mode and says so instead of failing.
- **Search** follows the mode: End user search covers settings, plain step titles, log lines and questions, never function names.
- **Tabs** declare their audience in `render.TABS`; a developer-only tab is left out of the tab bar in End user mode.

## Branch to build from (2026-12-29, user)

The spec `[page] ref` defaults to `main`. `--ref` and the workflow's `ref` input override that default for source links and the version note. The end user version note names the ref used.

## Skip logic calculator kept (2026-12-29, user)

`docs/skip-logic-calculator.html` stays in the repository, unchanged, and the README keeps its link to it next to the Logic Explorer. This overrides the earlier plan to remove it (proposal, task 2.4). Its rules are written by hand and are not checked against the code; the Simulator tab is the checked replacement. Removing it is left for a later change.
