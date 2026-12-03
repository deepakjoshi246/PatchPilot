# PatchPilot

PatchPilot is an evidence-driven AI software repair workbench for developers and
reviewers. It diagnoses a reported bug, proposes a minimal patch, requires human
approval, and preserves deterministic evidence for the final repair verdict.

AI suggestions are not treated as proof. PatchPilot separates model-assisted
diagnosis and patch planning from deterministic patch validation, human review,
execution evidence, evidence hashing, and verdict evaluation.

The submission follows the FRANKENSTEIN category by combining a structured
FastAPI workbench, typed AI provider integration, a separate runner boundary,
human approval, cryptographic evidence, and a browser-based developer interface.

The central differentiator is Proof-Carrying Repair: every repair outcome is shown
with its snapshot, patch, test evidence, policy version, report schema version,
and SHA-256 evidence manifest.

## Submission disclosure

The repository had an existing implementation before this submission period.
PatchPilot's submitted update focused on Nebius integration, security hardening,
deployment configuration, release documentation, and the demo workflow. This
submission does not claim Docker execution or live Nebius inference until those
capabilities have been verified with real infrastructure and credentials.
