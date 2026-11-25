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
