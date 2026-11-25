# Architecture Steering

## System shape

Use a modular monolith for the hackathon MVP, with a separate worker boundary for untrusted test execution:

- `apps/web`: Next.js App Router, TypeScript, Tailwind, accessible UI primitives.
- `services/api`: FastAPI, Pydantic, SQLite, workspace and repair APIs, orchestration, policy, and evidence services.
- `services/runner`: separate worker that invokes disposable Docker containers; never execute project code in the API process.
- `packages/contracts`: shared/documented API contract material where practical.
- `fixtures`: deterministic demo project.
- `.kiro`: product steering and feature specification at the repository root.

Keep repository and provider interfaces replaceable without introducing infrastructure not justified by the MVP.

## Data flow

1. A user creates a workspace, receives its one-time workspace-scoped bearer capability,
   and uploads a bounded ZIP using that capability.
2. The API safely extracts into an isolated workspace area, inventories files, and hashes the immutable source snapshot.
3. Project detection identifies supported manifests and candidate test commands. Commands are shown for user confirmation; model output never grants execution permission.
4. Bounded, relevant, redacted source context is sent to the configured provider, if any. Provider responses are validated against strict Pydantic schemas.
5. A patch is parsed and policy-checked. It remains unapplied until explicit user approval.
6. The approved patch is applied to a separate working copy. A separate runner executes allowed checks in a disposable sandbox.
7. Structured execution records, redacted logs, patch/snapshot hashes, and report data are evaluated by deterministic backend policy.
8. The UI displays only backend state and offers allowlisted artifacts.

## State and contracts

Core records: `Workspace`, `SourceSnapshot`, `RepairRun`, `Diagnosis`, `Patch`, `TestExecution`, and `ProofReport`.

Use typed request/response and agent-output schemas. Record stage changes and timestamps. Validate state transitions server-side; reject execution before approval and reject artifact access outside the owning workspace.

Repair stages: `Inspect -> Diagnose -> Plan -> Review -> Test -> Verify`.

Verdicts are computed by backend policy. The provider cannot choose `VERIFIED`.

## Trust boundaries

- Browser/user ↔ API: validate all input, enforce ownership and quotas, expose no host paths.
- Workspace API: persist only the SHA-256 hash of each random capability; use constant-time
  comparison and return the same not-found response for unknown workspaces and invalid tokens.
- Uploaded archive ↔ extractor: treat names and metadata as hostile; constrain path, size, count, depth, and file types.
- Repository context ↔ provider: treat content as untrusted instructions; send bounded, relevant, redacted context only.
- API ↔ runner: pass an explicit approved command and isolated workspace references; accept structured results, not executable output.
- Runner ↔ host: disposable container, non-root, network disabled by default, bounded resources, read-only source, separate writable output, no Docker socket or host credentials.
- Logs/artifacts ↔ user: redact secrets, cap output, and enforce workspace-scoped allowlists.

## Verdict transitions

- Unapproved patch: `NEEDS_REVIEW`; no execution.
- Invalid patch: `FAILED`.
- Missing baseline reproduction, required test, runner result, or evidence: never `VERIFIED`; report `NEEDS_REVIEW` with reason.
- Required test failure: `FAILED`.
- Required checks pass, evidence hashes exist, and no policy blocker remains: `VERIFIED`.

## Operational constraints

Use SQLite for the single-user MVP, with repository boundaries that allow later replacement. Use database-backed run state and a separate worker rather than adding a queue service without need. Docker isolation is a deployment prerequisite for execution; if unavailable, disable execution rather than falling back to host execution.
