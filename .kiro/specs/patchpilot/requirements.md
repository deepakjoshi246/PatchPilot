# PatchPilot Requirements

> **Phase 0 refinement — 2026-11-25.**
> Cross-referenced against the three source documents supplied by the project owner on
> 2026-11-25. They are source references outside the repository, not missing project
> files; their absence from the repository is not a Phase 2 blocker.

---

## Goal

Deliver an inspectable, evidence-driven first repair attempt for a reproducible software
bug. A suggestion is not a verified repair unless backend policy sees the required tests,
all required evidence hashes, explicit user approval, and no blocking condition.

The primary product deliverable is the **Proof Card** — a backend-computed, hash-backed
record of every check and artifact that contributed to or blocked a verdict. Hashes
provide artifact-integrity evidence; they are not a digital signature or proof of
semantic correctness.

## User and scope

Primary user: an individual developer or small engineering team with a bug report, stack
trace, failing test, or reproduction step.

MVP supports ZIP upload, Python/Node projects, a deterministic mock provider, explicit
patch approval, isolated Docker test execution, and a Proof Card. Public GitHub HTTPS
import and a real AI provider are optional later capabilities.

---

## Functional requirements and acceptance criteria

### R1 — Workspace creation and upload

**R1.1** — **Given** a user starts a workspace, **when** they provide a supported ZIP
within configured limits, **then** the API stores an immutable source snapshot, returns a
workspace identifier and file inventory, and records a SHA-256 snapshot hash.

**R1.2** — **Given** an archive contains traversal sequences (`../`), absolute paths,
symbolic links, hard links, device files, excessive compressed-to-expanded ratio
(archive bomb), excessive file count, or excessive path depth, **when** it is uploaded,
**then** extraction is rejected, no file is written outside the workspace directory, and
the reason is returned to the caller.

**R1.3** — **Given** a ZIP exceeds the configured compressed-byte limit, expanded-byte
limit, file-count limit, or path-depth limit, **when** it is uploaded, **then** the
archive is rejected before full extraction with an explicit limit-exceeded reason.

**R1.4** — **Given** a workspace is successfully created, **when** the source snapshot is
stored, **then** no subsequent API operation may overwrite or delete the original source
files; approved patches are applied only to a separate working copy.

### R2 — Project inventory and test suggestions

**R2.1** — **Given** an uploaded project contains a supported Python manifest
(`pyproject.toml`, `setup.py`, `requirements.txt`) or Node manifest (`package.json`),
**when** inventory completes, **then** PatchPilot reports the detected stack, package
manager, and suggests candidate test commands together with the manifest evidence used for
detection.

**R2.2** — **Given** a suggested test command is not on the backend safe allowlist,
**when** it is surfaced to the user, **then** the UI requires explicit user confirmation
before that command is eligible for execution, and the backend does not execute it without
that confirmation record.

**R2.3** — **Given** no supported manifest is found, **when** inventory completes, **then**
PatchPilot reports an unsupported or unknown stack and does not guess test commands.

### R3 — Bug intake and diagnosis

**R3.1** — **Given** a workspace exists, **when** the user submits a bug description and
optional stack trace, test name, or reproduction step, **then** a repair run is created in
`created` state and project context is bounded (not the full repository) and
secret-redacted before any provider call.

**R3.2** — **Given** the provider interface returns a diagnosis, **when** the backend
accepts it, **then** the response is validated against the typed `Diagnosis` schema and
the record includes: summary, root-cause hypothesis, assumptions, unknowns,
`confidence: low | medium | high`, and source evidence references with paths and line
ranges where available.

**R3.3** — **Given** the provider is unavailable, times out, or returns a response that
fails schema validation, **when** the diagnosis stage runs, **then** the run transitions
to `failed` with an explicit reason; no partial or malformed diagnosis record is persisted
as valid; no unvalidated model output influences a subsequent stage.

**R3.4** — **Given** source files, issue text, or stack traces contain content that
resembles prompt-injection instructions, **when** context is built for the provider, **then**
that content is treated as data only and cannot override system or backend policy.

### R4 — Patch proposal and review

**R4.1** — **Given** a valid diagnosis, **when** the planner stage produces a patch,
**then** PatchPilot presents: the unified diff, list of changed files with addition and
deletion counts, the test plan, and risk flags; the user can approve or reject before any
further action.

**R4.2** — **Given** no explicit user approval record exists for the current patch
revision, **when** execution is requested or a patch application is attempted, **then**
both are refused and the run remains in `awaiting_review` state.

