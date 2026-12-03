from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, Column, UniqueConstraint
from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    return datetime.now(UTC)


class Workspace(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    name: str
    source_type: str = "zip"
    created_at: datetime = Field(default_factory=utc_now)
    status: str = "created"
    project_metadata: dict[str, object] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False),
    )


class RepairRun(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint(
            "retry_of_run_id",
            "attempt_number",
            name="uq_repairrun_retry_attempt",
        ),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    workspace_id: UUID = Field(foreign_key="workspace.id", index=True)
    retry_of_run_id: UUID | None = Field(default=None, foreign_key="repairrun.id")
    issue_text: str
    stack_trace: str | None = None
    test_name: str | None = None
    test_command: str | None = None
    test_command_evidence: str | None = None
    test_command_confirmed: bool = False
    reproduction_steps: str | None = None
    context_bundle: dict[str, object] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    provider_mode: str = "mock"
    attempt_number: int = 1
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


class PipelineStage(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("run_id", "stage", name="uq_pipelinestage_run_stage"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    run_id: UUID = Field(foreign_key="repairrun.id", index=True)
    stage: str
    status: str = "pending"
    output: dict[str, object] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    error_code: str | None = None
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None


class AIUsageRecord(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint("run_id", "stage", "attempt", name="uq_aiusagerecord_run_stage_attempt"),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    workspace_id: UUID = Field(foreign_key="workspace.id", index=True)
    run_id: UUID = Field(foreign_key="repairrun.id", index=True)
    stage: str
    provider: str
    model: str | None = None
    attempt: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int
    request_status: str
    created_at: datetime = Field(default_factory=utc_now)


class PatchProposal(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("run_id", name="uq_patchproposal_run"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    run_id: UUID = Field(foreign_key="repairrun.id", index=True)
    unified_diff: str | None = None
    changed_files: list[dict[str, object]] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False),
    )
    additions: int = 0
    deletions: int = 0
    patch_hash: str
    approval_status: str = "pending"
    approved_at: datetime | None = None
    risk_flags: list[dict[str, object]] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False),
    )
    validation_status: str = "pending"
    validation_error: str | None = None


class ReviewEvent(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    run_id: UUID = Field(foreign_key="repairrun.id", index=True)
    patch_id: UUID = Field(foreign_key="patchproposal.id", index=True)
    action: str
    created_at: datetime = Field(default_factory=utc_now)


class TestExecution(SQLModel, table=True):
    __test__ = False

    __table_args__ = (UniqueConstraint("run_id", "phase", name="uq_testexecution_run_phase"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    run_id: UUID = Field(foreign_key="repairrun.id", index=True)
    phase: str
    command: str
    exit_code: int | None = None
    duration_ms: int
    timed_out: bool = False
    output: str
    created_at: datetime = Field(default_factory=utc_now)


class ProofReport(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("run_id", name="uq_proofreport_run"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    workspace_id: UUID = Field(foreign_key="workspace.id", index=True)
    run_id: UUID = Field(foreign_key="repairrun.id", index=True)
    payload: dict[str, object] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False),
    )
    report_hash: str
    manifest_hash: str
    created_at: datetime = Field(default_factory=utc_now)
