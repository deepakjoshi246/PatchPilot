# Decision Log

## 2026-11-25 — Start from the newly created public repository

- **Context:** The selected workspace was empty and not a Git repository. The public `deepakjoshi246/PatchPilot` repository existed with only its starter README.
- **Decision:** Clone that repository into the empty selected workspace and keep the README; no existing project content was overwritten.
- **Reason:** This preserves the canonical GitHub origin and gives Phase 0 a clean, newly created project.

## 2026-11-25 — Preserve the specified modular-monolith architecture

- **Context:** The product and implementation blueprint specify Next.js, FastAPI, SQLite, and a separate Docker runner.
- **Decision:** No architecture deviation is approved at Phase 0.
- **Reason:** No evidence currently warrants changing the recommended boundaries or data store.

## 2026-11-25 — Kiro capabilities and integration boundary

- **Context:** Kiro 1.5.37 and its `kiro.kiro-agent` extension are installed. The bundled
  CLI version/help and extension manifest were inspected. The extension declares Spec
  Explorer and Steering views, spec review/create/update/navigation commands, steering
  create/refine commands, and a hooks UI command. The user supplied a Kiro Agent
  spec-refinement report and its updated files are present in the worktree.
- **Capability limitation:** The CLI supports editor/file actions, `--agents`, and
  extension management, but its help exposes no way to invoke the extension's spec,
  steering, or hooks commands. Computer Use found the Kiro window, but its accessibility
  tree contained no usable editor/agent controls and screenshot capture was unavailable.
- **Decision:** Record the Kiro Agent refinement as completed based on the user-supplied
  run report and the inspected on-disk changes. Keep hooks pending until they can be
  created through Kiro's supported Hooks UI and the generated configuration inspected.
  Do not guess hook schemas or claim hook creation. Do not plan any host-execution
  fallback for uploaded code.
- **Impact:** Spec content has been refined and cross-checked; hook generation remains
  unverified. Docker-backed runner work and execution validation are blocked until Docker
  or an equivalent approved isolated runner is available.

## 2026-11-25 — Phase 0 spec refinement and source cross-check

- **Context:** The project owner supplied the three master documents as files outside
  the repository. A Kiro Agent refinement report was shared in chat, and its updated
  requirements, design, and tasks files were confirmed in the worktree.
- **Correction:** An earlier refinement note incorrectly called the master documents
  missing blockers because they were not located inside the repository. They exist as
  external source references, have now been read and cross-referenced, and do not block
  Phase 2.
- **Decision:** Keep the `.kiro/` artifacts at repository root; do not copy private
  Downloads files or local machine paths into the public repository. Do not claim that
  native Kiro hook UI actions ran. Hook creation remains pending the Kiro Hooks UI.
- **Cross-check corrections:** The master documents clarify `confidence` as the
  `low | medium | high` label; Proof Cards are required for every reportable outcome,
  not only `VERIFIED`; tests' logs are hashed per phase; retry/immutable attempt history
  is P1; the source docs make no claim that these hashes are digital signatures.
  Requirements/design were updated to reflect these details, make the unreproduced
  baseline an explicit `NEEDS_REVIEW` condition, define verdict precedence, and avoid
  implying an unspecified authentication mechanism.
- **Environment:** Docker is unavailable on `PATH`; implementation and validation of
  isolated execution remain blocked until a safe Docker runner is available.

## Phase 3A — Workspace upload and source snapshots

- **Authentication decision:** The project owner selected a workspace-scoped bearer
  capability for the initial API. `POST /api/workspaces` returns a cryptographically
  random token once; only its SHA-256 hash is persisted, and the token is required to
  upload to that workspace. This is a capability, not user identity or account
  authentication.
- **Archive limits:** Defaults are 25 MiB compressed, 250 MiB expanded, 5,000 ZIP
  entries, 20 path components, 240 UTF-16 code units per path, and a 100:1 compression
  ratio. Byte, entry, depth, and ratio limits are configurable through environment
  variables.
- **Link handling:** ZIP link/special-file metadata is rejected. Standard ZIP entries do
  not encode filesystem hard-link identity; extraction creates independent regular files
  and never recreates links.
- **Storage:** Uploads are streamed to a temporary directory under `WORKSPACE_ROOT`,
  validated before extraction, and moved to a workspace/snapshot-specific path. Only one
  source snapshot is allowed per workspace; subsequent uploads are rejected.
- **Validation:** `python scripts/run_checks.py backend` passes: Ruff, Ruff format check,
  strict mypy, and 20 pytest cases, including upload authorization, archive rejection
  paths, snapshot hashing, and database-enforced immutability. The CI workflow YAML parses.
- **Limitations:** The browser UI does not yet create workspaces or upload ZIP files.
  Rate limiting, token rotation/revocation, and public-deployment authentication remain
  unimplemented; do not expose this prototype publicly.

## Phase 3B — Project detection and repair intake

