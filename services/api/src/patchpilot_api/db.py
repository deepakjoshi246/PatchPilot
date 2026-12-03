from sqlalchemy import inspect, text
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
            workspace_columns = {
                column["name"] for column in inspect(connection).get_columns("workspace")
            }
            if "project_metadata" not in workspace_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE workspace ADD COLUMN project_metadata JSON NOT NULL DEFAULT '{}'"
                )

            repair_run_columns = {
                column["name"] for column in inspect(connection).get_columns("repairrun")
            }
            for name, column_type in (
                ("stack_trace", "TEXT"),
                ("test_name", "TEXT"),
                ("test_command", "TEXT"),
                ("test_command_evidence", "TEXT"),
                ("test_command_confirmed", "BOOLEAN NOT NULL DEFAULT 0"),
                ("reproduction_steps", "TEXT"),
                ("context_bundle", "JSON"),
                ("provider_mode", "TEXT NOT NULL DEFAULT 'mock'"),
                ("retry_of_run_id", "CHAR(32)"),
                ("attempt_number", "INTEGER NOT NULL DEFAULT 1"),
            ):
                if name not in repair_run_columns:
                    connection.exec_driver_sql(
                        f"ALTER TABLE repairrun ADD COLUMN {name} {column_type}"
                    )

            connection.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_repairrun_retry_attempt
                    ON repairrun(retry_of_run_id, attempt_number)
                    WHERE retry_of_run_id IS NOT NULL
                    """
                )
            )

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
