"""The collector's source, tests and deployment live in PolicyEngine/microcosm-collector.

This repo only uses the deployed collector: the dashboard server reads from it,
and the production dashboard deploy checks that its read secret exists. The
directory the collector was developed in is removed, nothing here refers to it,
and no workflow or script here deploys the collector's Cloud Run service or
migration job.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Built from parts, so that this file does not match its own search.
REMOVED_DIRECTORY = "telemetry" + "-service"
REMOVED_WORKFLOW = f".github/workflows/{REMOVED_DIRECTORY}.yml"
REMOVED_PATH_REFERENCES = (f"{REMOVED_DIRECTORY}/", f"{REMOVED_DIRECTORY}.yml")
# Matched in any case, in every tracked file except Markdown documents and test
# modules (whose patterns and fixtures name these settings): the common ways a
# workflow, or a script one runs, deploys to Cloud Run (`gcloud … run deploy`,
# `run jobs` or `run services update|update-traffic|replace`, with global flags
# before `run` or as an argument list, and the Cloud Run deploy action) or reads
# the collector's deployment settings (as `vars.NAME`, `vars['NAME']` or
# `env.NAME`).
COLLECTOR_DEPLOYMENT_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        (
            rb"\bgcloud\b[^\n]*?\brun[\s\"',]+"
            rb"(?:deploy|jobs|services[\s\"',]+(?:update|replace))\b"
        ),
        rb"google-github-actions/deploy-cloudrun",
        rb"\bTELEMETRY_(?:PRODUCTION_SERVICE|SERVICE|MIGRATION_JOB|IMAGE_NAME)\b",
    )
)
TEST_MODULE_NAME = re.compile(
    r"^test_.*\.py$|_test\.py$|\.(?:test|spec)\.[cm]?[jt]sx?$"
)


def tracked_files() -> list[Path]:
    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout
    return [
        ROOT / relative_path.decode()
        for relative_path in listing.split(b"\0")
        if relative_path and (ROOT / relative_path.decode()).is_file()
    ]


def test_the_collector_directory_and_its_workflow_are_removed() -> None:
    # Ask git rather than the filesystem: switching an existing clone to this
    # commit leaves ignored files such as .venv/ and __pycache__/ on disk.
    listing = subprocess.run(
        ["git", "ls-files", "--", REMOVED_DIRECTORY, REMOVED_WORKFLOW],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert listing == ""


def test_no_tracked_file_refers_to_the_removed_collector_directory() -> None:
    referring_files = [
        str(tracked_path.relative_to(ROOT))
        for tracked_path in tracked_files()
        if any(
            reference.encode() in tracked_path.read_bytes()
            for reference in REMOVED_PATH_REFERENCES
        )
    ]

    assert referring_files == []


def test_no_tracked_file_deploys_the_collector() -> None:
    deploying_files = [
        str(tracked_path.relative_to(ROOT))
        for tracked_path in tracked_files()
        if tracked_path.suffix != ".md"
        and not TEST_MODULE_NAME.search(tracked_path.name)
        and any(
            pattern.search(tracked_path.read_bytes())
            for pattern in COLLECTOR_DEPLOYMENT_PATTERNS
        )
    ]

    assert deploying_files == []
