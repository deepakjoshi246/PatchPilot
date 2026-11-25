import hashlib
import hmac
import logging
import secrets
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from patchpilot_api.archive.service import ArchiveValidationError, extract_archive
from patchpilot_api.config import Settings
from patchpilot_api.models import SourceSnapshot, Workspace, WorkspaceCredential

logger = logging.getLogger("patchpilot.api.workspaces")
router = APIRouter(prefix="/workspaces", tags=["workspaces"])
bearer_scheme = HTTPBearer(auto_error=False)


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


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.database_engine) as session:
        yield session


def get_settings(request: Request) -> Settings:
    app_settings = request.app.state.settings
    if not isinstance(app_settings, Settings):
        raise RuntimeError("Application settings are not initialized.")
    return app_settings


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
    )
