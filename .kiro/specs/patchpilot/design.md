# PatchPilot Design

> **Phase 0 refinement — 2026-11-25.**
> Cross-referenced against the three source documents supplied by the project owner on
> 2026-11-25. They are source references outside the repository; their absence from the
> repository is not a Phase 2 blocker.

---

## Central concept: Proof-Carrying Repair

PatchPilot's value proposition is not "AI suggests a fix" — it is "here is a fix and
here is the evidence that it works." The **Proof Card** is the primary output. Every
architectural decision serves the goal of making the Proof Card's contents trustworthy:

- Verdicts are computed by deterministic backend policy, not by the AI model.
- Each evidence artifact is hashed. The hashes are included in the Proof Card.
- The Proof Card includes the policy version and report schema version so the basis for
  the verdict is auditable.
- Mock-provider results are clearly distinguished from real-provider and real-runner results.

---

## Architecture

Modular monolith for the user-facing product with one hard external boundary: the runner.

```
apps/web              — Next.js App Router, TypeScript, Tailwind
services/api          — FastAPI, Pydantic, SQLite, orchestration, policy, evidence
services/runner       — separate worker, supervises disposable Docker containers
packages/contracts    — shared API contract types (Python + TypeScript)
fixtures/demo-python-bug — seeded failing project with targeted + regression tests
docs/                 — threat model, architecture diagram, API reference
.kiro/                — steering, spec
```

The API process never executes uploaded code. The runner process is the only component
allowed to invoke Docker. The runner may be deployed separately or disabled when Docker
is unavailable; the API degrades gracefully.

---

## Repository layout (target)

```
patchpilot/
├── apps/
│   └── web/                     # Next.js frontend
├── services/
│   ├── api/
│   │   ├── patchpilot/
│   │   │   ├── archive/         # upload, extraction, snapshot hashing
│   │   │   ├── detection/       # project stack + test command detection
│   │   │   ├── context/         # bounded context builder + redaction
│   │   │   ├── providers/       # provider interface, mock, and Nebius implementation
│   │   │   ├── pipeline/        # inspector, analyst, planner, reviewer, strategist
│   │   │   ├── patch/           # diff parsing, validation, risk analysis
│   │   │   ├── runner/          # runner client (sends jobs to services/runner)
│   │   │   ├── verdict/         # deterministic verdict policy
│   │   │   ├── evidence/        # canonicalization + SHA-256 hashing
│   │   │   ├── artifacts/       # allowlisted artifact serving
│   │   │   ├── db/              # SQLite models, repositories, migrations
│   │   │   └── api/             # FastAPI routers + request/response schemas
│   │   └── tests/
│   └── runner/
│       ├── runner/              # Docker supervision, job queue, cleanup
│       └── tests/
├── packages/
│   └── contracts/               # shared types
├── fixtures/
│   └── demo-python-bug/         # seeded bug, targeted test, regression test
├── docs/
│   ├── threat-model.md
│   ├── architecture.md
│   └── api-reference.md
├── scripts/                     # setup, migration, demo helpers
└── .kiro/
```

---

## Data flow

1. **Workspace creation and upload:** `POST /api/workspaces` creates a workspace and
   returns its random bearer capability once; only the token hash is stored. The client
   streams a raw `application/zip` body to `POST /api/workspaces/{id}/upload` with that
   token. The API validates compressed size and ZIP metadata before extraction, enforces
   the expanded-byte, entry-count, depth, and compression-ratio limits, rejects hostile
   entries, and stores an immutable `SourceSnapshot` with the archive SHA-256 hash and
   file manifest.

2. **API (detection):** Project detector reads manifests; proposes test commands with
   evidence. Commands outside the safe allowlist are marked as requiring user confirmation.

3. **UI → API (bug intake):** User submits issue description, optional trace, test name,
   and reproduction steps. API creates `RepairRun` in `created` state.

4. **API (context building):** Context builder selects bounded relevant file snippets,
   redacts secret patterns, and passes the bundle to the provider interface. Source
   content is data, not instruction authority.

5. **API (pipeline):** Five sequential stages, each producing a typed validated record:
   - **Inspector:** classifies bug category, affected files, severity.
   - **Analyst:** root-cause hypothesis, assumptions, unknowns, confidence.
   - **Planner:** minimal patch diff and test plan.
   - **Reviewer:** risk flags (secrets, broad edits, dependency changes, executable additions).
   - **Test Strategist:** baseline command, targeted command, regression command.
   Provider timeout or schema-validation failure at any stage transitions the run to
   `failed`; no partial record influences the next stage.