**R4.3** — **Given** a proposed patch contains traversal paths, binary content, file
types not on the allowlist, or a structurally invalid unified diff, **when** patch
validation runs, **then** the patch is rejected, the run transitions to `failed`, and no
file in the source snapshot is modified.

**R4.4** — **Given** a patch diff includes changes that match secret patterns, modify
dependency manifests, touch more than a configured threshold of files, or add executable
or configuration scripts, **when** risk analysis runs, **then** those conditions are
recorded as risk flags and surfaced to the user before approval is possible.

### R5 — Isolated test execution

**R5.1** — **Given** a user-approved, policy-valid patch and an available safe Docker
runner, **when** required checks begin, **then** the runner starts a disposable container
that meets all of the following: non-root user, network disabled by default, CPU limit,
memory limit, PID limit, wall-clock timeout, read-only mount for the source snapshot,
separate writable output volume, dropped Linux capabilities, `no-new-privileges` flag set,
and no mount of the Docker socket, host home directory, SSH material, cloud credentials,
or API key files.

**R5.2** — **Given** Docker isolation cannot be established or the runner process
determines safe isolation is unavailable, **when** execution is requested, **then**
execution is disabled with an explicit, user-visible reason; no fallback to running
uploaded code in the API process or directly on the host occurs under any circumstance.

**R5.3** — **Given** execution finishes or the wall-clock timeout is reached, **when** the
runner reports results, **then** the following are persisted: exit code, exact command
string, duration in milliseconds, timeout flag, and bounded output (capped at a configured
byte limit, with any secret-pattern matches redacted). Container and temporary volumes are
destroyed after results are recorded.

**R5.4** — **Given** package install or lifecycle scripts are present in the uploaded
project, **when** the runner starts, **then** those scripts are not executed automatically;
only the explicitly approved test command runs.

### R6 — Deterministic verdict and Proof Card

**R6.1 — NEEDS_REVIEW conditions** — **Given** any of the following: the patch has not
been approved or has not been applied cleanly, the runner is unavailable, the baseline execution record is absent or does
not reproduce the original failure, any required execution is absent or timed out, a
blocking risk flag is present, or a required evidence hash is absent,
**when** verdict policy runs, **then** the verdict is `NEEDS_REVIEW` and the specific
blocking reason is recorded and visible. A passing baseline is not a reproduced failure.
Patch-validation or provider-stage failure takes precedence over the unapproved-patch
condition and produces `FAILED`.

**R6.2 — FAILED conditions** — **Given** patch validation or a provider stage has failed, or a required
targeted-test or regression-test execution recorded a non-zero exit code, **when** verdict
policy runs, **then** the verdict is `FAILED` with the specific failing check identified.

**R6.3 — VERIFIED conditions** — **Given** all of the following are simultaneously true:
the patch is approved, patch validation passed, the baseline failure was reproduced
(non-zero exit before patch), the targeted test passed after patch (zero exit), the
configured regression suite passed after patch (zero exit), the patch applied cleanly,
no blocking risk flag is present, and the evidence manifest records the SHA-256 of the
source snapshot, patch, redacted test log for each required phase, and report payload,
with a detached SHA-256 hash of the canonical manifest also recorded,
**when** verdict policy runs, **then** the verdict may be `VERIFIED` and a Proof Card is
generated. After approval and completion of the required executions, a completed
non-zero targeted/regression result takes precedence over risk flags or hash omissions
and produces `FAILED`; an unapproved patch, unavailable runner, missing/timed-out
execution, or unreproduced baseline produces `NEEDS_REVIEW`.

**R6.4 — Proof Card content** — **Given** any repair reaches a reportable outcome,
**when** the Proof Card is built, **then** it contains: the original failure or
reproduction details; root-cause hypothesis with source paths/line ranges; proposed
unified diff, changed-file list, and summary; before/after commands, exit codes, durations,
and redacted output; regression results and changed-file coverage when available; risk
flags and limitations; verdict and exact reasons; evidence manifest and hashes; run and
workspace identifiers; timestamp; verdict-policy version; and report-schema version.
Missing or skipped evidence is shown explicitly for `NEEDS_REVIEW` and `FAILED` outcomes.