- **Detection:** ZIP inventory recognizes Python manifests (`pyproject.toml`, `setup.py`,
  `requirements.txt`) and Node `package.json`, plus colocated package-manager lockfiles.
  Candidate test commands are returned as data with manifest evidence; nothing executes
  during detection. Only `python -m pytest` is currently allowlisted; other suggestions
  require confirmation.
- **Intake:** Authenticated `POST /api/workspaces/{id}/runs` requires an existing
  immutable source snapshot and records a bounded context bundle with the `RepairRun`.
  The context prioritizes report-mentioned paths, limits file count/per-file/total bytes,
  excludes common credential file names, and redacts common key/token patterns. Stored
  issue and trace fields are the redacted, bounded forms, not the raw request values.
- **Safety limitation:** Pattern-based redaction is best-effort and cannot guarantee that
  all secrets are detected. Users must remove sensitive data before upload. Context
  excerpts and issue text are untrusted data; the bundle carries an explicit trust
  boundary notice. No uploaded command or source code is executed.
- **Schema compatibility:** SQLite startup adds Phase 3B columns to an existing Phase 2
  database without replacing existing workspace or run rows.
- **Validation:** `python scripts/run_checks.py backend` passes Ruff, Ruff format check,
  strict mypy, and 28 pytest cases, including manifest/lockfile detection, command
  confirmation flags, authenticated run intake, byte limits, redaction, and migration
  from the pre-Phase-3B SQLite schema.

## Phase 3C — Typed deterministic provider pipeline

- **Interface:** Added typed Pydantic stage inputs/outputs and an asynchronous
  `ProviderInterface` protocol for Inspector, Analyst, Planner, Reviewer, and Test
  Strategist stages.
- **Mock behavior:** The deterministic mock uses checked-in fixture data and labels every
  output. It deliberately does not claim to diagnose code or propose a usable patch;
  its Reviewer emits a blocking flag. Phase 5's demo fixture will enable demo-specific
  fixture outputs, without changing the rule that mock results cannot authorize approval
  or execution.
- **Orchestration:** `POST /api/workspaces/{id}/runs/{run_id}/pipeline` executes stages in
  order, validates each response before advancing, and persists each stage status/output.
  Timeouts, unavailable-provider errors, and schema-invalid responses fail the run with
  structured error codes; no invalid output is persisted or passed downstream.
- **Compatibility:** Added `PipelineStage` storage and migrated existing SQLite runs with
  the provider-mode column.
- **Validation:** `python scripts/run_checks.py backend` passes Ruff, Ruff format check,
  strict mypy, and 33 pytest cases, including full mock flow, provider timeout,
  unavailability, invalid early/late outputs, no later-stage execution after failure,
  and existing-schema migration.

## Phase 3D — Patch validation and explicit review

- **Patch contract:** Accept only the exact diff emitted by a completed Planner stage.
  Unified-diff headers/hunks are parsed and checked against the immutable snapshot before
  the proposal is stored. The parser shares the archive's portable path rules, rejects
  binary/unsupported/unsafe or non-applicable changes, and never writes an invalid diff
  into the database. Diff request limit is 500,000 characters; supported changed source
  files are capped at 1 MiB for validation.
- **Risk analysis:** Persist and return flags for detected secrets (reject without
  storing the diff), dependency-manifest changes, more than 10 changed files, and new
  executable/configuration files. Blocking flags prevent approval.
- **Approval/rejection:** Workspace-authorized approve/reject endpoints persist a
  `ReviewEvent` and make rejected runs terminal. Approval requires a valid patch and a
  ready, non-blocked reviewer result; it applies the patch to a separate working copy
  outside the immutable snapshot. No project code or command is run.
- **Current mock gate:** The default mock Planner has an empty diff and Reviewer output
  blocks approval, so no mock-generated patch can be approved. A non-mock Planner is not
  configured yet; this API path is exercised with a controlled test provider only.
- **Validation:** `python scripts/run_checks.py backend` passes Ruff, Ruff format check,
  strict mypy, and 43 pytest cases, including traversal/binary/secret/type rejection,
  dependency/broad-edit/script flags, context mismatch, approval/rejection, and proof
  that only the working copy changes.

## Phase 3E — Runner remains disabled pending Docker

- **Hard gate:** Docker is not installed or available on `PATH` in this environment.
  The runner reports `execution_enabled: false` and explicitly states that no host
  fallback exists. No uploaded code or test command was executed.
- **Image hardening:** Updated the runner image definition to run as an unprivileged
  service user. This source change is not an image-build or isolation verification.
- **Pending:** Docker job schema, disposable test-container lifecycle, CPU/memory/PID and
  wall-clock enforcement, output capping/redaction, cleanup, container integration tests,
  and Compose startup remain unchecked until Docker is available.
- **Validation:** `python scripts/run_checks.py runner` passes Ruff, Ruff format check,
  strict mypy, and its health test. Docker image build and Compose validation were not run.