6. **UI (patch review):** Displays unified diff, changed-file summary, risk flags, and
   test plan. User approves or rejects. Approval is recorded as a backend event; it does
   not arrive from the provider.

7. **API → Runner (execution):** API sends an approved job: approved command, snapshot
   reference, working-copy reference. Runner starts a disposable container with all
   isolation requirements met (see R5.1). Runner executes: baseline run on unpatched
   working copy, then targeted + regression runs on patched working copy.

8. **Runner → API (results):** Structured `TestExecution` records: exit code, command,
   duration, timeout flag, bounded redacted output. Container and temp volumes destroyed.

9. **API (verdict policy):** Deterministic evaluation (see verdict policy section). No
   model input at this stage.

10. **API (evidence service):** Computes SHA-256 of the source snapshot, patch, each
    phase's redacted test log, and the report payload. It canonicalizes the evidence
    manifest as UTF-8 JSON with recursively sorted keys and no insignificant whitespace,
    then hashes those bytes. The report payload hash excludes its own hash and the
    detached manifest hash, avoiding a circular dependency.

11. **UI (Proof Card):** Displays backend-driven Proof Card. All status labels come from
    persisted backend state. No fabricated data.

---

## Core data model

### Workspace
| Field | Type | Notes |
|---|---|---|
| id | UUID | primary key |
| name | str | user-supplied |
| source_type | enum | `zip` (MVP) |
| created_at | datetime | |
| status | enum | `created → uploaded → inventoried` |
| project_metadata | JSON | detected stack, package manager |

### WorkspaceCredential
| Field | Type | Notes |
|---|---|---|
| workspace_id | FK → Workspace | primary key; scopes the capability to one workspace |
| token_hash | str | SHA-256 of a random bearer token; raw token is returned once |

### SourceSnapshot
| Field | Type | Notes |
|---|---|---|
| id | UUID | primary key |
| workspace_id | FK → Workspace | unique; one immutable snapshot per workspace |
| archive_hash | str | SHA-256 of uploaded archive |
| file_manifest | JSON | path → size map |
| file_count / expanded_bytes | int | validated inventory totals |
| created_at | datetime | |
| is_immutable | bool | always true; SQLite prevents update and delete |

Uploaded file content is stored below `WORKSPACE_ROOT/<workspace-id>/<snapshot-id>`.
Default archive limits are 25 MiB compressed, 250 MiB expanded, 5,000 ZIP entries,
20 path components, 240 UTF-16 code units per path, and a 100:1 compression ratio. ZIP
symlink and special-file entries are rejected; extracted entries are always created as
regular files or directories, never as links. Standard ZIP entries do not encode hard-link
identity, so archived files are always materialized independently.

### RepairRun
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| workspace_id | FK → Workspace | |
| issue_text | str | |
| status | enum | see state machine |
| created_at / updated_at | datetime | |
| attempt_number | int | increments on retry; prior runs preserved |

### PipelineStage
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| run_id | FK → RepairRun | |
| stage | enum | `inspector \| analyst \| planner \| reviewer \| strategist` |
| status | enum | `pending → running → completed → failed` |
| output | JSON | validated against stage-specific schema |
| started_at / completed_at | datetime | |

### AIUsageRecord
| Field | Type | Notes |
|---|---|---|
| workspace_id / run_id | FK | scopes usage to a workspace repair |
| stage | str | pipeline stage that made the inference request |
| provider / model | str | provider and catalog-selected model |
| attempt | int | bounded retry attempt number |
| input_tokens / output_tokens | int \| null | recorded when supplied by the provider |
| latency_ms / request_status | int / enum | per-request outcome and latency |

### Diagnosis
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| run_id | FK | |
| summary | str | |
| root_cause | str | |
| assumptions | list[str] | |
| unknowns | list[str] | |
| confidence | enum | `low \| medium \| high` |
| evidence_refs | list[EvidenceRef] | file path, optional start/end lines, reason |

### Patch
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| run_id | FK | |
| diff | str | unified diff text |
| changed_files | list[str] | |
| patch_hash | str | SHA-256 of diff bytes |
| approval_status | enum | `pending → approved \| rejected` |
| approved_at | datetime | null until approved |
| risk_flags | JSON | list of flag objects |
| validation_status | enum | `pending → passed \| failed` |

