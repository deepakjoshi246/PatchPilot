# PatchPilot

**Fix the bug. Prove the fix. Show the evidence.**

PatchPilot is an evidence-driven AI software repair workbench. It is designed to
diagnose a reproducible bug, propose a minimal patch for user approval, run checks in an
isolated environment, and show the evidence behind the outcome. It is a hackathon
prototype, not a replacement for code review, CI, security review, or production release
controls.

## Current implementation status

The repository has completed Phase 2 scaffolding and the Phase 3A API slice. It currently contains:

- A responsive Next.js landing shell with an explicitly illustrative Proof Card preview.
- A FastAPI health endpoint backed by SQLite readiness.
- Workspace creation and ZIP upload with a one-time, workspace-scoped bearer token.
- Streaming upload limits, archive safety checks, and immutable source snapshots.
- A separate runner service whose health endpoint explicitly reports that execution is
  disabled; no uploaded code is executed yet.
- API/runner tests and lint/type-check tooling.

Diagnosis, patch approval, isolated execution, and real Proof Cards are not implemented
yet. Do not treat the sample preview as a live test result.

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

Docker was unavailable in the initial development environment, so Compose startup and
container isolation have not yet been validated there.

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
uploaded project archives, or test artifacts containing secrets. Mock mode is the
intended deterministic demo provider; provider integration is not implemented yet.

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
