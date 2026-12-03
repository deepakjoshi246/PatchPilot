# PatchPilot Demo Script (2 minutes 20 seconds)

0:00-0:20 — Introduce the problem: AI-generated fixes can sound correct without
running evidence. PatchPilot requires a patch to earn verification.

0:20-0:40 — Show the public landing page and explain Proof-Carrying Repair:
snapshot, patch, test evidence, hashes, policy, and deterministic verdict.

0:40-1:00 — Download the bundled demo ZIP or upload the repository fixture. Show
the immutable snapshot and detected Python test command.

1:00-1:20 — Create a repair run and show the five-stage backend timeline.
Clearly label mock mode and explain that the mock does not diagnose or execute code.

1:20-1:40 — Show the proposed patch, risk review, and explicit approve/reject
controls. Explain that approval records human intent but still does not execute
uploaded code.

1:40-2:00 — Open the Proof Card and evidence manifest. Show why the runner status
is unavailable and why the verdict is `NEEDS_REVIEW`, never `VERIFIED`.

2:00-2:20 — Explain the Nebius integration is configured but only live after
credentials and catalog model selection are supplied. Close with the repository,
`.kiro/` specs and steering, and MIT license.