### TestExecution
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| run_id | FK | |
| phase | enum | `baseline \| targeted \| regression` |
| command | str | exact command string |
| exit_code | int | null if timed out |
| duration_ms | int | |
| timed_out | bool | |
| output_ref | str | path to bounded redacted output file |
| created_at | datetime | |

### ProofReport
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| run_id | FK | |
| verdict | enum | `VERIFIED \| FAILED \| NEEDS_REVIEW` |
| policy_version | str | e.g. `"1.0"` |
| schema_version | str | e.g. `"1.0"` |
| original_failure | JSON | reproduction details and baseline evidence |
| diagnosis | JSON | root-cause hypothesis and source evidence |
| patch_summary | JSON | unified diff, changed files, additions/deletions |
| checks | JSON | command, exit code, duration, output reference, status per phase |
| risk_flags | JSON | flags, limitations, and resolution notes |
| snapshot_hash | str | SHA-256 of source snapshot |
| patch_hash | str | SHA-256 of patch bytes |
| log_hashes | JSON | SHA-256 per required test phase |
| report_hash | str | SHA-256 of canonical report payload, excluding hash fields |
| manifest_hash | str | Detached SHA-256 of canonical evidence manifest |
| created_at | datetime | |

---

## State machine

### Workspace states
```
created → uploaded → inventoried
(invalid upload → error; workspace remains in prior state)
```

### RepairRun states
```
created
  → inspecting       (Inspector stage running)
  → diagnosing       (Analyst stage running)
  → planning         (Planner stage running)
  → reviewing        (Reviewer + Test Strategist stages running)
  → awaiting_review  (patch presented to user; awaiting approval)
  → approved         (user approved the patch)
  → rejected         (user rejected; terminal)
  → testing          (runner executing baseline + targeted + regression)
  → verifying        (verdict policy running)
  → verified         (terminal — VERIFIED verdict)
  → needs_review     (terminal — NEEDS_REVIEW verdict)
  → failed           (terminal — FAILED verdict or stage error)
```

Terminal states: `rejected`, `verified`, `needs_review`, `failed`.
Terminal states do not transition. A retry creates a new `RepairRun` with
`attempt_number` incremented; the prior run is preserved.

Invalid transitions are rejected with HTTP 409.

---

## Verdict policy (deterministic, no model input)

Evaluated in order; first matching condition wins:

| Priority | Condition | Verdict |
|---|---|---|
| 1 | Patch validation or provider stage failed | `FAILED` |
| 2 | Patch not approved or not applied cleanly | `NEEDS_REVIEW` |
| 3 | Runner unavailable | `NEEDS_REVIEW` |
| 4 | Baseline execution absent or timed out | `NEEDS_REVIEW` |
| 5 | Baseline did NOT reproduce the failure (exit 0 before patch) | `NEEDS_REVIEW` |
| 6 | Targeted execution absent or timed out | `NEEDS_REVIEW` |
| 7 | Regression execution absent or timed out | `NEEDS_REVIEW` |
| 8 | Targeted execution completed with non-zero exit code | `FAILED` |
| 9 | Regression execution completed with non-zero exit code | `FAILED` |
| 10 | Any blocking risk flag present | `NEEDS_REVIEW` |
| 11 | Any required source, patch, per-phase log, report, or manifest evidence hash absent | `NEEDS_REVIEW` |
| 12 | All above conditions clear | `VERIFIED` |

Policy version is recorded in the `ProofReport`. Provider/model output cannot influence
this table. The report payload hash is computed with its own hash field, detached
manifest hash, and the manifest's `report_hash` slot omitted; that payload hash is then
inserted into the manifest before computing the detached manifest hash.

---

## Evidence service

Canonicalization: serialize manifest dict to JSON with `sort_keys=True`, no extra
whitespace, UTF-8 encoding, then hash with SHA-256.

Required evidence categories for `VERIFIED`:
1. `snapshot_hash` — SHA-256 of the uploaded archive bytes.
2. `patch_hash` — SHA-256 of the unified diff bytes.
3. `log_hashes` — SHA-256 for each bounded, redacted baseline, targeted, and regression
   log.
4. `report_hash` — SHA-256 of the canonical report payload, excluding `report_hash` and
   `manifest_hash`.
