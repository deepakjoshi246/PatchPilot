# PatchPilot Delivery Checklist

> **Phase 0 refinement — 2026-11-25.**
> Tasks are ordered within phases. Each checkbox is verifiable before marking complete.
> Phase transitions require a runnable state and no unresolved P0 blocker.
>
> The three source documents supplied by the project owner are maintained outside this
> repository and were cross-referenced on 2026-11-25. Their absence from the repository
> is not a blocker.

---

## Phase 0 — Inspect and plan

- [x] Inspect the workspace and confirm whether existing work would be overwritten.
- [x] Confirm repository status, runtime versions, package-manager availability, Docker,
      and installed Kiro capabilities.
- [x] Inspect Kiro 1.5.37 bundled CLI help and native agent-extension command/view
      declarations.
- [x] Establish the public repository in the selected empty workspace.
- [x] Create root `.kiro/` steering and spec artifacts.
- [x] Record environment constraints and architecture decisions in `docs/decision-log.md`.
- [x] Cross-reference the three supplied source documents; update
      requirements and design to correct scope, Proof Card, confidence, and verdict details.
- [x] Refine requirements and design with Kiro Agent; user-provided run report and
      resulting workspace files reviewed. Native IDE command invocation is not
      independently observable from this assistant session.

---

## Phase 1 — Kiro project artifacts (spec content refined; hooks pending)

- [x] Create product, architecture, security, and quality steering documents.
- [x] Create requirements with acceptance criteria (R1–R10 + NFRs).
- [x] Create design with data flow, state machine, verdict policy, evidence service,
      provider interface, runner contract, and UI specification.
- [x] Create ordered delivery checklist.
- [x] Review Kiro Agent's spec-refinement output against the source documents and correct
      discrepancies (the original report incorrectly treated Downloads files as missing).
- [ ] Use Kiro's Hooks UI to create supported hook files and inspect the generated
      configuration if IDE interaction becomes available; do not guess schemas or event
      names. Otherwise use the runnable scripts added in Phase 2.
- [x] Document Kiro Agent usage and the exact hook/UI limitation in
      `docs/decision-log.md`.

---

## Phase 2 — Scaffold and quality gates

- [x] Confirm the three source documents have been cross-referenced; they are external
      source references, not missing project inputs.
- [x] Create the repository layout:
      `apps/web`, `services/api`, `services/runner`, `packages/contracts`,
      `fixtures/demo-python-bug`, `docs`, `scripts`, `tests`.
- [x] Scaffold Next.js / TypeScript frontend (`apps/web`) with App Router and Tailwind.
- [x] Scaffold FastAPI / Pydantic backend (`services/api`) with database-backed health.
- [x] Establish initial SQLite schema and startup initialization; add feature-specific
      repository boundaries with their data-access tasks.
- [x] Scaffold separate runner service with health endpoint and execution explicitly
      disabled until isolated execution is implemented.
- [x] Add Docker Compose configuration for `api`, `web`, and `runner` services.
- [x] Add formatters (Ruff, Prettier), linters (Ruff, ESLint), and type checks
      (mypy, `tsc --noEmit`).
- [x] Add runnable scripts for formatting/linting, backend tests, and frontend
      typecheck/tests so quality gates remain available if Kiro hooks cannot be configured.
- [x] Add backend test runner (pytest), frontend unit runner (Vitest), and Playwright
      smoke test.
- [x] Add `.env.example` with all required variable names and no real values.
- [x] Add `.gitignore` covering Python, Node, SQLite, and environment files.
- [x] Add MIT `LICENSE` file.
- [x] Add setup-focused `README.md` with prerequisites, local-run instructions, and
      Docker requirement for execution.
- [x] Add CI configuration (GitHub Actions or equivalent) that runs format/lint/type
      check and tests without executing untrusted project code outside isolation.
- [x] Verify API and runner health endpoints with tests; confirm formatter, linter,
      type checks, frontend unit tests, production build, and browser smoke test pass.
- [ ] Verify a Docker Compose clean start; Docker is unavailable in the current
      environment, and the runner intentionally reports execution disabled.

---

## Phase 3A — Workspace and upload

- [x] `POST /api/workspaces` — create workspace and return a workspace-scoped bearer
      capability once; store only its hash.
- [x] `POST /api/workspaces/{id}/upload` — stream ZIP content with compressed-byte limit,
      expanded-byte limit, entry-count limit, and path-depth limit.
