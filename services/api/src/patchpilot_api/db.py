from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import SQLModel, create_engine

from patchpilot_api import models as _models  # noqa: F401
from patchpilot_api.config import Settings


def create_database_engine(settings: Settings) -> Engine:
    connect_args = (
        {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
    )
    return create_engine(settings.database_url, connect_args=connect_args)


def create_database_tables(engine: Engine) -> None:
    SQLModel.metadata.create_all(engine)
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS source_snapshot_no_update
                    BEFORE UPDATE ON sourcesnapshot
                    BEGIN
                        SELECT RAISE(ABORT, 'source snapshots are immutable');
                    END
                    """
                )
            )
            connection.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS source_snapshot_no_delete
                    BEFORE DELETE ON sourcesnapshot
                    BEGIN
                        SELECT RAISE(ABORT, 'source snapshots are immutable');
                    END
                    """
                )
            )
