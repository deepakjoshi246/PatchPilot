from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, Column
from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    return datetime.now(UTC)


class Workspace(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    name: str
    source_type: str = "zip"
    created_at: datetime = Field(default_factory=utc_now)
    status: str = "created"


class RepairRun(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    workspace_id: UUID = Field(foreign_key="workspace.id", index=True)
    issue_text: str
    created_at: datetime = Field(default_factory=utc_now)
    status: str = "created"


class WorkspaceCredential(SQLModel, table=True):
    workspace_id: UUID = Field(foreign_key="workspace.id", primary_key=True)
    token_hash: str = Field(index=True)


class SourceSnapshot(SQLModel, table=True):
    __table_args__ = (CheckConstraint("is_immutable = 1"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    workspace_id: UUID = Field(foreign_key="workspace.id", unique=True, index=True)
    archive_hash: str = Field(index=True)
    file_manifest: dict[str, int] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False),
    )
    file_count: int
    expanded_bytes: int
    created_at: datetime = Field(default_factory=utc_now)
    is_immutable: bool = Field(default=True)
