import hashlib
import hmac
import logging
import secrets
import shutil
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from threading import Lock
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlmodel import Session, select

from patchpilot_api.archive.service import ArchiveValidationError, extract_archive
from patchpilot_api.config import Settings
from patchpilot_api.context.service import ContextBuildError, build_context_bundle
from patchpilot_api.detection.service import ProjectInventory, detect_project
from patchpilot_api.models import (
    PatchProposal,
    PipelineStage,
    ProofReport,
    RepairRun,
    ReviewEvent,
    SourceSnapshot,
    TestExecution,
    Workspace,
    WorkspaceCredential,
    utc_now,
)
from patchpilot_api.patches.service import (
    PatchRiskFlag,
    PatchValidationError,
    apply_patch_to_working_copy,
    validate_patch,
    validate_patch_against_source,
)
from patchpilot_api.pipeline.service import (
    PipelineStageFailure,
    execute_pipeline,
    validate_run_context,
)
from patchpilot_api.providers.interface import ProviderInterface
from patchpilot_api.providers.schemas import ReviewerOutput
from patchpilot_api.verdict.evidence import ProofCard, build_proof_card, canonical_json_bytes

logger = logging.getLogger("patchpilot.api.workspaces")
router = APIRouter(prefix="/workspaces", tags=["workspaces"])
bearer_scheme = HTTPBearer(auto_error=False)
REPORTABLE_RUN_STATUSES = {"failed", "needs_review", "rejected", "verified"}
retry_reservation_lock = Lock()
pipeline_start_lock = Lock()


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Workspace name must not be blank.")
        return normalized


class WorkspaceCreatedResponse(BaseModel):
    id: UUID
    name: str
    status: str
    access_token: str


class FileInventoryEntry(BaseModel):
    path: str
    size: int


class WorkspaceUploadResponse(BaseModel):
    workspace_id: UUID
    snapshot_id: UUID
    status: str
    archive_sha256: str
    file_count: int
    expanded_bytes: int
    files: list[FileInventoryEntry]
    project_inventory: ProjectInventory


class WorkspaceDetailsResponse(BaseModel):
    id: UUID
    name: str
    status: str
    snapshot_id: UUID
    archive_sha256: str
    file_count: int
    expanded_bytes: int
    files: list[FileInventoryEntry]
    project_inventory: ProjectInventory


class RepairRunCreateRequest(BaseModel):
    issue_text: str = Field(min_length=1, max_length=20_000)
    stack_trace: str | None = Field(default=None, max_length=20_000)
    test_name: str | None = Field(default=None, max_length=500)
    test_command: str | None = Field(default=None, max_length=500)
    test_command_evidence: str | None = Field(default=None, max_length=500)
    test_command_confirmed: bool = False
    reproduction_steps: str | None = Field(default=None, max_length=10_000)

    @field_validator("issue_text")
    @classmethod
    def reject_blank_issue(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Issue description must not be blank.")
        return normalized

    @model_validator(mode="after")
    def validate_test_command_fields(self) -> "RepairRunCreateRequest":
        if self.test_command is None and (
            self.test_command_evidence is not None or self.test_command_confirmed
        ):
            raise ValueError("Test command evidence or confirmation requires a command.")
        if self.test_command is not None and self.test_command_evidence is None:
            raise ValueError("A suggested test command requires its manifest evidence.")
        return self


class RepairRunCreatedResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    status: str
    created_at: datetime
    context_file_count: int
    context_truncated: bool
    context_total_bytes: int
    attempt_number: int


class RepairRunHistoryResponse(BaseModel):
    id: UUID
    status: str
    created_at: datetime
    attempt_number: int
    retry_of_run_id: UUID | None
    issue_text: str
    proof_card_available: bool
    verdict: str | None


class RepairRetryResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    status: str
    created_at: datetime
    attempt_number: int
    retry_of_run_id: UUID
    issue_text: str
    proof_card_available: bool
    context_file_count: int
    context_truncated: bool
    context_total_bytes: int


class PipelineStageResponse(BaseModel):
    stage: str
    status: str
    output: dict[str, object] | None
    error_code: str | None


class PipelineExecutionResponse(BaseModel):
    run_id: UUID
    status: str
    provider_mode: str
    stages: list[PipelineStageResponse]


class PatchCreateRequest(BaseModel):
    unified_diff: str = Field(min_length=1, max_length=500_000)


class ChangedFileResponse(BaseModel):
    path: str
    action: str
    additions: int
    deletions: int


class PatchReviewResponse(BaseModel):
    id: UUID
    run_id: UUID
    unified_diff: str
    changed_files: list[ChangedFileResponse]
    additions: int
    deletions: int
    patch_hash: str
    approval_status: str
    validation_status: str
    risk_flags: list[PatchRiskFlag]


class ReviewActionResponse(BaseModel):
    run_id: UUID
    patch_id: UUID
    status: str
    action: str


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.database_engine) as session:
        yield session


