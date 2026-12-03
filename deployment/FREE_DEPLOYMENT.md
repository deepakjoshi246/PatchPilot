# Free Deployment Guide

The safest free deployment is a static Next.js frontend on Vercel plus the
FastAPI API on Render. The Docker runner is not deployed: arbitrary uploaded-code
execution remains disabled and the public app stays in deterministic mock/demo
mode.

## Backend on Render

1. Create a new Render Blueprint or Web Service.
2. Import `deepakjoshi246/PatchPilot`.
3. Use `Dockerfile.api` as the Dockerfile and the repository root as the context.
4. Set `CORS_ORIGINS` to the exact Vercel origin.
5. Keep `AI_PROVIDER=mock`, `AI_MOCK_MODE=true`, and no Nebius key.
6. Verify `https://<service>.onrender.com/api/health`.

Free service storage is ephemeral. SQLite state can be lost after restarts or
redeployment. This is acceptable for a demo but not for production repair history.

## Frontend on Vercel

1. Import `deepakjoshi246/PatchPilot`.
2. Set the project root to `apps/web`.
3. Set `NEXT_PUBLIC_API_BASE_URL` to the Render API origin.
4. Deploy and verify the landing page and workbench.

Do not place any provider key in `NEXT_PUBLIC_*` variables.
