## 1. Extraction and README

- [ ] 1.1 `tools/explorer/extract.py`: settings (subgen.py, launcher.py, entrypoint.sh), skip checks with fingerprints, admission gates, extension tuples, `SKIP_MARKER`, README table rows.
- [ ] 1.2 `report.py` with finding codes, messages and the agent prompt; `--strict`, `--prompt-file`.
- [ ] 1.3 Run the README checks (W401–W403). Fix the README settings tables from the code in a separate commit, then confirm `--strict` reports no README findings.

## 2. Settings reference and skip simulator

- [ ] 2.1 `render.py` page shell (light/dark, no network), settings reference with search, groups, legacy aliases and the checks that read each setting.
- [ ] 2.2 Generated skip-rule chain from the extracted checks and gates, with fingerprint validation guarding the `explain` text. (The JS simulator and parity test were dropped by decision; per-file answers come from `/explain`.)
- [ ] 2.4 Remove `docs/skip-logic-calculator.html`. Deferred: kept for now (design.md, 2026-12-29).

## 3. Flows

- [ ] 3.1 Grid renderer: boxes, decisions, orthogonal edges, labels, scenario highlighting, node side panel with source link.
- [ ] 3.2 Move startup, watcher, admission/worker and storage content from the three drafts into `spec.toml` with `symbol`/`match` anchors and call edges; delete the drafts.

## 4. FAQ and check mode

- [ ] 4.1 Write FAQ entries tied to settings and symbols (skip reasons, sidecar name matching, forced subs, `.subgen_skip`, translate target, restart persistence, watcher settle and polling limits).
- [ ] 4.2 `--check` byte comparison; add the build check and parity test to fork CI (`lint.yml`/`test.yml`).
- [ ] 4.3 Read the route-to-auth-group table from `subgen.py` (from `add-api-key-auth`); show each endpoint's auth status in the settings reference; finding `E601 route-unclassified` for a FastAPI route in no group and not public.
- [ ] 4.4 Break each validation on purpose (rename a symbol, change a check, add a getenv, edit the README default) and confirm the message and agent prompt are clear enough to fix it. Then revert.

## Branch target and PR stack

All branches start from `dev` (`upstream/dev`, mirrored to the fork's `dev`), never `main`. Fork PRs target `dev` or the previous branch in the stack. Upstream PRs target `McCloudS/subgen` `dev`. Each PR in a stack must pass the full suite by itself, apart from failures already on `dev`, so a reviewer can merge any prefix of the stack.

Note: on `dev`, check 4 of `should_skip_file` lives in `_target_subtitle_exists()` and the worker rechecks checks 1 and 4 at dequeue (`_planned_subtitle_exists`). Extraction must follow that helper (fingerprint the helper body as part of check 4) and the flows need the dequeue recheck.

| # | Branch | Base | Contents |
| --- | --- | --- | --- |
| 1 | `explorer/1-extract-report` | `dev` | Extractor, uses, fingerprints, findings, agent prompt, spec.toml. |
| 2 | `explorer/2-spa` | 1 | SPA shell with hash routing and search, settings tab with Used in and drill-down, skip-rules tab, Pages workflow (no committed page), PR job summary, build test, ruff over tools/, README link, remove the calculator. |
| 3 | `explorer/3-flows` | 2 | `[[flow]]` spec entries ported from the drafts, grid renderer, scenarios, node drill-down, anchor validation. |
| 4 | `explorer/4-simulator` | 3 | `checks.js` with per-check fingerprints, simulator tab redesigned, real-media parity test that skips outdated checks. |
| 5 | `explorer/5-check-a-file-faq` | 4 | `/explain` how-to tab, FAQ tab. |
| 6 | `explorer/6-route-auth` | `dev`, opened only after `explorer/5` and `auth/1-api-key-core` have both merged |

Stacks stay independent: the explorer stack (1–5) never depends on the auth/force/explain stack. The two cross-links (`explorer/6`, `explain/3`) start from `dev` once both parents have merged, so neither stack waits on the other.

The README settings fix is a separate single PR, `docs/readme-settings` → `dev`.