def get_settings(request: Request) -> Settings:
    app_settings = request.app.state.settings
    if not isinstance(app_settings, Settings):
        raise RuntimeError("Application settings are not initialized.")
    return app_settings


def get_provider(request: Request) -> ProviderInterface:
    provider = getattr(request.app.state, "provider", None)
    if not isinstance(provider, ProviderInterface):
        raise RuntimeError("Application provider is not initialized.")
    return provider


def _access_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def require_workspace_access(
    workspace_id: UUID,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_session),
) -> Workspace:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "workspace_authorization_required"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    workspace = session.get(Workspace, workspace_id)
    credential = session.get(WorkspaceCredential, workspace_id)
    provided_hash = _access_token_hash(credentials.credentials)
    if (
        workspace is None
        or credential is None
        or not hmac.compare_digest(credential.token_hash, provided_hash)
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "workspace_not_found"},
        )
    return workspace


def _remove_owned_directory(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        return
    except OSError:
        logger.exception("Failed to clean up an incomplete workspace snapshot")


def _check_content_length(request: Request, max_upload_bytes: int) -> None:
    raw_content_length = request.headers.get("content-length")
    if raw_content_length is None:
        return
    try:
        content_length = int(raw_content_length)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_content_length"},
        ) from error
    if content_length < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_content_length"},
        )
    if content_length > max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail={
                "code": "compressed_size_limit_exceeded",
                "max_upload_bytes": max_upload_bytes,
            },
        )


@router.post(
    "",
    response_model=WorkspaceCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_workspace(
    payload: WorkspaceCreateRequest,
    session: Session = Depends(get_session),
) -> WorkspaceCreatedResponse:
    access_token = secrets.token_urlsafe(32)
    workspace = Workspace(name=payload.name)
    session.add(workspace)
    session.add(
        WorkspaceCredential(
            workspace_id=workspace.id,
            token_hash=_access_token_hash(access_token),
        )
    )
    session.commit()
    session.refresh(workspace)
    return WorkspaceCreatedResponse(
        id=workspace.id,
        name=workspace.name,
        status=workspace.status,
        access_token=access_token,
    )


@router.post(
    "/{workspace_id}/upload",
    response_model=WorkspaceUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_workspace(
    workspace_id: UUID,
    request: Request,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> WorkspaceUploadResponse:
    content_type = request.headers.get("content-type", "").split(";", maxsplit=1)[0].strip().lower()
    if content_type not in {"application/zip", "application/x-zip-compressed"}:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={"code": "unsupported_media_type", "expected": "application/zip"},
        )

    max_upload_bytes = settings.max_upload_mb * 1024 * 1024
    _check_content_length(request, max_upload_bytes)

    workspace_root = settings.workspace_root
    try:
        workspace_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="patchpilot-upload-", dir=workspace_root
        ) as temp_dir:
            staging = Path(temp_dir)
            archive_path = staging / "source.zip"
            archive_hash = hashlib.sha256()
            archive_size = 0

            with archive_path.open("xb") as archive_file:
                async for chunk in request.stream():
                    archive_size += len(chunk)
                    if archive_size > max_upload_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            detail={
                                "code": "compressed_size_limit_exceeded",
                                "max_upload_bytes": max_upload_bytes,
                            },
                        )
                    archive_hash.update(chunk)
                    archive_file.write(chunk)

            extracted_path = staging / "snapshot"
            extracted = extract_archive(
                archive_path,
                extracted_path,
                archive_size,
                settings,
            )

            existing_snapshot = session.exec(
                select(SourceSnapshot).where(SourceSnapshot.workspace_id == workspace.id)
            ).first()
            if workspace.status != "created" or existing_snapshot is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "source_snapshot_already_exists"},
                )

            snapshot = SourceSnapshot(
                workspace_id=workspace.id,
                archive_hash=archive_hash.hexdigest(),
                file_manifest=extracted.file_manifest,
                file_count=extracted.file_count,
                expanded_bytes=extracted.expanded_bytes,
            )
            project_inventory = detect_project(list(extracted.file_manifest))
            final_workspace_dir = workspace_root / str(workspace.id)
            final_snapshot_dir = final_workspace_dir / str(snapshot.id)
            try:
                final_workspace_dir.mkdir(exist_ok=False)
            except FileExistsError as error:
                session.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "source_snapshot_already_exists"},
                ) from error
            except OSError as error:
                session.rollback()
                logger.exception("Failed to prepare workspace snapshot storage")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail={"code": "snapshot_storage_failed"},
                ) from error

            try:
                extracted_path.rename(final_snapshot_dir)
                session.add(snapshot)
                workspace.status = "uploaded"
                workspace.project_metadata = project_inventory.model_dump(mode="json")
                session.add(workspace)
                session.commit()
            except SQLAlchemyError as error:
                session.rollback()
                _remove_owned_directory(final_workspace_dir)
                logger.exception("Failed to persist workspace snapshot metadata")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={"code": "snapshot_persistence_failed"},
                ) from error
            except OSError as error:
                session.rollback()
                _remove_owned_directory(final_workspace_dir)
                logger.exception("Failed to store workspace snapshot")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail={"code": "snapshot_storage_failed"},
                ) from error

    except ArchiveValidationError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": error.message},
        ) from error
    except HTTPException:
        raise
    except OSError as error:
        logger.exception("Workspace upload storage operation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "upload_storage_failed"},
        ) from error

    return WorkspaceUploadResponse(
        workspace_id=workspace.id,
        snapshot_id=snapshot.id,
        status=workspace.status,
        archive_sha256=snapshot.archive_hash,
        file_count=extracted.file_count,
        expanded_bytes=extracted.expanded_bytes,
        files=[
            FileInventoryEntry(path=path, size=size)
            for path, size in extracted.file_manifest.items()
        ],
        project_inventory=project_inventory,
    )


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceDetailsResponse,
)
def get_workspace_details(
    workspace_id: UUID,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
) -> WorkspaceDetailsResponse:
    snapshot = session.exec(
        select(SourceSnapshot).where(SourceSnapshot.workspace_id == workspace.id)
    ).first()
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "source_snapshot_required"},
        )
    return WorkspaceDetailsResponse(
        id=workspace.id,
        name=workspace.name,
        status=workspace.status,
        snapshot_id=snapshot.id,
        archive_sha256=snapshot.archive_hash,
        file_count=snapshot.file_count,
        expanded_bytes=snapshot.expanded_bytes,
        files=[
            FileInventoryEntry(path=path, size=size)
            for path, size in sorted(snapshot.file_manifest.items())
        ],
        project_inventory=ProjectInventory.model_validate(workspace.project_metadata),
    )


