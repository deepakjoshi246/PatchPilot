import io
import logging
import time
import zipfile
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select
from starlette.responses import Response

from patchpilot_api.config import Settings
from patchpilot_api.db import create_database_engine, create_database_tables
from patchpilot_api.providers.factory import create_provider
from patchpilot_api.providers.interface import ProviderInterface, ProviderUnavailableError
from patchpilot_api.workspaces import router as workspaces_router

logger = logging.getLogger("patchpilot.api")


def create_app(
    settings: Settings | None = None,
    provider: ProviderInterface | None = None,
) -> FastAPI:
    app_settings = settings or Settings()
    engine = create_database_engine(app_settings)
    active_provider = provider if provider is not None else create_provider(app_settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        create_database_tables(engine)
        try:
            yield
        finally:
            await active_provider.aclose()

    app = FastAPI(title="PatchPilot API", version="0.1.0", lifespan=lifespan)
    app.state.database_engine = engine
    app.state.settings = app_settings
    app.state.provider = active_provider
    mutation_requests: dict[str, deque[float]] = {}
    mutation_requests_lock = Lock()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.middleware("http")
    async def limit_mutating_api_requests(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.method != "POST" or not request.url.path.startswith("/api/"):
            return await call_next(request)

        client_key = request.client.host if request.client else "unknown"
        cutoff = time.monotonic() - 60
        with mutation_requests_lock:
            bucket = mutation_requests.setdefault(client_key, deque())
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= app_settings.api_rate_limit_per_minute:
                return JSONResponse(
                    status_code=429,
                    content={"detail": {"code": "api_rate_limit_exceeded"}},
                    headers={"Retry-After": "60"},
                )
            bucket.append(time.monotonic())
        return await call_next(request)

    @app.get("/api/health")
    def health(request: Request) -> dict[str, str]:
        database_engine: Engine = request.app.state.database_engine
        try:
            with Session(database_engine) as session:
                session.exec(select(1)).one()
        except SQLAlchemyError as error:
            logger.warning("Health check failed: database unavailable")
            raise HTTPException(
                status_code=503,
                detail={"code": "database_unavailable"},
            ) from error
        return {"status": "ok", "database": "ok"}

    @app.get("/api/ai/models")
    async def available_ai_models() -> dict[str, object]:
        try:
            models = await active_provider.list_models()
        except ProviderUnavailableError as error:
            raise HTTPException(
                status_code=503,
                detail={"code": error.error_code},
            ) from error
        return {"provider": app_settings.provider_mode, "models": models}

    @app.get("/api/demo/fixture.zip")
    async def download_demo_fixture() -> Response:
        source_path = Path(__file__).resolve()
        fixture_candidates = [
            source_path.parents[4] / "fixtures" / "demo-python-bug",
            source_path.parents[2] / "fixtures" / "demo-python-bug",
            Path.cwd() / "fixtures" / "demo-python-bug",
        ]
        fixture_root = next(
            (candidate for candidate in fixture_candidates if candidate.is_dir()),
            None,
        )
        if fixture_root is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "demo_fixture_not_found"},
            )

        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
            for path in sorted(fixture_root.rglob("*")):
                if path.is_file() and path.name not in {"uv.lock"}:
                    output.write(path, path.relative_to(fixture_root).as_posix())
        archive.seek(0)
        return Response(
            content=archive.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": "attachment; filename=patchpilot-demo.zip"},
        )

    app.include_router(workspaces_router, prefix="/api")

    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run("patchpilot_api.main:app", host="0.0.0.0", port=8000)