- [x] Reject absolute paths, traversal sequences (`../`), links, device files, ambiguous
      paths, unsupported compression, and archive-bomb expansion ratios.
- [x] Extract safely into a staged directory and atomically store it under the workspace;
      verify no file lands outside the snapshot directory.
- [x] Generate immutable `SourceSnapshot` with file manifest and SHA-256 archive hash;
      reject subsequent source uploads.
- [x] Unit tests: traversal/link rejection, bomb rejection, limit enforcement, bearer
      authorization, happy path, and immutability after creation.

---

## Phase 3B — Detection and bug intake

- [x] Detect `pyproject.toml`, `setup.py`, `requirements.txt` → Python stack.
- [x] Detect `package.json` → Node stack.
- [x] Return candidate test commands with the specific manifest file as evidence.
- [x] Mark commands outside the safe allowlist as `requires_confirmation: true`.
- [x] Validate selected suggestions against workspace inventory and require explicit
      confirmation for commands outside the safe allowlist; persist the selection and
      carry it forward to retry attempts. Commands remain unexecuted.
- [x] `POST /workspaces/{id}/runs` — create `RepairRun` from bug description, optional
      trace, test name, reproduction.
- [x] Context builder: select bounded relevant snippets, apply secret-pattern redaction,
      return bounded context bundle.
- [x] Unit tests: detection for each supported manifest, allowlist enforcement, context
      bounding, secret redaction.

---

## Phase 3C — Provider pipeline (five stages)

Each stage is a separate, independently testable unit:

- [x] **Provider interface** — define `ProviderInterface` Protocol with typed input/output
      Pydantic models for all five stages.
- [x] **Deterministic mock provider** — implement all five stages returning fixture-based
      outputs; clearly label all outputs as mock.
- [x] **Inspector stage** — classify bug category, affected files, severity; validate
      output schema; on failure transition run to `failed`.
- [x] **Analyst stage** — root-cause hypothesis, assumptions, unknowns, confidence label
      `low | medium | high`;
      validate; on failure → `failed`.
- [x] **Planner stage** — produce minimal unified diff and test plan; validate; on failure
      → `failed`.
- [x] **Reviewer stage** — produce risk flags (secrets, broad edits, dependency changes,
      executable additions); validate; on failure → `failed`.
- [x] **Test Strategist stage** — produce baseline, targeted, regression commands; validate
      against safe allowlist; on failure → `failed`.
- [x] **Orchestrator** — run stages in sequence; persist `PipelineStage` record for each;
      malformed or timed-out provider output cannot advance to the next stage.
- [x] **Nebius provider** — use the OpenAI-compatible API, discover model IDs from the
      provider catalog, validate typed outputs, and preserve mock mode.
- [x] Keep Inspector and Test Strategist deterministic; use Nebius for diagnosis and
      planning, and call Reviewer only when deterministic risk analysis requires it.
- [x] Persist per-attempt provider/model, token usage when available, latency, status,
      workspace, run, and stage metadata without prompts or source content.
- [x] Enforce at most two retries per provider request and three repair attempts per issue.
- [x] Unit tests: each stage happy path, schema-invalid response → `failed`, timeout →
      `failed`, partial output does not influence subsequent stage.
- [ ] Replace the deliberately non-actionable mock outputs with demo-fixture-specific
      outputs when the Phase 5 fixture is added; mock mode must remain visibly labelled
      and blocking for patch approval.

---

## Phase 3D — Patch review

- [x] Parse unified diff; extract changed file list with addition/deletion counts.
- [x] Reject: traversal paths in diff headers, binary patches, file types not on
      allowlist, structurally invalid diff.
- [x] Risk analysis: flag secret patterns, dependency manifest changes, files-changed
      count exceeding threshold, executable or config script additions.
- [x] `POST /runs/{id}/approve` — record explicit approval event with timestamp.
- [x] `POST /runs/{id}/reject` — record rejection; run transitions to `rejected` (terminal).
- [x] Applying a patch or starting execution without approval record returns 409.
- [x] Apply approved patch to working copy only; source snapshot unchanged.
- [x] Unit tests: traversal rejection, binary rejection, risk flag detection, no-approval
      guard, working-copy isolation.

---

## Phase 3E — Runner

> Docker is not installed or available on `PATH` in the current environment. The runner
> stays disabled with no host fallback; image build, container isolation, and execution
> tests remain pending until Docker is available for verification.