@router.post(
    "/{workspace_id}/runs",
    response_model=RepairRunCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_repair_run(
    workspace_id: UUID,
    payload: RepairRunCreateRequest,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> RepairRunCreatedResponse:
    snapshot = session.exec(
        select(SourceSnapshot).where(SourceSnapshot.workspace_id == workspace.id)
    ).first()
    if snapshot is None or workspace.status != "uploaded":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "source_snapshot_required"},
        )

    snapshot_root = settings.workspace_root.resolve() / str(workspace.id) / str(snapshot.id)
    if payload.test_command is not None:
        inventory = ProjectInventory.model_validate(workspace.project_metadata)
        command_suggestion = next(
            (
                suggestion
                for suggestion in inventory.candidate_test_commands
                if suggestion.command == payload.test_command
                and suggestion.evidence == payload.test_command_evidence
            ),
            None,
        )
        if command_suggestion is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "test_command_not_suggested"},
            )
        if command_suggestion.requires_confirmation and not payload.test_command_confirmed:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "test_command_confirmation_required"},
            )
    try:
        context = build_context_bundle(
            snapshot_root=snapshot_root,
            file_manifest=snapshot.file_manifest,
            issue_text=payload.issue_text,
            stack_trace=payload.stack_trace,
            test_name=payload.test_name,
            reproduction_steps=payload.reproduction_steps,
            settings=settings,
        )
    except ContextBuildError as error:
        logger.error("Failed to build context from a workspace snapshot")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "snapshot_context_failed"},
        ) from error

    run = RepairRun(
        workspace_id=workspace.id,
        issue_text=context.issue_text,
        stack_trace=context.stack_trace or None,
        test_name=context.test_name or None,
        test_command=payload.test_command,
        test_command_evidence=payload.test_command_evidence,
        test_command_confirmed=payload.test_command_confirmed,
        reproduction_steps=context.reproduction_steps or None,
        context_bundle=context.model_dump(mode="json"),
        provider_mode=settings.provider_mode,
    )
    try:
        session.add(run)
        session.commit()
        session.refresh(run)
    except SQLAlchemyError as error:
        session.rollback()
        logger.exception("Failed to persist repair run intake")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "repair_run_persistence_failed"},
        ) from error

    return RepairRunCreatedResponse(
        id=run.id,
        workspace_id=run.workspace_id,
        status=run.status,
        created_at=run.created_at,
        context_file_count=len(context.files),
        context_truncated=context.truncated,
        context_total_bytes=context.total_bytes,
        attempt_number=run.attempt_number,
    )


