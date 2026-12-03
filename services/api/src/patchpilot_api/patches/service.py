import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from pydantic import BaseModel

from patchpilot_api.archive.service import ArchiveValidationError, validate_relative_path
from patchpilot_api.context.service import redact_secrets

_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?$")
_GIT_HEADER = re.compile(r"^diff --git a/(.+) b/(.+)$")
_ALLOWED_SUFFIXES = {
    ".bat",
    ".cmd",
    ".css",
    ".html",
    ".js",
    ".json",
    ".md",
    ".ps1",
    ".py",
    ".sh",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".yaml",
    ".yml",
}
_ALLOWED_BASENAMES = {"Dockerfile", "Makefile"}
_DEPENDENCY_FILES = {
    "package-lock.json",
    "package.json",
    "Pipfile",
    "Pipfile.lock",
    "poetry.lock",
    "pnpm-lock.yaml",
    "requirements.txt",
    "setup.py",
    "uv.lock",
    "yarn.lock",
}
_SCRIPT_SUFFIXES = {".bat", ".cmd", ".ps1", ".py", ".sh"}
_CONFIG_SUFFIXES = {".json", ".toml", ".yaml", ".yml"}


class PatchRiskFlag(BaseModel):
    category: str
    severity: str
    detail: str


class PatchValidationError(Exception):
    def __init__(
        self,
        code: str,
        risk_flags: list[PatchRiskFlag] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.risk_flags = risk_flags or []


@dataclass(frozen=True)
class HunkLine:
    operation: str
    content: str


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[HunkLine]


@dataclass(frozen=True)
class PatchFile:
    old_path: str | None
    new_path: str | None
    path: str
    hunks: list[Hunk]
    additions: int
    deletions: int


@dataclass(frozen=True)
class ParsedPatch:
    files: list[PatchFile]
    additions: int
    deletions: int
    risk_flags: list[PatchRiskFlag]


def _line_text(value: str) -> str:
    return value.rstrip("\r\n")


def _header_path(value: str, expected_prefix: str, max_path_depth: int) -> str | None:
    path = _line_text(value).split("\t", maxsplit=1)[0]
    if path == "/dev/null":
        return None
    if not path.startswith(expected_prefix):
        raise PatchValidationError("invalid_diff_header")
    result = path[len(expected_prefix) :]
    try:
        parts = validate_relative_path(result, max_path_depth)
    except ArchiveValidationError as error:
        raise PatchValidationError(
            "unsafe_patch_path",
            [
                PatchRiskFlag(
                    category="unsafe_path", severity="blocking", detail="Patch path is unsafe."
                )
            ],
        ) from error
    pure_path = PurePosixPath(*parts)
    basename = pure_path.name
    if pure_path.suffix.lower() not in _ALLOWED_SUFFIXES and basename not in _ALLOWED_BASENAMES:
        raise PatchValidationError(
            "unsupported_patch_file_type",
            [
                PatchRiskFlag(
                    category="unsupported_file_type",
                    severity="blocking",
                    detail="Patch contains a file type outside the supported allowlist.",
                )
            ],
        )
    return result


def _parse_hunks(
    lines: list[str],
    position: int,
) -> tuple[list[Hunk], int, int, int]:
    hunks: list[Hunk] = []
    additions = 0
    deletions = 0
    while position < len(lines) and _line_text(lines[position]).startswith("@@ "):
        match = _HUNK_HEADER.match(_line_text(lines[position]))
        if match is None:
            raise PatchValidationError("invalid_diff_hunk")
        old_start = int(match.group(1))
        old_count = int(match.group(2) or "1")
        new_start = int(match.group(3))
        new_count = int(match.group(4) or "1")
        position += 1
        old_used = 0
        new_used = 0
        hunk_lines: list[HunkLine] = []

        while position < len(lines):
            line = lines[position]
            plain = _line_text(line)
            if plain == "\\ No newline at end of file":
                if not hunk_lines:
                    raise PatchValidationError("invalid_diff_hunk")
                previous = hunk_lines[-1]
                hunk_lines[-1] = HunkLine(previous.operation, previous.content.rstrip("\r\n"))
                position += 1
                continue
            if old_used == old_count and new_used == new_count:
                break
            if not line:
                raise PatchValidationError("invalid_diff_hunk")

            operation = line[0]
            if operation not in {" ", "+", "-"}:
                raise PatchValidationError("invalid_diff_hunk")
            content = line[1:]
            hunk_lines.append(HunkLine(operation, content))
            if operation in {" ", "-"}:
                old_used += 1
                deletions += operation == "-"
            if operation in {" ", "+"}:
                new_used += 1
                additions += operation == "+"
            position += 1

        if old_used != old_count or new_used != new_count:
            raise PatchValidationError("invalid_diff_hunk")
        hunks.append(Hunk(old_start, old_count, new_start, new_count, hunk_lines))

    return hunks, additions, deletions, position


def _parse_file_blocks(
    unified_diff: str,
    file_manifest: dict[str, int],
    max_path_depth: int,
) -> list[PatchFile]:
    if not unified_diff.strip():
        raise PatchValidationError("empty_patch")
    if (
        "\x00" in unified_diff
        or "GIT binary patch" in unified_diff
        or "Binary files " in unified_diff
    ):
        raise PatchValidationError("binary_patch_rejected")

    lines = unified_diff.splitlines(keepends=True)
    position = 0
    parsed_files: list[PatchFile] = []
    normalized_manifest = {_normalize_path(path): path for path in file_manifest}
    git_header_paths: tuple[str, str] | None = None
    while position < len(lines):
        line = _line_text(lines[position])
        if line.startswith("diff --git "):
            match = _GIT_HEADER.match(line)
            if match is None or git_header_paths is not None:
                raise PatchValidationError("invalid_diff_header")
            git_header_paths = match.group(1), match.group(2)
            position += 1
            continue
        if line.startswith(("index ", "new file mode ", "deleted file mode ")):
            position += 1
            continue
        if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            raise PatchValidationError("rename_patch_rejected")
        if not line.startswith("--- "):
            raise PatchValidationError("invalid_diff_header")
        old_path = _header_path(line[4:], "a/", max_path_depth)
        position += 1
        if position >= len(lines) or not _line_text(lines[position]).startswith("+++ "):
            raise PatchValidationError("invalid_diff_header")
        new_path = _header_path(_line_text(lines[position])[4:], "b/", max_path_depth)
        position += 1
        if git_header_paths is not None:
            expected_git_paths = (
                (new_path, new_path)
                if old_path is None
                else (old_path, old_path)
                if new_path is None
                else (old_path, new_path)
            )
            if git_header_paths != expected_git_paths:
                raise PatchValidationError("invalid_diff_header")
        git_header_paths = None
        if old_path is not None and new_path is not None and old_path != new_path:
            raise PatchValidationError("rename_patch_rejected")
        path = new_path or old_path
        if path is None:
            raise PatchValidationError("invalid_diff_header")
        if old_path is not None and old_path not in file_manifest:
            raise PatchValidationError("patch_source_file_not_found")
        if old_path is None and path in file_manifest:
            raise PatchValidationError("patch_target_already_exists")
        hunks, additions, deletions, position = _parse_hunks(lines, position)
        if not hunks:
            raise PatchValidationError("invalid_diff_hunk")
        if old_path is not None:
            actual_path = normalized_manifest.get(_normalize_path(old_path))
            if actual_path is None:
                raise PatchValidationError("patch_source_file_not_found")
            if actual_path != old_path:
                raise PatchValidationError("ambiguous_patch_path")
        elif _normalize_path(path) in normalized_manifest:
            raise PatchValidationError("patch_target_already_exists")
        parsed_files.append(
            PatchFile(
                old_path=old_path,
                new_path=new_path,
                path=path,
                hunks=hunks,
                additions=additions,
                deletions=deletions,
            )
        )

    if not parsed_files:
        raise PatchValidationError("invalid_diff_header")
    if len({_normalize_path(item.path) for item in parsed_files}) != len(parsed_files):
        raise PatchValidationError("duplicate_patch_path")
    return parsed_files


def _normalize_path(path: str) -> str:
    return "/".join(
        unicodedata.normalize("NFC", part).casefold() for part in PurePosixPath(path).parts
    )


def _risk_flags(files: list[PatchFile], max_files: int) -> list[PatchRiskFlag]:
    flags: list[PatchRiskFlag] = []
    if len(files) > max_files:
        flags.append(
            PatchRiskFlag(
                category="broad_edit",
                severity="blocking",
                detail=f"Patch changes more than the configured {max_files} files.",
            )
        )
    for item in files:
        basename = PurePosixPath(item.path).name
        suffix = PurePosixPath(item.path).suffix.lower()
        if basename in _DEPENDENCY_FILES:
            flags.append(
                PatchRiskFlag(
                    category="dependency_change",
                    severity="high",
                    detail=f"Patch changes dependency manifest {item.path}.",
                )
            )
        if item.old_path is None and (
            suffix in _SCRIPT_SUFFIXES
            or suffix in _CONFIG_SUFFIXES
            or basename in _ALLOWED_BASENAMES
        ):
            flags.append(
                PatchRiskFlag(
                    category="executable_or_config_added",
                    severity="high",
                    detail=f"Patch adds executable or configuration file {item.path}.",
                )
            )
    return flags


def validate_patch(
    unified_diff: str,
    file_manifest: dict[str, int],
    max_files: int,
    max_path_depth: int,
) -> ParsedPatch:
    if redact_secrets(unified_diff) != unified_diff:
        raise PatchValidationError(
            "patch_contains_secret",
            [
                PatchRiskFlag(
                    category="secret_detected",
                    severity="blocking",
                    detail="Patch contains content matching a known secret pattern.",
                )
            ],
        )
    files = _parse_file_blocks(unified_diff, file_manifest, max_path_depth)
    if not any(item.additions or item.deletions for item in files):
        raise PatchValidationError("empty_patch")
    risks = _risk_flags(files, max_files)
    return ParsedPatch(
        files=files,
        additions=sum(item.additions for item in files),
        deletions=sum(item.deletions for item in files),
        risk_flags=risks,
    )


def analyze_patch_risks(
    unified_diff: str,
    file_manifest: dict[str, int],
    max_files: int,
    max_path_depth: int,
) -> tuple[bool, list[PatchRiskFlag]]:
    try:
        parsed = validate_patch(unified_diff, file_manifest, max_files, max_path_depth)
    except PatchValidationError as error:
        risks = error.risk_flags or [
            PatchRiskFlag(
                category="invalid_patch",
                severity="blocking",
                detail="Planner output failed deterministic patch validation.",
            )
        ]
        return False, risks
    return True, parsed.risk_flags


def _apply_hunks(original_lines: list[str], hunks: list[Hunk]) -> list[str]:
    output: list[str] = []
    cursor = 0
    for hunk in hunks:
        old_index = hunk.old_start - 1 if hunk.old_count else hunk.old_start
        if old_index < cursor or old_index > len(original_lines):
            raise PatchValidationError("patch_context_mismatch")
        output.extend(original_lines[cursor:old_index])
        new_index = hunk.new_start - 1 if hunk.new_count else hunk.new_start
        if new_index != len(output):
            raise PatchValidationError("patch_context_mismatch")
        cursor = old_index
        for hunk_line in hunk.lines:
            if hunk_line.operation == "+":
                output.append(hunk_line.content)
                continue
            if cursor >= len(original_lines):
                raise PatchValidationError("patch_context_mismatch")
            original = original_lines[cursor]
            if _line_text(original) != _line_text(hunk_line.content):
                raise PatchValidationError("patch_context_mismatch")
            cursor += 1
            if hunk_line.operation == " ":
                output.append(original)
    output.extend(original_lines[cursor:])
    return output


def _read_patch_source(
    root: Path,
    source_path: str,
    max_source_file_bytes: int,
) -> tuple[Path, list[str]]:
    relative = PurePosixPath(source_path)
    target = root.joinpath(*relative.parts)
    try:
        resolved_root = root.resolve()
        resolved_target = target.resolve(strict=True)
        resolved_target.relative_to(resolved_root)
        current = root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise PatchValidationError("patch_source_link_rejected")
        if not resolved_target.is_file() or resolved_target.stat().st_size > max_source_file_bytes:
            raise PatchValidationError("patch_source_too_large_or_not_file")
        content = resolved_target.read_text(encoding="utf-8")
    except PatchValidationError:
        raise
    except (OSError, UnicodeError, ValueError) as error:
        raise PatchValidationError("patch_source_unreadable") from error
    return target, content.splitlines(keepends=True)


def _validate_target_path(root: Path, relative_path: str, file_may_exist: bool) -> None:
    parts = PurePosixPath(relative_path).parts
    current = root
    for index, part in enumerate(parts):
        current = current / part
        if current.is_symlink():
            raise PatchValidationError("patch_source_link_rejected")
        if index < len(parts) - 1 and current.exists() and not current.is_dir():
            raise PatchValidationError("patch_target_path_conflict")
    if not file_may_exist and current.exists():
        raise PatchValidationError("patch_target_already_exists")


def validate_patch_against_source(
    snapshot_root: Path,
    parsed_patch: ParsedPatch,
    max_source_file_bytes: int,
) -> None:
    for patch_file in parsed_patch.files:
        if patch_file.old_path is None:
            original_lines: list[str] = []
        else:
            _, original_lines = _read_patch_source(
                snapshot_root,
                patch_file.old_path,
                max_source_file_bytes,
            )
        if patch_file.new_path is not None:
            _validate_target_path(
                snapshot_root,
                patch_file.new_path,
                file_may_exist=patch_file.old_path is not None,
            )
        _apply_hunks(original_lines, patch_file.hunks)


def apply_patch_to_working_copy(
    working_copy: Path,
    parsed_patch: ParsedPatch,
    max_source_file_bytes: int,
) -> None:
    for patch_file in parsed_patch.files:
        source_path = patch_file.old_path
        target_path = patch_file.new_path
        if source_path is None:
            original_lines: list[str] = []
        else:
            _, original_lines = _read_patch_source(
                working_copy,
                source_path,
                max_source_file_bytes,
            )
        output = _apply_hunks(original_lines, patch_file.hunks)

        if target_path is None:
            if source_path is None:
                raise PatchValidationError("invalid_diff_header")
            working_copy.joinpath(*PurePosixPath(source_path).parts).unlink()
            continue

        _validate_target_path(
            working_copy,
            target_path,
            file_may_exist=source_path is not None,
        )
        target = working_copy.joinpath(*PurePosixPath(target_path).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("".join(output), encoding="utf-8", newline="")
