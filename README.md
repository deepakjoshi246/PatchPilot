# PatchPilot

**Fix the bug. Prove the fix. Show the evidence.**

PatchPilot is an evidence-driven AI software repair workbench. It is designed to
diagnose a reproducible bug, propose a minimal patch for user approval, run checks in an
isolated environment, and show the evidence behind the outcome. It is a hackathon
prototype, not a replacement for code review, CI, security review, or production release
controls.

## Current implementation status

The repository includes Phase 2, Phase 3A-3D, and the Phase 3F verdict, Proof Card, and
artifact-download slices. The backend supports a Nebius AI provider alongside the
deterministic mock provider; the browser workbench remains mock-oriented. Phase 3E
isolated execution remains blocked. It currently contains:

- A responsive Next.js landing shell with an explicitly illustrative Proof Card preview.
- A FastAPI health endpoint backed by SQLite readiness.
- Workspace creation and ZIP upload with a one-time, workspace-scoped bearer token.
- Streaming upload limits, archive safety checks, and immutable source snapshots.
- Python/Node manifest and package-manager detection with test-command suggestions;
  commands outside the safe allowlist are marked for confirmation and are never run.
- Authenticated repair-run intake with a bounded, pattern-redacted context bundle.
- A five-stage typed pipeline with a deterministic mock provider and an optional Nebius
  provider. The Inspector and Test Strategist remain deterministic; ordinary Nebius
  repairs use model calls only for diagnosis and planning. Reviewer calls are gated by
  deterministic risk analysis.
- A persistent per-request AI usage ledger with provider/model, token counts when
  returned, latency, request status, workspace, run, stage, and attempt identifiers.
- Configured limits of two provider retries per request and three repair attempts per
  issue. Model output never grants patch approval or a `VERIFIED` verdict.
- Unified-diff validation, risk classification, explicit review events, and patching only
  in an isolated working copy.
- Deterministic verdict policy, canonical evidence hashes, and workspace-authorized,
  persisted Proof Cards for terminal runs.
- Workspace restoration, run history and retry endpoints, plus allowlisted patch, report,
  manifest, redacted log, and repaired-archive artifact responses.
- A browser workbench for upload, test-command confirmation, explicitly non-actionable
  mock runs, patch review, run history, retry, and Proof Card downloads.
- A separate runner service whose health endpoint explicitly reports that execution is
  disabled; no uploaded code is executed yet.
- API/runner tests and lint/type-check tooling.

Nebius-backed diagnosis and patch proposals are available when configured. Isolated
execution remains disabled. Without an integrated isolated runner and real execution
evidence, the verdict remains `NEEDS_REVIEW`. Do not treat mock output or the sample
preview as a live repair result.

## Architecture

```text
apps/web           Next.js App Router, TypeScript, Tailwind
services/api       FastAPI, Pydantic settings, SQLModel, SQLite
services/runner    Separate service boundary; execution is disabled until sandbox work
fixtures/          Reserved for the deterministic demo project
packages/          Reserved for shared API contracts
docs/              Project decisions and implementation documentation
.kiro/             Project steering and PatchPilot requirements/design/tasks
```

The API must never execute uploaded project code. The runner must use disposable,
resource-limited Docker containers with network access disabled by default before
execution can be enabled. If isolation is unavailable, execution stays disabled; there is
no host-execution fallback.

## Prerequisites

- Node.js 24 and npm
- Python 3.12 or 3.13 and `uv`
- Docker Engine / Docker Desktop for the isolated runner and Compose walkthrough

Docker is unavailable in the current development environment, so the runner image,
Compose startup, and container isolation have not been validated. The runner remains
disabled and explicitly refuses host-execution fallback.

## Local development

Install API dependencies and start the API:

```powershell
uv sync --project services\api --all-groups
uv run --project services\api uvicorn patchpilot_api.main:app --reload --port 8000
```

In another terminal, start the web app:

```powershell
npm --prefix apps\web install
npm --prefix apps\web run dev
```

The web page checks `http://localhost:8000/api/health` and displays the actual API
readiness state. You can override the address with `NEXT_PUBLIC_API_BASE_URL`.

The API exposes `POST /api/workspaces` to create a workspace. Its response contains a
bearer token shown only once; keep it private. Upload a ZIP as the raw request body to
`POST /api/workspaces/{id}/upload` using `Content-Type: application/zip` and
`Authorization: Bearer <token>`. For example:

```powershell
$workspace = Invoke-RestMethod `
  -Method Post `
  -Uri http://localhost:8000/api/workspaces `
  -ContentType application/json `
  -Body (@{ name = "my-project" } | ConvertTo-Json)

Invoke-RestMethod `
  -Method Post `
  -Uri "http://localhost:8000/api/workspaces/$($workspace.id)/upload" `
  -Headers @{ Authorization = "Bearer $($workspace.access_token)" } `
  -ContentType application/zip `
  -InFile .\project.zip
