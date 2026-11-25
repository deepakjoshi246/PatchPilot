# Product Steering

## Mission

PatchPilot is an evidence-driven AI software repair workbench. It helps an individual developer or small team move from a reproducible bug report to a reviewed, tested repair with inspectable evidence.

**Promise:** Fix the bug. Prove the fix. Show the evidence.

PatchPilot is a hackathon prototype, not a replacement for code review, CI, security review, or production release controls.

## Core workflow

1. Create a workspace from a ZIP upload; public GitHub HTTPS import is optional and later.
2. Describe the bug and provide available reproduction details.
3. Inventory the project and detect its stack and candidate tests.
4. Produce a structured diagnosis tied to source evidence and propose a minimal patch.
5. Let the user inspect and explicitly approve or reject the patch.
6. Run approved checks in an isolated, disposable sandbox.
7. Build a Proof Card and evidence manifest from actual backend execution records.
8. Allow inspection and download of the patch, redacted logs, report, manifest, and repaired project.

## Trust and product language

- The UI must distinguish suggestions from verified results.
- `VERIFIED` is reserved for runs meeting every backend verdict-policy requirement.
- Missing, skipped, unreproducible, or failed checks must be visible and must not be presented as success.
- Clearly label deterministic mock-provider output and sample Proof Cards.
- Do not imply formal proof of correctness, broad benchmark accuracy, guaranteed vulnerability detection, or production readiness.
- Never show fake live metrics or hardcoded successful states in the normal workflow.

## MVP scope

- Responsive landing page and application shell.
- ZIP upload, safe extraction, file inventory, and Python/Node project detection.
- Bug intake, typed diagnosis and patch proposal, and explicit patch review.
- Deterministic mock provider and backend-enforced verdict policy.
- Docker-based isolated test execution, when a safe Docker runner is available.
- Before/after results, Proof Card, evidence hashes, and artifact downloads.
- Bundled deterministic demo fixture.

## Out of scope

- Autonomous production deployment, merge, or push.
- Running uploaded code in the API process or silently on the host.
- Private-repository import or sending private code to an external model without explicit consent.
- Guaranteed support for every language or build system.
- Claims of formal program correctness.