@router.get(
    "/{workspace_id}/runs",
    response_model=list[RepairRunHistoryResponse],
)
def list_repair_runs(
    workspace_id: UUID,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
) -> list[RepairRunHistoryResponse]:
    runs = sorted(
        session.exec(select(RepairRun).where(RepairRun.workspace_id == workspace.id)).all(),
        key=lambda run: run.created_at,
        reverse=True,
    )
    reports = session.exec(
        select(ProofReport).where(ProofReport.workspace_id == workspace.id)
    ).all()
    report_verdicts: dict[UUID, str] = {}
    for report in reports:
        verdict = report.payload.get("verdict")
        if isinstance(verdict, str):
            report_verdicts[report.run_id] = verdict
    return [
        RepairRunHistoryResponse(
            id=run.id,
            status=run.status,
            created_at=run.created_at,
            attempt_number=run.attempt_number,
            retry_of_run_id=run.retry_of_run_id,
            issue_text=run.issue_text,
            proof_card_available=run.id in report_verdicts,
            verdict=report_verdicts.get(run.id),
        )
        for run in runs
    ]


@router.post(
    "/{workspace_id}/runs/{run_id}/retry",
    response_model=RepairRetryResponse,
    status_code=status.HTTP_201_CREATED,
)
def retry_repair_run(
    workspace_id: UUID,
    run_id: UUID,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> RepairRetryResponse:
    previous_run = session.get(RepairRun, run_id)
    if previous_run is None or previous_run.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "repair_run_not_found"},
        )
    if previous_run.status not in {"verified", "failed", "needs_review", "rejected"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "repair_run_not_terminal", "status": previous_run.status},
        )
    snapshot = session.exec(
        select(SourceSnapshot).where(SourceSnapshot.workspace_id == workspace.id)
    ).first()
    if snapshot is None or workspace.status != "uploaded":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "source_snapshot_required"},
        )

    retry_reservation_lock.acquire()
    existing_retry = session.exec(
        select(RepairRun).where(RepairRun.retry_of_run_id == previous_run.id)
    ).first()
    if existing_retry is not None:
        retry_reservation_lock.release()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "repair_retry_already_created"},
        )

    runs = session.exec(select(RepairRun).where(RepairRun.workspace_id == workspace.id)).all()
    runs_by_id = {run.id: run for run in runs}
    root_run = previous_run
    seen_run_ids = {root_run.id}
    while root_run.retry_of_run_id is not None:
        parent = runs_by_id.get(root_run.retry_of_run_id)
        if parent is None or parent.id in seen_run_ids:
            break
        root_run = parent
        seen_run_ids.add(root_run.id)

    def belongs_to_request(candidate: RepairRun) -> bool:
        candidate_root = candidate
        seen_ids = {candidate_root.id}
        while candidate_root.retry_of_run_id is not None:
            parent = runs_by_id.get(candidate_root.retry_of_run_id)
            if parent is None or parent.id in seen_ids:
                break
            candidate_root = parent
            seen_ids.add(candidate_root.id)
        return candidate_root.id == root_run.id

    request_runs = [candidate for candidate in runs if belongs_to_request(candidate)]
    if len(request_runs) >= settings.ai_max_repair_attempts:
        retry_reservation_lock.release()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "repair_attempt_limit_reached"},
        )

    snapshot_root = settings.workspace_root.resolve() / str(workspace.id) / str(snapshot.id)
    try:
        context = build_context_bundle(
            snapshot_root=snapshot_root,
            file_manifest=snapshot.file_manifest,
            issue_text=previous_run.issue_text,
            stack_trace=previous_run.stack_trace,
            test_name=previous_run.test_name,
            reproduction_steps=previous_run.reproduction_steps,
            settings=settings,
        )
    except ContextBuildError as error:
        retry_reservation_lock.release()
        logger.error("Failed to build context for repair retry")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "snapshot_context_failed"},
        ) from error

    retry = RepairRun(
        workspace_id=workspace.id,
        retry_of_run_id=previous_run.id,
        attempt_number=max(candidate.attempt_number for candidate in request_runs) + 1,
        issue_text=context.issue_text,
        stack_trace=context.stack_trace or None,
        test_name=context.test_name or None,
        test_command=previous_run.test_command,
        test_command_evidence=previous_run.test_command_evidence,
        test_command_confirmed=previous_run.test_command_confirmed,
        reproduction_steps=context.reproduction_steps or None,
        context_bundle=context.model_dump(mode="json"),
        provider_mode=settings.provider_mode,
    )
    try:
        session.add(retry)
        session.commit()
        session.refresh(retry)
    except IntegrityError as error:
        retry_reservation_lock.release()
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "repair_attempt_limit_reached"},
        ) from error
    except SQLAlchemyError as error:
        retry_reservation_lock.release()
        session.rollback()
        logger.exception("Failed to persist repair retry")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "repair_retry_persistence_failed"},
        ) from error
    retry_reservation_lock.release()
    return RepairRetryResponse(
        id=retry.id,
        workspace_id=retry.workspace_id,
        status=retry.status,
        created_at=retry.created_at,
        attempt_number=retry.attempt_number,
        retry_of_run_id=previous_run.id,
        issue_text=retry.issue_text,
        proof_card_available=False,
        context_file_count=len(context.files),
        context_truncated=context.truncated,
        context_total_bytes=context.total_bytes,
    )


