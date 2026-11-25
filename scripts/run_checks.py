from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Sequence


ROOT = Path(__file__).resolve().parents[1]
NPM = ["cmd.exe", "/c", "npm"] if os.name == "nt" else ["npm"]

CHECKS: dict[str, list[tuple[list[str], Path]]] = {
    "backend": [
        (["uv", "run", "--directory", str(ROOT / "services/api"), "ruff", "check", "src", "tests"], ROOT),
        (["uv", "run", "--directory", str(ROOT / "services/api"), "ruff", "format", "--check", "src", "tests"], ROOT),
        (["uv", "run", "--directory", str(ROOT / "services/api"), "mypy", "src"], ROOT),
        (["uv", "run", "--directory", str(ROOT / "services/api"), "pytest", "tests"], ROOT),
    ],
    "runner": [
        (["uv", "run", "--directory", str(ROOT / "services/runner"), "ruff", "check", "runner", "tests"], ROOT),
        (["uv", "run", "--directory", str(ROOT / "services/runner"), "ruff", "format", "--check", "runner", "tests"], ROOT),
        (["uv", "run", "--directory", str(ROOT / "services/runner"), "mypy", "runner"], ROOT),
        (["uv", "run", "--directory", str(ROOT / "services/runner"), "pytest", "tests"], ROOT),
    ],
    "frontend": [
        (NPM + ["run", "lint"], ROOT / "apps/web"),
        (NPM + ["run", "typecheck"], ROOT / "apps/web"),
        (NPM + ["run", "format:check"], ROOT / "apps/web"),
        (NPM + ["run", "test"], ROOT / "apps/web"),
    ],
}


def run_checks(target: str) -> int:
    failed = False
    for command, working_directory in CHECKS[target]:
        print(f"> {' '.join(command)}", flush=True)
        try:
            result = subprocess.run(command, cwd=working_directory, check=False)
        except FileNotFoundError as error:
            print(f"Required command is unavailable: {error.filename}", file=sys.stderr)
            return 127
        if result.returncode != 0:
            failed = True
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run PatchPilot quality gates.")
    parser.add_argument("target", choices=sorted(CHECKS))
    args = parser.parse_args(argv)
    return run_checks(args.target)


if __name__ == "__main__":
    raise SystemExit(main())
