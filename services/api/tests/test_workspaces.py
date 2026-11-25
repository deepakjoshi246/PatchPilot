import hashlib
import io
import os
import stat
import zipfile
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from patchpilot_api.config import Settings
from patchpilot_api.main import create_app
from patchpilot_api.models import SourceSnapshot, WorkspaceCredential


def make_zip(
    entries: list[tuple[str | zipfile.ZipInfo, bytes]],
    compression: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return buffer.getvalue()


def create_workspace(client: TestClient) -> dict[str, str]:
    response = client.post("/api/workspaces", json={"name": "  demo project  "})
    assert response.status_code == 201
    workspace = response.json()
    assert workspace["name"] == "demo project"
    return workspace


def upload_archive(
    client: TestClient,
    workspace: dict[str, str],
    archive: bytes,
    token: str | None = None,
):
    headers = {"Content-Type": "application/zip"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post(
        f"/api/workspaces/{workspace['id']}/upload",
        content=archive,
        headers=headers,
    )


def make_client(tmp_path, **settings_overrides) -> TestClient:
    database_path = (tmp_path / "workspaces.db").as_posix()
    settings = Settings(
        database_url=f"sqlite:///{database_path}",
        workspace_root=tmp_path / "stored-workspaces",
        **settings_overrides,
    )
    return TestClient(create_app(settings))


def test_upload_stores_hashed_immutable_snapshot_and_rejects_replacement(tmp_path) -> None:
    archive = make_zip([("src/main.py", b"print('hello')\n"), ("README.md", b"demo\n")])
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(client, workspace, archive, workspace["access_token"])

        assert response.status_code == 201
        result = response.json()
        assert result["workspace_id"] == workspace["id"]
        assert result["status"] == "uploaded"
        assert result["archive_sha256"] == hashlib.sha256(archive).hexdigest()
        assert result["file_count"] == 2
        assert result["files"] == [
            {"path": "README.md", "size": 5},
            {"path": "src/main.py", "size": 15},
        ]

        snapshot_dir = tmp_path / "stored-workspaces" / workspace["id"] / result["snapshot_id"]
        original_source = snapshot_dir / "src" / "main.py"
        assert original_source.read_bytes() == b"print('hello')\n"

        replacement = upload_archive(
            client,
            workspace,
            make_zip([("src/main.py", b"replacement\n")]),
            workspace["access_token"],
        )
        assert replacement.status_code == 409
        assert original_source.read_bytes() == b"print('hello')\n"

        with Session(client.app.state.database_engine) as session:
            stored_snapshot = session.get(SourceSnapshot, UUID(result["snapshot_id"]))
            stored_credential = session.get(WorkspaceCredential, UUID(workspace["id"]))

        assert stored_snapshot is not None
        assert stored_snapshot.is_immutable is True
        assert stored_credential is not None
        assert stored_credential.token_hash != workspace["access_token"]


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_snapshot_metadata_is_immutable_in_database(tmp_path, operation: str) -> None:
    client = make_client(tmp_path)
    archive = make_zip([("source.txt", b"original")])

    with client:
        workspace = create_workspace(client)
        response = upload_archive(client, workspace, archive, workspace["access_token"])
        snapshot_id = UUID(response.json()["snapshot_id"])
        with Session(client.app.state.database_engine) as session:
            snapshot = session.get(SourceSnapshot, snapshot_id)
            assert snapshot is not None
            if operation == "update":
                snapshot.file_count = 42
            else:
                session.delete(snapshot)
            with pytest.raises(IntegrityError):
                session.commit()


def test_upload_requires_workspace_scoped_bearer_token(tmp_path) -> None:
    client = make_client(tmp_path)
    archive = make_zip([("file.txt", b"content")])

    with client:
        first_workspace = create_workspace(client)
        other_workspace = create_workspace(client)
        missing_token = upload_archive(client, first_workspace, archive)
        invalid_token = upload_archive(client, first_workspace, archive, "not-the-token")
        other_workspace_token = upload_archive(
            client,
            other_workspace,
            archive,
            first_workspace["access_token"],
        )

    assert missing_token.status_code == 401
    assert missing_token.json()["detail"]["code"] == "workspace_authorization_required"
    assert invalid_token.status_code == 404
    assert invalid_token.json()["detail"]["code"] == "workspace_not_found"
    assert other_workspace_token.status_code == 404
    assert other_workspace_token.json()["detail"]["code"] == "workspace_not_found"


def test_upload_rejects_non_zip_with_structured_error(tmp_path) -> None:
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(client, workspace, b"not a zip", workspace["access_token"])

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_zip"


@pytest.mark.parametrize(
    "filename, content",
    [
        ("../escaped.txt", b"outside"),
        ("/absolute.txt", b"outside"),
        ("C:/drive.txt", b"outside"),
        ("bad?.txt", b"invalid"),
        ("CON.txt", b"reserved"),
    ],
)
def test_upload_rejects_unsafe_paths_without_writing_outside_workspace(
    tmp_path,
    filename: str,
    content: bytes,
) -> None:
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            make_zip([(filename, content)]),
            workspace["access_token"],
        )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsafe_archive"
    assert not (tmp_path / "escaped.txt").exists()
    assert list((tmp_path / "stored-workspaces").iterdir()) == []


@pytest.mark.parametrize(
    "file_type",
    [stat.S_IFLNK, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK],
)
def test_upload_rejects_links_and_special_file_entries(tmp_path, file_type: int) -> None:
    special_entry = zipfile.ZipInfo("special")
    special_entry.create_system = 3
    special_entry.external_attr = (file_type | 0o777) << 16
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            make_zip([(special_entry, b"not a regular file")]),
            workspace["access_token"],
        )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsafe_archive"


def test_upload_enforces_compressed_size_limit_before_zip_parsing(tmp_path) -> None:
    client = make_client(tmp_path, max_upload_mb=1)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            b"x" * (1024 * 1024 + 1),
            workspace["access_token"],
        )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "compressed_size_limit_exceeded"


def test_upload_enforces_expanded_size_limit(tmp_path) -> None:
    client = make_client(tmp_path, max_expanded_mb=1)
    oversized_content = os.urandom(1024 * 1024 + 1)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            make_zip([("large.bin", oversized_content)], compression=zipfile.ZIP_STORED),
            workspace["access_token"],
        )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "expanded_size_limit_exceeded"


def test_upload_enforces_file_count_and_path_depth_limits(tmp_path) -> None:
    client = make_client(tmp_path, max_files=1, max_path_depth=2)

    with client:
        workspace = create_workspace(client)
        too_many_files = upload_archive(
            client,
            workspace,
            make_zip([("one.txt", b"1"), ("two.txt", b"2")]),
            workspace["access_token"],
        )
        too_deep = upload_archive(
            client,
            workspace,
            make_zip([("one/two/three.txt", b"3")]),
            workspace["access_token"],
        )

    assert too_many_files.status_code == 413
    assert too_many_files.json()["detail"]["code"] == "file_count_limit_exceeded"
    assert too_deep.status_code == 413
    assert too_deep.json()["detail"]["code"] == "path_depth_limit_exceeded"


def test_upload_rejects_excessive_compression_ratio(tmp_path) -> None:
    client = make_client(tmp_path, max_compression_ratio=10)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            make_zip([("repetitive.txt", b"a" * 100_000)]),
            workspace["access_token"],
        )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsafe_archive"
