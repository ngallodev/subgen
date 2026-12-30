# Generate an interactive logic explorer from the code

## Why

Users keep asking why a file was or wasn't transcribed, and which setting controls it. The repo's answers drift away from the code:

- `docs/skip-logic-calculator.html` re-implements the skip rules by hand in JavaScript and is already wrong. It treats embedded tracks as coverage under `SKIP_ONLY_SUBGEN_SUBTITLES`, which the code no longer does ([subtitle_exists_in_language](../../../subgen.py#L4166)). It also has no `IGNORE_FORCED_SUBTITLES`, no `SKIP_IF_NO_LANGUAGE_BUT_SUBTITLES_EXIST`, and doesn't know that translate mode forces English as the target language.
- The README skip table disagrees with the code. `SKIP_IF_INTERNAL_SUBTITLES_LANGUAGE` is documented with the default `eng`, but the code's default is empty. `SKIP_SUBTITLE_LANGUAGES` is described as an audio check, but it checks the languages of embedded subtitle streams. `SKIP_IF_TARGET_SUBTITLES_EXIST` is described as matching "auto-generated" subtitles, but it matches any subtitle unless `SKIP_ONLY_SUBGEN_SUBTITLES` is set. [Settings](../../../subgen.py#L248) · [should_skip_file](../../../subgen.py#L4016)
- The in-progress flowcharts (`docs/scan-queue-watcher-*.html`) are useful, but every box is placed by hand and the source references are typed line numbers, so they go stale on the next edit.

## What changes

- Add `tools/build_explorer.py`, a stdlib-only generator that writes `docs/subgen-explorer.html`, one self-contained page. It reads `subgen.py` with `ast`, the README settings tables, and a hand-written `docs/explorer/spec.toml`. Running it twice gives byte-identical output.
- The page has four parts: flow explorer, "will this file be skipped?" simulator, settings reference and FAQ.
- Every link from the docs to the code is checked at build time. If one breaks, the build fails with a detailed message and a ready-to-paste agent prompt that says how to fix it without hard-coding values or weakening the checks.
- Fix the README settings tables using the generator's mismatch report.
- Remove `docs/skip-logic-calculator.html`. Fold the useful content of the three flowchart drafts into `spec.toml`, then delete the drafts.

## Scope

- Docs and tooling only. `subgen.py` behavior does not change. If the generator finds a bug in the code, it is reported, never "fixed" to make the docs pass.
- Goes to the `ngallodev/subgen` fork first. The final target is `McCloudS/subgen` `docs/` if the maintainer wants it, so the generator stays stdlib-only and needs no Node in upstream CI.
- New capability `logic-explorer`.
