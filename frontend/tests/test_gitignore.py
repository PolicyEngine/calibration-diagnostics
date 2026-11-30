import subprocess
from os import devnull
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "path", (".next/trace", "frontend/.next/", "frontend/app/.next/trace")
)
def test_next_build_artifacts_are_ignored(path):
    result = subprocess.run(
        [
            "git",
            "-c",
            f"core.excludesFile={devnull}",
            "check-ignore",
            "--no-index",
            path,
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr or f"{path} is not ignored"


def test_next_build_artifacts_are_untracked():
    tracked = subprocess.check_output(
        ["git", "ls-files", "--", ":(glob)**/.next/**"], cwd=ROOT, text=True
    )
    assert not tracked, tracked