@router.post(
    "/{workspace_id}/runs/{run_id}/pipeline",
    response_model=PipelineExecutionResponse,
)
async def execute_repair_pipeline(
    workspace_id: UUID,
    run_id: UUID,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    provider: ProviderInterface = Depends(get_provider),
) -> PipelineExecutionResponse:
    run = session.get(RepairRun, run_id)
    if run is None or run.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "repair_run_not_found"},
        )
    if run.status != "created" or run.provider_mode != settings.provider_mode:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": (
                    "repair_run_already_started"
                    if run.status
                    in {"inspecting", "diagnosing", "planning", "reviewing", "awaiting_review"}
                    else "repair_run_not_ready"
                ),
                "status": run.status,
            },
        )

    with pipeline_start_lock:
        claimed = session.exec(
            update(RepairRun)
            .where(
                RepairRun.id == run.id,  # type: ignore[arg-type]
                RepairRun.status == "created",  # type: ignore[arg-type]
                RepairRun.provider_mode == settings.provider_mode,  # type: ignore[arg-type]
            )
            .values(status="inspecting")
        )
        if getattr(claimed, "rowcount", 0) != 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "repair_run_already_started", "status": run.status},
            )
        session.commit()
        session.refresh(run)

    try:
        context, inventory = validate_run_context(run, workspace.project_metadata)
    except ValueError as error:
        logger.error("Stored repair context failed schema validation")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "stored_context_invalid"},
        ) from error

    snapshot = session.exec(
        select(SourceSnapshot).where(SourceSnapshot.workspace_id == workspace.id)
    ).first()
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "source_snapshot_required"},
        )

    try:
        await execute_pipeline(
            session=session,
            run=run,
            context=context,
            inventory=inventory,
            file_manifest=snapshot.file_manifest,
            provider=provider,
            settings=settings,
        )
    except PipelineStageFailure as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": error.error_code,
                "stage": error.stage,
            },
        ) from error

    stages = list(session.exec(select(PipelineStage).where(PipelineStage.run_id == run.id)).all())
    stage_order = {
        stage_name: index
        for index, stage_name in enumerate(
            ("inspector", "analyst", "planner", "reviewer", "strategist")
        )
    }
    stages.sort(key=lambda stage: stage_order[stage.stage])
    return PipelineExecutionResponse(
        run_id=run.id,
        status=run.status,
        provider_mode=run.provider_mode,
        stages=[
            PipelineStageResponse(
                stage=stage.stage,
                status=stage.status,
                output=stage.output,
                error_code=stage.error_code,
            )
            for stage in stages
        ],
    )


