# Quality Steering

## Engineering standards

- Keep changes typed, small, and organized by established module boundaries.
- Python: format/lint/type-check where configured; validate external data with Pydantic.
- TypeScript: strict type checking, linting, and accessible semantic UI.
- Surface actionable errors; do not silently substitute success-shaped defaults.
- Keep API responses and frontend status labels consistent with persisted backend state.
- Do not weaken assertions to make a test pass.

## Test strategy

- Backend unit tests for archive safety, detection, redaction, patch validation, verdict policy, evidence hashing, schemas, and state transitions.
- Backend integration tests for workspace upload through report/artifact flow and runner behavior.
- Property-based tests for archive path safety, verdict invariants, and canonical hashing.
- Frontend tests for timeline, review/approval, loading/error states, and accessible Proof Card labels.
- End-to-end smoke test for the demo workflow where Docker/browser dependencies permit.

## Required invariants

- No patch application or execution before explicit approval.
- No execution of uploaded code in the API process or host fallback.
- `VERIFIED` is impossible if any required check is absent, failed, timed out, or lacks evidence.
- Invalid model output cannot cause a patch to be applied.
- UI must not display success unless backed by actual backend results.

## Accessibility and UX

- Keyboard navigation and visible focus states.
- Semantic labels and status conveyed by text/icon, not color alone.
- Responsive layouts and reduced-motion support.
- Provide loading, empty, error, timeout, retry, and skipped-check states.
- Keep mock/demo results visibly distinct from real provider and live-run results.

## Verification reporting

Report exact commands, test counts, failures, and environment-dependent skips. Never claim a test, integration, or deployment passed unless it was actually run and observed.
