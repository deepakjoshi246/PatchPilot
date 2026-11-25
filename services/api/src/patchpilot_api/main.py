import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from patchpilot_api.config import Settings
from patchpilot_api.db import create_database_engine, create_database_tables
from patchpilot_api.providers.interface import ProviderInterface
from patchpilot_api.providers.mock import DeterministicMockProvider
from patchpilot_api.workspaces import router as workspaces_router

logger = logging.getLogger("patchpilot.api")


def create_app(
    settings: Settings | None = None,
    provider: ProviderInterface | None = None,
) -> FastAPI:
    app_settings = settings or Settings()
    engine = create_database_engine(app_settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        create_database_tables(engine)
        yield

    app = FastAPI(title="PatchPilot API", version="0.1.0", lifespan=lifespan)
    app.state.database_engine = engine
    app.state.settings = app_settings
    app.state.provider = provider if provider is not None else DeterministicMockProvider()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
    )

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

    app.include_router(workspaces_router, prefix="/api")

    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run("patchpilot_api.main:app", host="0.0.0.0", port=8000)
