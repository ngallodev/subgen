## ADDED Requirements

### Requirement: Generated from code, deterministically

The explorer page SHALL be produced only by `tools/build_explorer.py` from `subgen.py`, `launcher.py`, `entrypoint.sh`, `README.md` and `docs/explorer/`. Two builds from the same inputs SHALL be byte-identical. Line numbers, defaults, setting names and skip-check order SHALL come from extraction, not from hand-written files.

#### Scenario: Stale committed page

- **WHEN** `--check` runs and the committed page differs from a fresh build
- **THEN** the tool exits non-zero, shows a short diff, and names the rebuild command

### Requirement: Every doc-to-code link is verified

Each flow node, FAQ entry and skip-check entry that names a symbol, code excerpt, call or setting SHALL be checked against the extracted code on every build.

#### Scenario: Code moved or renamed

- **WHEN** a referenced symbol, `match` excerpt or call no longer exists
- **THEN** the build fails with a finding that gives the spec location, what was expected, what was found, close matches, and fix options

#### Scenario: Skip rule changed

- **WHEN** a `should_skip_file` check is added, removed or changed
- **THEN** the build fails until the spec and the simulator logic cover it, and a changed check shows its old and new source

### Requirement: Actionable failure output

Any failing build SHALL end with a single agent prompt. The prompt lists the findings with locations and excerpts, the files that may be edited, the rules against hard-coding or weakening checks or changing `subgen.py` behavior, and the commands that must pass.

#### Scenario: Agent follows the prompt

- **WHEN** the prompt is given to an agent
- **THEN** the agent has what it needs to fix the spec, assets or README without editing the generated page or writing extracted values into the spec

### Requirement: One decision engine

The explorer SHALL NOT reimplement skip or admission rules in JavaScript. Per-file answers SHALL come from `GET /explain`.

#### Scenario: Interactive check

- **WHEN** a user asks why a file was skipped
- **THEN** the page served by Subgen calls `/explain`, and the static copy explains how to call it

### Requirement: README aligned with code

README settings defaults SHALL match the extracted defaults, and every setting the code reads SHALL be documented or explicitly ignored with a reason.

#### Scenario: Default drift

- **WHEN** a README default differs from the code
- **THEN** a warning names both values and lines, and `--strict` makes it an error