```

Default archive limits are 25 MiB compressed, 250 MiB expanded, 5,000 entries,
20 path components, a 240 UTF-16-unit path length, and a 100:1 maximum compression ratio.
Configure them with the `MAX_UPLOAD_MB`, `MAX_EXPANDED_MB`, `MAX_FILES`, `MAX_PATH_DEPTH`, and
`MAX_COMPRESSION_RATIO` environment variables. Uploaded files are stored under
`WORKSPACE_ROOT` (default `data/workspaces`) and excluded from Git and Docker build
contexts.

The upload response includes detected manifests and suggested test commands. The current
safe command allowlist contains only `python -m pytest`; all Node test commands require
confirmation. Suggestions are metadata only and are not executed. After upload, create a
repair intake using the same bearer token:

```powershell
$run = Invoke-RestMethod `
  -Method Post `
  -Uri "http://localhost:8000/api/workspaces/$($workspace.id)/runs" `
  -Headers @{ Authorization = "Bearer $($workspace.access_token)" } `
  -ContentType application/json `
  -Body (@{
    issue_text = "The parser crashes on an empty input"
    stack_trace = "Optional stack trace"
    test_name = "test_empty_input"
    reproduction_steps = "Call parse with an empty string"
  } | ConvertTo-Json)
```

The intake endpoint requires an uploaded snapshot. Context snippets exclude common secret
file names, redact several common token/key formats, and are bounded by
`CONTEXT_MAX_FILES`, `CONTEXT_MAX_FILE_BYTES`, and `CONTEXT_MAX_TOTAL_BYTES` (defaults:
20 files, 8 KiB per file, 40,000 bytes total). Redaction is pattern-based and is not a
guarantee; remove sensitive data before upload.

Run the current deterministic pipeline with the same workspace token:

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri "http://localhost:8000/api/workspaces/$($workspace.id)/runs/$($run.id)/pipeline" `
  -Headers @{ Authorization = "Bearer $($workspace.access_token)" }
```

With the default `AI_PROVIDER=mock`, stage outputs are labelled `deterministic_mock`.
They are intentionally non-actionable (no diagnosis or patch); mock mode cannot authorize
approval or execution. To enable Nebius, configure the backend environment only:

```powershell
$env:AI_PROVIDER = "nebius"
$env:NEBIUS_API_KEY = "<your backend-only key>"
$env:NEBIUS_MODEL = "<model ID returned by the provider catalog>"
```

`GET /api/ai/models` retrieves available IDs from Nebius; PatchPilot does not assume or
hardcode a model ID. Never expose the API key to the frontend or commit it. The default
base URL is `https://api.studio.nebius.ai/v1`; the provider requires HTTPS. `AI_MOCK_MODE=true`
forces local mock mode. `AI_TIMEOUT_SECONDS`, `AI_MAX_RETRIES` (0-2),
`AI_MAX_OUTPUT_TOKENS`, `AI_MAX_REPAIR_ATTEMPTS` (1-3), and `AI_ENABLE_REVIEW` set the
corresponding limits. Successful and failed inference attempts are recorded in the
backend database without storing prompts or source content.

Retrieve the workspace-authorized Proof Card for a run:

```powershell
Invoke-RestMethod `
  -Method Get `
  -Uri "http://localhost:8000/api/workspaces/$($workspace.id)/runs/$($run.id)/proof-card" `
  -Headers @{ Authorization = "Bearer $($workspace.access_token)" }
```

The report includes explicit missing checks, redacted bounded test output, canonical
evidence hashes, policy/schema versions, and a persisted verdict. Until the isolated runner
is integrated and has recorded all required phases, the endpoint cannot return `VERIFIED`.

The review API accepts only the exact unified diff produced by the completed Planner
stage. It rejects unsafe paths, unsupported file types, binary or malformed diffs,
secret-pattern matches, and patches that do not apply cleanly to the uploaded snapshot.
Risk flags identify dependency changes, broad edits (more than 10 files by default), and
new executable/config files. Patch diffs are limited to 500,000 characters, and changed
source files are limited to 1 MiB for validation. A valid proposal can be explicitly
approved or rejected using `/api/workspaces/{id}/runs/{run_id}/approve` or `/reject`.
Approval records an event and applies the patch to a separate working copy; it does not
execute project code. The source snapshot remains unchanged. The default mock Planner
returns an empty diff, so this review flow requires a non-mock Planner implementation;
none is configured in this prototype.

The Compose setup is intended to start the web, API, and runner services:

```powershell
docker compose up --build
```

The runner currently reports `execution_enabled: false`; it does not execute code.

## Quality checks

Run backend or frontend gates independently:

```powershell
python scripts\run_checks.py backend
python scripts\run_checks.py runner
python scripts\run_checks.py frontend
```

Run the browser smoke test after installing a Playwright browser:

```powershell
Set-Location apps\web
npx playwright install chromium
npm run test:e2e
```

These commands are runnable directly and are the fallback while Kiro hook files remain
unconfigured. Never add a guessed hook schema; create hooks only through Kiro's supported
Hooks UI and inspect the generated files.

## Configuration and security

Copy `.env.example` to `.env` for local settings. Never commit `.env`, provider secrets,
uploaded project archives, or test artifacts containing secrets. Mock mode remains the
default for local development and tests; Nebius is opt-in and makes outbound provider
requests when a repair is run.

See [.kiro/specs/patchpilot/requirements.md](.kiro/specs/patchpilot/requirements.md),
[.kiro/specs/patchpilot/design.md](.kiro/specs/patchpilot/design.md),
[.kiro/specs/patchpilot/tasks.md](.kiro/specs/patchpilot/tasks.md), and
[docs/decision-log.md](docs/decision-log.md) for the product requirements and current
implementation decisions.

## Kiro usage

Kiro Agent was used to refine the initial requirements and design. The resulting files
were cross-checked against the project-owner-supplied source documents. Kiro hooks have
not been generated or verified; runnable quality-check scripts are provided instead.

## License

MIT. See [LICENSE](LICENSE).