5. `manifest_hash` — SHA-256 of the canonical manifest bytes; store/deliver this as a
   detached value so it is not included in the report payload it hashes.

The manifest includes source, patch, and per-phase log hashes; each test command and exit
code; UTC timestamps; runner image tag/digest when available; verdict-policy version; and
report-schema version. Hashes establish artifact identity/integrity, not a digital
signature or semantic correctness.

---

## Provider interface

```python
class ProviderInterface(Protocol):
    def inspect(self, context: InspectorInput) -> InspectorOutput: ...
    def diagnose(self, context: AnalystInput) -> AnalystOutput: ...
    def plan(self, context: PlannerInput) -> PlannerOutput: ...
    def review(self, context: ReviewerInput) -> ReviewerOutput: ...
    def strategize(self, context: StrategistInput) -> StrategistOutput: ...
```

The deterministic mock provider remains the default. The optional Nebius provider uses
the OpenAI-compatible chat-completions API and retrieves available model IDs from the
provider catalog; the model ID is configuration, never a hardcoded assumption. API keys
remain backend-only, and structured responses are validated against the same Pydantic
schemas. Inspector and Test Strategist are deterministic. For ordinary Nebius repairs,
only Analyst and Planner call the model; Reviewer is called only for deterministic
high-risk changes. Provider retries are capped at two and repair attempts at three.
Per-attempt usage metadata is persisted without prompts or source content.

Provider output never grants execution permission, approval, or verdict authority.

---

## Runner isolation contract

The runner accepts a `RunnerJob`:
```python
class RunnerJob(BaseModel):
    job_id: UUID
    run_id: UUID
    command: str                  # exact approved command
    snapshot_path: str            # read-only mount source
    working_copy_path: str        # writable working area
    output_path: str              # writable output area
    timeout_seconds: int
    memory_limit_mb: int
    cpu_quota: float              # fraction of one CPU core
    pid_limit: int
```

The runner enforces all container isolation requirements from R5.1 regardless of job
content. It never mounts Docker socket, host home, SSH material, or credential files. It
does not run package lifecycle scripts.

---

## Threat model summary

(Full detail in `docs/threat-model.md`; created in Phase 6.)

| Asset | Primary threat | Control |
|---|---|---|
| Source archive | Traversal, zip bomb | Allowlist + limits before extraction |
| Issue/trace text | Prompt injection | Context is data, not authority |
| Provider output | Schema bypass, malicious patch | Pydantic validation; patch validation |
| Docker runner | Container escape, resource exhaustion | Non-root, caps dropped, no socket mount, limits |
| Evidence hashes | Tampering | Computed at record time; included in ProofReport |
| Workspace data | Unauthorized access | Ownership check on every request |
| Logs/artifacts | Secret leakage | Redaction + bounded output + allowlist |

Residual risks: imperfect container isolation, imperfect secret detection, incomplete test
coverage. These are disclosed to the user and documented in the threat model.

---

## UI screens and components

**Screens:**
- Landing — clearly labelled sample Proof Card, feature overview.
- Workspace creation / ZIP upload.
- Workspace overview — inventory, stack, test commands.
- Repair timeline — per-stage status pills, evidence list.
- Patch review — unified diff viewer, risk flags, approval/reject controls.
- Proof Card — verdict, hashes, checks, mock/real label, downloads.
- Repair history — list of runs with verdict, timestamp, links.

**Component requirements:**
- Application shell with keyboard navigation and visible focus states.
- Status pills: text + icon, never color alone.
- Stage timeline with loading, running, completed, failed, skipped states.
- Evidence list with file references and categorical confidence labels (`low`, `medium`,
  `high`).
- Diff viewer with syntax highlighting and addition/deletion counts.
- Risk flag list with severity labels.
- Proof Card with hash badges, policy/schema version, check matrix.
- Download links for allowlisted artifacts only.
- Empty, error, timeout, and retry states for every data-dependent component.
- Visible mock/demo banner when deterministic mock provider is active.

**Polling:** Poll with exponential backoff; stop at terminal states. Never show stale
success from a prior run as the current run's result.

---

## Accessibility

WCAG 2.1 AA target. Keyboard navigable. Visible focus rings. Status conveyed by text and
icon, not color alone. Reduced-motion support. Semantic HTML landmarks and ARIA labels on
interactive elements.
