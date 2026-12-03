# PatchPilot Demo Script (2 minutes 30 seconds)

1. **Problem (20 seconds):** Explain that generated fixes need evidence, not just
   fluent model output.
2. **Upload (25 seconds):** Create a workspace, upload the bundled ZIP or a source
   ZIP, and show the immutable snapshot and detected test command.
3. **Diagnose (25 seconds):** Start the repair run and show the typed pipeline,
   diagnosis, and proposed diff.
4. **Approval (25 seconds):** Review risk flags and explicitly approve or reject
   the exact proposed patch.
5. **Execution status (20 seconds):** Clearly show that Docker isolation is
   unavailable unless the runner has been deployed; no arbitrary uploaded code is
   executed on the API host.
6. **Proof Card (25 seconds):** Open the persisted Proof Card, evidence manifest,
   hashes, policy, and reasons for `NEEDS_REVIEW`.
7. **Differentiator (20 seconds):** Explain that only recorded sandbox evidence can
   support verification and that mock/provider output never grants approval or
   verdict authority.
