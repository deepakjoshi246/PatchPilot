from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel

SAFE_TEST_COMMANDS = frozenset({"python -m pytest"})

_PYTHON_MANIFESTS = {"pyproject.toml", "setup.py", "requirements.txt"}


class ManifestEvidence(BaseModel):
    ecosystem: Literal["python", "node"]
    path: str
    kind: str


class TestCommandSuggestion(BaseModel):
    ecosystem: Literal["python", "node"]
    package_manager: str
    working_directory: str
    command: str
    evidence: str
    requires_confirmation: bool


class ProjectInventory(BaseModel):
    detected_stacks: list[str]
    package_managers: list[str]
    manifest_evidence: list[ManifestEvidence]
    candidate_test_commands: list[TestCommandSuggestion]
    unsupported: bool


def _project_directory(path: str) -> str:
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent


def _package_manager(
    files: set[str],
    project_directory: str,
    ecosystem: Literal["python", "node"],
) -> tuple[str, str]:
    project_files = {
        PurePosixPath(path).name for path in files if _project_directory(path) == project_directory
    }

    choices: tuple[tuple[str, str], ...]
    if ecosystem == "python":
        choices = (
            ("uv.lock", "uv"),
            ("poetry.lock", "poetry"),
            ("Pipfile.lock", "pipenv"),
            ("Pipfile", "pipenv"),
            ("requirements.txt", "pip"),
            ("setup.py", "pip"),
            ("pyproject.toml", "pip"),
        )
    else:
        choices = (
            ("pnpm-lock.yaml", "pnpm"),
            ("yarn.lock", "yarn"),
            ("package-lock.json", "npm"),
            ("npm-shrinkwrap.json", "npm"),
            ("package.json", "npm"),
        )

    for evidence_name, manager in choices:
        if evidence_name in project_files:
            path = f"{project_directory}/{evidence_name}" if project_directory else evidence_name
            return manager, path
    raise RuntimeError("Supported project manifest has no package-manager evidence.")


def detect_project(file_paths: list[str]) -> ProjectInventory:
    files = set(file_paths)
    evidence: list[ManifestEvidence] = []
    commands: list[TestCommandSuggestion] = []
    detected_stacks: set[str] = set()
    package_managers: set[str] = set()
    seen_projects: set[tuple[str, str]] = set()

    for path in sorted(files):
        basename = PurePosixPath(path).name
        if basename in _PYTHON_MANIFESTS:
            ecosystem: Literal["python", "node"] = "python"
            kind = "python_manifest"
        elif basename == "package.json":
            ecosystem = "node"
            kind = "node_manifest"
        else:
            continue

        project_directory = _project_directory(path)
        detected_stacks.add(ecosystem)
        evidence.append(ManifestEvidence(ecosystem=ecosystem, path=path, kind=kind))
        project_key = (ecosystem, project_directory)
        if project_key in seen_projects:
            continue
        seen_projects.add(project_key)

        manager, manager_evidence = _package_manager(files, project_directory, ecosystem)
        package_managers.add(manager)
        command = "python -m pytest" if ecosystem == "python" else f"{manager} test"
        commands.append(
            TestCommandSuggestion(
                ecosystem=ecosystem,
                package_manager=manager,
                working_directory=project_directory,
                command=command,
                evidence=path,
                requires_confirmation=command not in SAFE_TEST_COMMANDS,
            )
        )
        if manager_evidence != path:
            evidence.append(
                ManifestEvidence(
                    ecosystem=ecosystem,
                    path=manager_evidence,
                    kind="package_manager_lockfile",
                )
            )

    return ProjectInventory(
        detected_stacks=sorted(detected_stacks),
        package_managers=sorted(package_managers),
        manifest_evidence=sorted(evidence, key=lambda item: (item.path, item.kind)),
        candidate_test_commands=sorted(
            commands,
            key=lambda item: (item.working_directory, item.ecosystem),
        ),
        unsupported=not detected_stacks,
    )