@router.post(
    "/{workspace_id}/runs/{run_id}/patch",
    response_model=PatchReviewResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_patch_proposal(
    workspace_id: UUID,
    run_id: UUID,
    payload: PatchCreateRequest,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> PatchReviewResponse:
    run = session.get(RepairRun, run_id)
    if run is None or run.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "repair_run_not_found"},
        )
    if run.status != "awaiting_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "repair_run_not_ready", "status": run.status},
        )
    existing_patch = session.exec(
        select(PatchProposal).where(PatchProposal.run_id == run.id)
    ).first()
    if existing_patch is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "patch_proposal_already_exists"},
        )

    planner_stage = session.exec(
        select(PipelineStage).where(
            PipelineStage.run_id == run.id,
            PipelineStage.stage == "planner",
            PipelineStage.status == "completed",
        )
    ).first()
    if planner_stage is None or planner_stage.output is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "validated_plan_required"},
        )
    planned_diff = planner_stage.output.get("unified_diff")
    if not isinstance(planned_diff, str) or planned_diff != payload.unified_diff:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "patch_diff_mismatch"},
        )

    snapshot = session.exec(
        select(SourceSnapshot).where(SourceSnapshot.workspace_id == workspace.id)
    ).first()
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "source_snapshot_required"},
        )

    patch_hash = hashlib.sha256(payload.unified_diff.encode("utf-8")).hexdigest()
    try:
        parsed = validate_patch(
            payload.unified_diff,
            snapshot.file_manifest,
            settings.patch_max_files,
            settings.max_path_depth,
        )
        snapshot_root = settings.workspace_root.resolve() / str(workspace.id) / str(snapshot.id)
        validate_patch_against_source(
            snapshot_root,
            parsed,
            settings.patch_max_source_file_bytes,
        )
    except PatchValidationError as error:
        proposal = PatchProposal(
            run_id=run.id,
            patch_hash=patch_hash,
            approval_status="pending",
            validation_status="failed",
            validation_error=error.code,
            risk_flags=[flag.model_dump(mode="json") for flag in error.risk_flags],
        )
        run.status = "failed"
        session.add(proposal)
        session.add(run)
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": error.code,
                "risk_flags": [flag.model_dump(mode="json") for flag in error.risk_flags],
            },
        ) from error

    changed_files: list[dict[str, object]] = [
        {
            "path": item.path,
            "action": "added"
            if item.old_path is None
            else "deleted"
            if item.new_path is None
            else "modified",
            "additions": item.additions,
            "deletions": item.deletions,
        }
        for item in parsed.files
    ]
    proposal = PatchProposal(
        run_id=run.id,
        unified_diff=payload.unified_diff,
        changed_files=changed_files,
        additions=parsed.additions,
        deletions=parsed.deletions,
        patch_hash=patch_hash,
        risk_flags=[flag.model_dump(mode="json") for flag in parsed.risk_flags],
        validation_status="passed",
    )
    session.add(proposal)
    session.commit()
    session.refresh(proposal)
    return PatchReviewResponse(
        id=proposal.id,
        run_id=run.id,
        unified_diff=payload.unified_diff,
        changed_files=[ChangedFileResponse.model_validate(item) for item in changed_files],
        additions=proposal.additions,
        deletions=proposal.deletions,
        patch_hash=proposal.patch_hash,
        approval_status=proposal.approval_status,
        validation_status=proposal.validation_status,
        risk_flags=[PatchRiskFlag.model_validate(item) for item in proposal.risk_flags],
    )


def _review_rejection_reason(
    session: Session,
    run: RepairRun,
) -> str | None:
    reviewer_stage = session.exec(
        select(PipelineStage).where(
            PipelineStage.run_id == run.id,
            PipelineStage.stage == "reviewer",
            PipelineStage.status == "completed",
        )
    ).first()
    if reviewer_stage is None or reviewer_stage.output is None:
        return "validated_reviewer_output_required"
    reviewer = ReviewerOutput.model_validate(reviewer_stage.output)
    if not reviewer.review_ready:
        return "reviewer_blocked_approval"
    if any(flag.severity == "blocking" for flag in reviewer.risk_flags):
        return "blocking_risk_flag"
    return None


@router.post(
    "/{workspace_id}/runs/{run_id}/approve",
    response_model=ReviewActionResponse,
)
def approve_patch(
    workspace_id: UUID,
    run_id: UUID,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ReviewActionResponse:
    run = session.get(RepairRun, run_id)
    if run is None or run.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "repair_run_not_found"},
        )
    if run.status != "awaiting_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "repair_run_not_ready", "status": run.status},
        )
    proposal = session.exec(select(PatchProposal).where(PatchProposal.run_id == run.id)).first()
    if proposal is None or proposal.validation_status != "passed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "validated_patch_required"},
        )
    rejection_reason = _review_rejection_reason(session, run)
    if rejection_reason is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": rejection_reason},
        )
    if any(flag.get("severity") == "blocking" for flag in proposal.risk_flags):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "blocking_patch_risk"},
        )

    proposal.approval_status = "approved"
    proposal.approved_at = utc_now()
    run.status = "approved"
    session.add(proposal)
    session.add(run)
    session.add(ReviewEvent(run_id=run.id, patch_id=proposal.id, action="approved"))
    session.commit()

    snapshot = session.exec(
        select(SourceSnapshot).where(SourceSnapshot.workspace_id == workspace.id)
    ).first()
    if snapshot is None or proposal.unified_diff is None:
        run.status = "failed"
        session.add(run)
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "approved_patch_source_missing"},
        )
    snapshot_root = settings.workspace_root.resolve() / str(workspace.id) / str(snapshot.id)
    working_copy_parent = (
        settings.workspace_root / str(workspace.id) / "working-copies" / str(run.id)
    )
    temporary_copy: Path | None = None
    final_copy = working_copy_parent / str(proposal.id)
    try:
        working_copy_parent.mkdir(parents=True, exist_ok=True)
        temporary_copy = Path(
            tempfile.mkdtemp(prefix="patchpilot-working-", dir=working_copy_parent)
        )
        shutil.copytree(snapshot_root, temporary_copy, dirs_exist_ok=True)
        parsed = validate_patch(
            proposal.unified_diff,
            snapshot.file_manifest,
            settings.patch_max_files,
            settings.max_path_depth,
        )
        validate_patch_against_source(
            temporary_copy,
            parsed,
            settings.patch_max_source_file_bytes,
        )
        apply_patch_to_working_copy(
            temporary_copy,
            parsed,
            settings.patch_max_source_file_bytes,
        )
        temporary_copy.rename(final_copy)
    except (OSError, PatchValidationError) as error:
        if temporary_copy is not None:
            _remove_owned_directory(temporary_copy)
        run.status = "failed"
        proposal.validation_status = "failed"
        proposal.validation_error = "working_copy_apply_failed"
        session.add(run)
        session.add(proposal)
        session.commit()
        logger.error("Approved patch could not be applied to an isolated working copy")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "working_copy_apply_failed"},
        ) from error

    return ReviewActionResponse(
        run_id=run.id,
        patch_id=proposal.id,
        status=run.status,
        action="approved",
    )


