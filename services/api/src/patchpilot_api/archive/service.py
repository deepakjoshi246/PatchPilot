import re
import stat
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from patchpilot_api.config import Settings

_CHUNK_SIZE: Final = 64 * 1024
_MAX_PATH_CHARS: Final = 240
_WINDOWS_RESERVED_NAMES: Final = {
    "CON",
    "CONIN$",
    "CONOUT$",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
    *(f"COM{digit}" for digit in "¹²³"),
    *(f"LPT{digit}" for digit in "¹²³"),
}
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_SUPPORTED_COMPRESSION = {
    zipfile.ZIP_STORED,
    zipfile.ZIP_DEFLATED,
}


class ArchiveValidationError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ExtractedArchive:
    file_manifest: dict[str, int]
    expanded_bytes: int

    @property
    def file_count(self) -> int:
        return len(self.file_manifest)


@dataclass(frozen=True)
class _Entry:
    info: zipfile.ZipInfo
    parts: tuple[str, ...]
    is_directory: bool

    @property
    def path(self) -> str:
        return "/".join(self.parts)


def _invalid_archive(message: str) -> ArchiveValidationError:
    return ArchiveValidationError("unsafe_archive", message)


def validate_relative_path(path: str, max_path_depth: int) -> tuple[str, ...]:
    if not path or "\x00" in path or "\\" in path:
        raise _invalid_archive("Path is invalid.")
    if path.startswith("/") or _DRIVE_PREFIX.match(path):
        raise _invalid_archive("Path must be relative.")
    raw_parts = path.split("/")
    if any(part in ("", ".", "..") for part in raw_parts):
        raise _invalid_archive("Path contains an unsafe component.")

    for part in raw_parts:
        if (
            any(ord(character) < 32 or character in '<>:"|?*' for character in part)
            or part.endswith((".", " "))
            or len(part.encode("utf-8")) > 255
            or part.split(".", maxsplit=1)[0].rstrip(" .").upper() in _WINDOWS_RESERVED_NAMES
        ):
            raise _invalid_archive("Path contains a non-portable component.")

    if len(raw_parts) > max_path_depth or len(path.encode("utf-16-le")) // 2 > _MAX_PATH_CHARS:
        raise ArchiveValidationError(
            "path_depth_limit_exceeded",
            "Path exceeds the configured depth or 240 UTF-16-unit portable limit.",
            413,
        )
    return tuple(raw_parts)


def _entry_parts(info: zipfile.ZipInfo, max_path_depth: int) -> tuple[tuple[str, ...], bool]:
    name = info.filename
    mode = info.external_attr >> 16
    file_type = stat.S_IFMT(mode)
    is_directory = info.is_dir() or file_type == stat.S_IFDIR

    if not name or "\x00" in name or "\\" in name:
        raise _invalid_archive("Archive contains an invalid path.")
    if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise _invalid_archive("Archive contains a link or unsupported special file.")
    if file_type == stat.S_IFREG and info.is_dir():
        raise _invalid_archive("Archive entry has conflicting file metadata.")
    if file_type == stat.S_IFDIR and not is_directory:
        raise _invalid_archive("Archive entry has conflicting directory metadata.")
    if info.create_system == 0 and info.external_attr & 0x400:
        raise _invalid_archive("Archive contains a reparse-point entry.")

    path = name[:-1] if is_directory and name.endswith("/") else name
    if path.startswith("/") or _DRIVE_PREFIX.match(path):
        raise _invalid_archive("Archive contains an absolute path.")

    return validate_relative_path(path, max_path_depth), is_directory


