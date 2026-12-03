# PatchPilot Architecture Overview

```text
Browser / Next.js
       |
       v
FastAPI API
  - workspace and bearer capability
  - archive snapshot and context
  - Nebius or deterministic mock provider
  - typed pipeline and usage ledger
  - patch validation and human approval
  - deterministic verdict and evidence
       |
       v
Separate Runner Service
  - Docker execution contract
  - currently disabled without Docker
```

The API never executes uploaded project code. It stores immutable snapshots and
working copies. The runner remains a separate boundary and fails closed. Nebius
API keys remain backend-only. Mock mode is the default for local and automated
tests.
