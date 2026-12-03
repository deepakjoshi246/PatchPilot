# PatchPilot Demo Fixture

This fixture intentionally contains a small Python bug: `normalize_name("")` must
return an empty string, while the current implementation raises `AttributeError`.

The fixture includes:

- A reproducible targeted failing test.
- A separate regression test for normal input.
- A minimal proposed patch in `patch.diff`.

PatchPilot intentionally does not execute arbitrary uploaded projects on the API
host. The runner is disabled without Docker isolation. These fixture files are
public demo material, not evidence that a PatchPilot repair has passed an isolated
runner.