def _validate_entries(
    infos: list[zipfile.ZipInfo],
    archive_size: int,
    settings: Settings,
) -> tuple[list[_Entry], int]:
    max_expanded_bytes = settings.max_expanded_mb * 1024 * 1024
    if len(infos) > settings.max_files:
        raise ArchiveValidationError(
            "file_count_limit_exceeded",
            "Archive exceeds the configured entry-count limit.",
            413,
        )

    entries: list[_Entry] = []
    path_types: dict[tuple[str, ...], bool] = {}
    expanded_bytes = 0

    for info in infos:
        if info.flag_bits & 0x1:
            raise _invalid_archive("Encrypted ZIP entries are not supported.")
        if info.compress_type not in _SUPPORTED_COMPRESSION:
            raise _invalid_archive("Archive uses an unsupported compression method.")

        parts, is_directory = _entry_parts(info, settings.max_path_depth)
        normalized_parts = tuple(unicodedata.normalize("NFC", part).casefold() for part in parts)
        if normalized_parts in path_types:
            raise _invalid_archive("Archive contains duplicate or ambiguous paths.")

        for end in range(1, len(normalized_parts)):
            parent = normalized_parts[:end]
            if parent in path_types and not path_types[parent]:
                raise _invalid_archive("Archive contains conflicting file and directory paths.")

        path_types[normalized_parts] = is_directory
        entry = _Entry(info=info, parts=parts, is_directory=is_directory)
        entries.append(entry)

        if is_directory:
            continue

        if info.file_size < 0 or info.compress_size < 0:
            raise _invalid_archive("Archive contains invalid size metadata.")
        expanded_bytes += info.file_size
        if expanded_bytes > max_expanded_bytes:
            raise ArchiveValidationError(
                "expanded_size_limit_exceeded",
                "Archive exceeds the configured expanded-byte limit.",
                413,
            )

        entry_ratio = info.file_size / max(info.compress_size, 1)
        if entry_ratio > settings.max_compression_ratio:
            raise _invalid_archive("Archive exceeds the configured compression-ratio limit.")

    for path, is_directory in path_types.items():
        if is_directory:
            continue
        if any(len(other) > len(path) and other[: len(path)] == path for other in path_types):
            raise _invalid_archive("Archive contains conflicting file and directory paths.")

    if expanded_bytes / max(archive_size, 1) > settings.max_compression_ratio:
        raise _invalid_archive("Archive exceeds the configured compression-ratio limit.")
    return entries, expanded_bytes


def extract_archive(
    archive_path: Path,
    destination: Path,
    archive_size: int,
    settings: Settings,
) -> ExtractedArchive:
    max_expanded_bytes = settings.max_expanded_mb * 1024 * 1024
    try:
        with zipfile.ZipFile(archive_path) as archive:
            entries, declared_expanded_bytes = _validate_entries(
                archive.infolist(),
                archive_size,
                settings,
            )
            destination.mkdir(parents=True, exist_ok=False)
            manifest: dict[str, int] = {}
            actual_expanded_bytes = 0

            for entry in entries:
                target = destination.joinpath(*entry.parts)
                if entry.is_directory:
                    target.mkdir(parents=True, exist_ok=True)
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    target.resolve().relative_to(destination.resolve())
                except ValueError as error:
                    raise _invalid_archive(
                        "Archive entry escapes its extraction directory."
                    ) from error
                written = 0
                with archive.open(entry.info, "r") as source, target.open("xb") as output:
                    while chunk := source.read(_CHUNK_SIZE):
                        written += len(chunk)
                        actual_expanded_bytes += len(chunk)
                        if actual_expanded_bytes > max_expanded_bytes:
                            raise ArchiveValidationError(
                                "expanded_size_limit_exceeded",
                                "Archive exceeds the configured expanded-byte limit.",
                                413,
                            )
                        output.write(chunk)

                if written != entry.info.file_size:
                    raise _invalid_archive("Archive entry size does not match its metadata.")
                manifest[entry.path] = written

            if actual_expanded_bytes != declared_expanded_bytes:
                raise _invalid_archive("Archive expanded size does not match its metadata.")
            return ExtractedArchive(
                file_manifest=dict(sorted(manifest.items())),
                expanded_bytes=actual_expanded_bytes,
            )
    except ArchiveValidationError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, EOFError, zlib.error) as error:
        raise ArchiveValidationError(
            "invalid_zip", "The uploaded file is not a valid ZIP."
        ) from error