@router.post(
    "/{workspace_id}/runs/{run_id}/reject",
    response_model=ReviewActionResponse,
)
def reject_patch(
    workspace_id: UUID,
    run_id: UUID,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
) -> ReviewActionResponse:
    run = session.get(RepairRun, run_id)
    if run is None or run.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "repair_run_not_found"},
        )
    if run.status != "awaiting_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "repair_run_not_ready", "status": run.status},
        )
    proposal = session.exec(select(PatchProposal).where(PatchProposal.run_id == run.id)).first()
    if proposal is None or proposal.validation_status != "passed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "validated_patch_required"},
        )

    proposal.approval_status = "rejected"
    run.status = "rejected"
    session.add(proposal)
    session.add(run)
    session.add(ReviewEvent(run_id=run.id, patch_id=proposal.id, action="rejected"))
    session.commit()
    return ReviewActionResponse(
        run_id=run.id,
        patch_id=proposal.id,
        status=run.status,
        action="rejected",
    )


@router.get(
    "/{workspace_id}/runs/{run_id}/proof-card",
    response_model=ProofCard,
)
def get_proof_card(
    workspace_id: UUID,
    run_id: UUID,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ProofCard:
    run = session.get(RepairRun, run_id)
    if run is None or run.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "repair_run_not_found"},
        )
    if run.status not in REPORTABLE_RUN_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "proof_card_not_ready", "status": run.status},
        )
    existing_report = session.exec(select(ProofReport).where(ProofReport.run_id == run.id)).first()
    if existing_report is not None:
        return ProofCard.model_validate(existing_report.payload)

    snapshot = session.exec(
        select(SourceSnapshot).where(SourceSnapshot.workspace_id == workspace.id)
    ).first()
    proposal = session.exec(select(PatchProposal).where(PatchProposal.run_id == run.id)).first()
    stages = list(session.exec(select(PipelineStage).where(PipelineStage.run_id == run.id)).all())
    stage_by_name = {stage.stage: stage for stage in stages}
    executions = list(
        session.exec(select(TestExecution).where(TestExecution.run_id == run.id)).all()
    )

    risk_flags: list[dict[str, object]] = []
    if proposal is not None:
        risk_flags.extend(proposal.risk_flags)
    reviewer_stage = stage_by_name.get("reviewer")
    if reviewer_stage is not None and reviewer_stage.output is not None:
        reviewer_flags = reviewer_stage.output.get("risk_flags", [])
        if isinstance(reviewer_flags, list):
            risk_flags.extend(item for item in reviewer_flags if isinstance(item, dict))

    analyst_stage = stage_by_name.get("analyst")
    planner_stage = stage_by_name.get("planner")
    stage_failed = any(stage.status == "failed" for stage in stages)
    patch_data = proposal.model_dump(mode="json") if proposal is not None else None
    card = build_proof_card(
        workspace_id=workspace.id,
        run_id=run.id,
        created_at=utc_now(),
        run_status=run.status,
        provider_mode=run.provider_mode,
        context_bundle=run.context_bundle,
        diagnosis=analyst_stage.output if analyst_stage is not None else None,
        planner_output=planner_stage.output if planner_stage is not None else None,
        patch_data=patch_data,
        executions=executions,
        snapshot_hash=snapshot.archive_hash if snapshot is not None else None,
        patch_validation_passed=(
            proposal.validation_status == "passed" if proposal is not None else None
        ),
        patch_approved=proposal is not None and proposal.approval_status == "approved",
        patch_applied=(
            proposal is not None
            and proposal.approval_status == "approved"
            and proposal.validation_status == "passed"
            and (
                settings.workspace_root.resolve()
                / str(workspace.id)
                / "working-copies"
                / str(run.id)
                / str(proposal.id)
            ).is_dir()
        ),
        provider_stage_failed=stage_failed,
        runner_available=False,
        runner_image=settings.runner_image,
        risk_flags=risk_flags,
        settings=settings,
    )

    report = ProofReport(
        workspace_id=workspace.id,
        run_id=run.id,
        payload=card.model_dump(mode="json"),
        report_hash=card.report_hash,
        manifest_hash=card.manifest_hash,
        created_at=card.created_at,
    )
    try:
        session.add(report)
        session.commit()
    except SQLAlchemyError as error:
        session.rollback()
        logger.exception("Failed to persist repair Proof Card")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "proof_card_persistence_failed"},
        ) from error
    return card