**R6.5 — Canonical hashing** — **Given** the same manifest inputs, **when** they are
serialized as UTF-8 JSON with recursively sorted keys and no insignificant whitespace,
then SHA-256 of those canonical bytes is identical regardless of map insertion order.
The manifest includes the source snapshot hash, patch hash, per-phase redacted test-log
hashes, commands and exit codes, UTC timestamps, runner image tag/digest when available,
verdict-policy version, and report-schema version. The manifest hash is computed over
those canonical manifest bytes and stored separately; it is not embedded in the manifest
itself. The report payload hash excludes its own hash field, the detached manifest hash,
and the manifest's `report_hash` slot. The resulting report payload hash is then placed in
that slot before computing the detached manifest hash, avoiding a circular dependency.

**R6.6 — Mock-mode labelling** — **Given** the deterministic mock provider is active,
**when** any stage output or Proof Card is displayed, **then** every screen and artifact
clearly labels the result as mock/demo output and distinguishes it from a real-provider
run.

### R7 — Artifact access

**R7.1** — **Given** a user requests a run artifact, **when** the request is authorized
and the artifact is on the allowlist (patch diff, redacted log, report JSON, evidence
manifest, repaired ZIP), **then** the API returns the artifact with a correct content-type
and no host file-system path in the response.

**R7.2** — **Given** an artifact is missing, belongs to a different workspace, or is not
on the allowlist, **when** it is requested, **then** the API returns a structured error
(404 or 403 as appropriate) and discloses no host path, internal identifier, or data from
any other workspace.

### R8 — Honest demo mode (bundled fixture)

**R8.1** — **Given** the bundled known-bug Python fixture is selected in deterministic
mock mode, **when** the full workflow runs, **then**: mock mode is labelled on every
screen, baseline and post-patch test commands actually execute inside the isolated Docker
runner, and the Proof Card is built from those actual execution records rather than
hardcoded values.

**R8.2** — **Given** the fixture's regression test is unrelated to the seeded bug,
**when** the post-patch regression run executes, **then** it passes with zero exit code
and its result is recorded as a separate evidence item in the Proof Card.

### R9 — Retry and history

**R9.1 (P1)** — **Given** a repair run reaches a terminal state (`verified`, `failed`,
`needs_review`, or `rejected`), **when** the user initiates a retry, **then** a new
`RepairRun` record is created for the same workspace rather than mutating the terminal
run; prior evidence records are not altered.

**R9.2** — **Given** a workspace has more than one repair run, **when** the user views the
history screen, **then** all runs are listed with their terminal state, timestamp, and a
link to the full Proof Card or failure report.

### R10 — API contracts and state transitions

**R10.1** — **Given** a client submits a request to any API endpoint, **when** the payload
does not conform to the declared request schema, **then** the API returns a structured
validation error (422) with field-level detail and no stack trace or internal path.

**R10.2** — **Given** a run is in a terminal state (`verified`, `failed`, `needs_review`,
`rejected`),
**when** any API operation attempts to mutate that run's status or evidence, **then** the
API rejects the operation with an explicit invalid-transition error.

**R10.3** — **Given** an API request targets a workspace-scoped resource outside the
requester's authorized workspace scope, **when** access is checked, **then** it is
rejected before workspace data or artifacts are returned. The concrete authentication
mechanism is a deployment decision and must not be implied by this requirement.

---

## Non-functional requirements

**NFR-1 — Input validation:** Every model and API input is validated against a typed
Pydantic schema before use; schema violations return structured errors with field-level
detail.

**NFR-2 — Immutability:** Uploaded source is immutable; patches are applied only to
working copies.

**NFR-3 — Secrets:** Provider API keys and other secrets are stored in environment
variables only and never written to SQLite, logs, or error responses.

**NFR-4 — Logging:** Use structured logs with request IDs; redact secret patterns; never
log host file-system paths or workspace-scoped data to a shared output.

**NFR-5 — Quotas and rate limits:** Enforce per-workspace upload quotas and per-IP/session
request rate limits; configure strict CORS before public deployment.

**NFR-6 — Accessibility:** UI is keyboard-navigable with visible focus states; status
meaning is never conveyed by color alone; reduced-motion support is provided.

**NFR-7 — No silent success:** UI shows backend-driven status only; loading, empty, error,
timeout, retry, and skipped-check states are always represented; no fabricated live metrics
or hardcoded success states appear in the normal workflow.

---

## Explicit non-goals

- Automatic push, merge, or deployment of any patch.
- Private-repository import or sending private code to an external model without explicit
  user consent.
- Formal proof of program correctness.
- Guaranteed vulnerability detection.
- Universal language or build-system support.
- Any code execution that is not gated by explicit user approval and Docker isolation.
- Running uploaded code in the API process or falling back to host execution.