- [ ] Build non-root runner Docker image with minimal OS surface.
- [ ] Runner job schema: `RunnerJob` with command, paths, timeout, memory, CPU quota,
      PID limit.
- [ ] Container configuration: non-root user, `--network=none`, `--memory`, `--cpus`,
      `--pids-limit`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, read-only
      source mount, separate writable output volume.
- [ ] Never mount: Docker socket, host home, SSH material, cloud credentials, API keys.
- [ ] Never auto-execute package install or lifecycle scripts.
- [ ] Supervise wall-clock timeout; kill container on expiry; set `timed_out=true`.
- [ ] Record `TestExecution`: exit code, command, duration ms, timeout flag, bounded
      output (capped, secret-pattern redacted).
- [ ] Destroy container and temp volumes after results are recorded.
- [ ] If Docker is unavailable: return structured error; API sets execution disabled;
      no host-fallback path exists.
- [ ] Unit tests: isolation config assertions, timeout handling, output capping,
      redaction, cleanup verification, Docker-unavailable path.

---

## Phase 3F — Verdict policy and Proof Card

- [x] Implement deterministic verdict policy table (12-condition priority order from
      design) with no model input.
- [x] Unit tests covering every branch:
      - Unapproved patch → `NEEDS_REVIEW`
      - Patch validation failed → `FAILED`
      - Runner unavailable → `NEEDS_REVIEW`
      - Baseline absent or timed out → `NEEDS_REVIEW`
      - Baseline did not reproduce failure → `NEEDS_REVIEW`
      - Targeted absent or timed out → `NEEDS_REVIEW`
      - Regression absent or timed out → `NEEDS_REVIEW`
      - Targeted exit ≠ 0 → `FAILED`
      - Regression exit ≠ 0 → `FAILED`
      - Blocking risk flag → `NEEDS_REVIEW`
      - Any hash absent → `NEEDS_REVIEW`
      - All clear → `VERIFIED`
- [x] Property test: for any combination of missing/failed/timed-out required evidence,
      `VERIFIED` is never produced.
- [x] Evidence service: canonicalize manifest JSON (recursively sorted keys, no
      insignificant whitespace, UTF-8); compute source, patch, per-phase log, report,
      and detached manifest SHA-256 values without a circular dependency.
- [x] Proof Card builder: assemble `ProofReport` with all required fields; hash the report
      payload before inserting its hash into the manifest, then hash the detached manifest.
- [x] Canonical hash stability test: same inputs in different insertion order produce
      identical hash.
- [x] `GET /runs/{id}/proof-card` — return `ProofReport`; enforce workspace-scoped
      authorization.
- [x] Allowlisted artifact endpoints: patch diff, redacted log, report JSON, evidence
      manifest, repaired ZIP; workspace-scoped; no host paths in response.

---

## Phase 3G — API contracts and state enforcement

- [ ] Every request schema validated by Pydantic; schema violation returns 422 with
      field-level detail and no stack trace.
- [ ] State transition guard: terminal-state mutation returns 409 with reason.
- [ ] Enforce the configured workspace-scoped authorization mechanism on every
      workspace-scoped request before data access; choose/document the concrete
      authentication mechanism before public deployment.
- [ ] Integration test: full workspace-upload → bug-intake → pipeline → approval →
      runner → Proof Card flow with mock provider.
- [ ] Integration test: each rejection path (bad ZIP, no approval, failed stage,
      invalid patch, runner unavailable).

---

## Phase 4 — Product experience (frontend)

- [ ] Landing screen: clearly labelled sample Proof Card, feature list, ZIP upload CTA.
- [ ] Workspace creation / upload screen: file picker, progress, error handling.
- [ ] Workspace overview: file inventory, detected stack, test commands, confirmation
      prompt for non-allowlist commands.
- [ ] Repair timeline: per-stage status pills (text + icon, not color alone), evidence
      list, provider-stage outputs.
- [ ] Patch review: unified diff viewer, risk flags with severity, approve / reject
      controls; no action possible without explicit approval.
- [ ] Proof Card screen: verdict badge, mock/real label, snapshot/patch/per-phase-log/
      report/manifest hash evidence, policy/schema version, check matrix, download links.
- [x] Repair history screen: list of runs for a workspace with status, timestamp,
      retry actions, and links to available Proof Cards.
- [ ] All backend-driven status labels; loading, empty, error, timeout, retry, and
      skipped-check states present for every data-dependent component.