@router.get(
    "/{workspace_id}/runs/{run_id}/artifacts/{artifact_name}",
    response_model=None,
)
def get_run_artifact(
    workspace_id: UUID,
    run_id: UUID,
    artifact_name: str,
    workspace: Workspace = Depends(require_workspace_access),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    run = session.get(RepairRun, run_id)
    if run is None or run.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "repair_run_not_found"},
        )

    if artifact_name == "patch.diff":
        proposal = session.exec(select(PatchProposal).where(PatchProposal.run_id == run.id)).first()
        if proposal is None or proposal.unified_diff is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "artifact_not_found"},
            )
        return Response(
            content=proposal.unified_diff,
            media_type="text/x-diff; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="patch.diff"'},
        )

    report = session.exec(select(ProofReport).where(ProofReport.run_id == run.id)).first()
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "artifact_not_found"},
        )
    if artifact_name == "report.json":
        return Response(
            content=canonical_json_bytes(report.payload),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="report.json"'},
        )
    if artifact_name == "manifest.json":
        manifest = report.payload.get("evidence_manifest")
        if not isinstance(manifest, dict):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "artifact_not_found"},
            )
        return Response(
            content=canonical_json_bytes(manifest),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="manifest.json"'},
        )
    if artifact_name == "repaired.zip":
        proposal = session.exec(select(PatchProposal).where(PatchProposal.run_id == run.id)).first()
        if proposal is None or proposal.approval_status != "approved":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "artifact_not_found"},
            )
        working_copy = (
            settings.workspace_root.resolve()
            / str(workspace.id)
            / "working-copies"
            / str(run.id)
            / str(proposal.id)
        )
        if not working_copy.is_dir():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "artifact_not_found"},
            )
        archive_file = tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024, mode="w+b")
        try:
            with zipfile.ZipFile(
                archive_file,
                mode="w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=6,
            ) as archive:
                for file_path in sorted(working_copy.rglob("*")):
                    if file_path.is_symlink():
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail={"code": "unsafe_repaired_workspace"},
                        )
                    if not file_path.is_file():
                        continue
                    relative_path = file_path.relative_to(working_copy)
                    if any(part in {"", ".", ".."} for part in relative_path.parts):
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail={"code": "unsafe_repaired_workspace"},
                        )
                    archive.write(file_path, arcname=relative_path.as_posix())
            archive_file.seek(0)
        except HTTPException:
            archive_file.close()
            raise
        except (OSError, zipfile.LargeZipFile) as error:
            archive_file.close()
            logger.exception("Failed to prepare repaired workspace archive")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": "artifact_generation_failed"},
            ) from error

        def stream_archive() -> Iterator[bytes]:
            try:
                while chunk := archive_file.read(64 * 1024):
                    yield chunk
            finally:
                archive_file.close()

        return StreamingResponse(
            stream_archive(),
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="repaired-project.zip"',
            },
        )

    if artifact_name.startswith("logs-") and artifact_name.endswith(".txt"):
        phase = artifact_name[5:-4]
        if phase not in {"baseline", "targeted", "regression"}:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "artifact_not_found"},
            )
        checks = report.payload.get("checks")
        if isinstance(checks, list):
            for check in checks:
                if (
                    isinstance(check, dict)
                    and check.get("phase") == phase
                    and check.get("status") != "not_run"
                ):
                    content = str(check.get("output", ""))
                    return Response(
                        content=content,
                        media_type="text/plain; charset=utf-8",
                        headers={
                            "Content-Disposition": f'attachment; filename="{phase}.txt"',
                        },
                    )
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "artifact_not_found"},
    )