- [ ] Visible mock/demo banner when deterministic mock provider is active.
- [ ] Keyboard navigation, visible focus states, reduced-motion support.
- [ ] Frontend component tests: timeline rendering, approval/reject flow, Proof Card
      hash display, mock banner visibility, accessible labels.

---

## Phase 5 — Demo and benchmark

- [ ] Create `fixtures/demo-python-bug/`: seeded Python bug, targeted failing test,
      separate regression test unrelated to the bug.
- [ ] Confirm baseline run produces non-zero exit on the fixture.
- [ ] Run the full workflow with mock provider and isolated runner; capture actual
      execution records.
- [ ] Build Proof Card from real execution records (not hardcoded values); verify
      `VERIFIED` verdict is returned.
- [ ] Confirm regression test passes post-patch with zero exit.
- [ ] Cover all negative scenarios in demo scripts:
      - Unsafe ZIP upload → rejection.
      - Baseline does not reproduce failure → `NEEDS_REVIEW`.
      - Targeted test fails post-patch → `FAILED`.
      - Regression test fails post-patch → `FAILED`.
      - Patch rejected by user → `rejected` (terminal).
      - Required evidence absent → `NEEDS_REVIEW`.
      - Runner timeout → `NEEDS_REVIEW`.
      - Invalid provider output → `failed` stage.
- [ ] Label all mock-provider outputs in demo.

---

## Phase 6 — Security review

- [ ] Write `docs/threat-model.md` covering: archive attacks, prompt injection, package
      scripts, SSRF (GitHub import path), secret leakage in logs, resource exhaustion,
      container escape, unauthorized access, CORS, rate limits, and residual risks.
- [ ] Review and test: archive traversal/bomb rejection, prompt-injection isolation,
      schema-validation on all provider outputs, runner escape mitigations.
- [ ] Test workspace/artifact authorization (wrong owner, missing token, missing artifact).
- [ ] Test fail-closed runner behavior (Docker unavailable → no host fallback).
- [ ] Configure CORS allowlist and rate limits (document required settings).
- [ ] Review and confirm: no host paths in any API error response, no secrets in logs,
      no raw provider keys in SQLite.

---

## Phase 7 — Testing and repair

- [ ] Run Python format (Black), import sort (isort), lint (Ruff), and type check (mypy)
      on the full API codebase; fix all failures without weakening assertions.
- [ ] Run all backend unit and integration tests (pytest); record pass/fail count and
      any environment-dependent skips with reasons.
- [ ] Run frontend lint (ESLint), type check (tsc --noEmit), and component tests (Vitest).
- [ ] Run Docker Compose clean-start and verify health endpoints.
- [ ] Run the full demo flow manually; confirm Proof Card is built from actual run records.
- [ ] Property test: `VERIFIED` is impossible when any required evidence is missing,
      failed, or timed out.
- [ ] Record all test results and skips truthfully; do not claim tests passed without
      running them.

---

## Phase 8 — Documentation and deployment

- [ ] `docs/architecture.md`: system diagram, component boundaries, data flow.
- [ ] `docs/api-reference.md`: all endpoints, schemas, error codes.
- [ ] `docs/threat-model.md`: threats, controls, residual risks.
- [ ] `README.md`: prerequisites (Python, Node, Docker), setup steps, running tests,
      running the demo, known limitations, contributing.
- [ ] Deployment guidance: safe Docker runner required for execution; without it,
      disable execution and document local-only mode.
- [ ] Check: HTTPS required, CORS configured, quotas and rate limits set, cleanup jobs
      configured, no secrets or host paths in any log or error output.

---

## Phase 9 — Submission package

- [ ] Write a truthful 2:30–2:50 demo script using the actual running application.
- [ ] Capture 3–5 screenshots from the actual application (not mockups).
- [ ] Prepare Devpost entry copy and architecture diagram.
- [ ] Publish the public repository with root `.kiro/` artifacts and open-source license.
- [ ] Record and publish a sub-three-minute public demo video of the running application.

---

## Phase 10 — Final audit

- [ ] Re-check official Kiroween 2026 rules, deadline, category, and eligibility.
- [ ] Verify public repository access, complete source, instructions, `.kiro/`, and
      license.
- [ ] Confirm Kiro usage write-up reflects actual tool use, not intended or hypothetical.
- [ ] Audit repository and demo for secrets, private data, and unlicensed assets.
- [ ] Confirm PatchPilot does not make false claims of correctness, security guarantees,
      or production readiness.
