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
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Built from parts, so that this file does not match its own search.
REMOVED_DIRECTORY = "telemetry" + "-service"
REMOVED_WORKFLOW = f".github/workflows/{REMOVED_DIRECTORY}.yml"
REMOVED_PATH_REFERENCES = (f"{REMOVED_DIRECTORY}/", f"{REMOVED_DIRECTORY}.yml")
# Separates `gcloud`'s words in a shell command, a continued command or an
# argument list: whitespace, line breaks, quotes, commas and backslashes.
GCLOUD_WORD_SEPARATOR = rb"[\s\"',\\]+"
# Matched in any case, in every tracked file except Markdown documents and test
# modules (whose patterns and fixtures name these settings): a Cloud Run command
# that changes a service or job (`run deploy`, `run services update`,
# `update-traffic` or `replace`, `run jobs deploy`, `create`, `update`,
# `replace` or `execute`) within 200 characters after `gcloud`, so across global
# flags, a folded YAML block, a continued command or an argument list; the Cloud
# Run deploy action; or the collector's deployment settings (as `vars.NAME`,
# `vars['NAME']` or `env.NAME`).
COLLECTOR_DEPLOYMENT_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rb"\bgcloud\b[\s\S]{0,200}?\brun"
        + GCLOUD_WORD_SEPARATOR
        + rb"(?:deploy|services"
        + GCLOUD_WORD_SEPARATOR
        + rb"(?:update-traffic|update|replace)|jobs"
        + GCLOUD_WORD_SEPARATOR
        + rb"(?:deploy|create|update|replace|execute))(?=[\s\"',\\]|$)",
        rb"google-github-actions/deploy-cloudrun\b",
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


def collector_deploying_files(files: Iterable[tuple[str, bytes]]) -> list[str]:
    """Return the paths, relative to the repository, whose content deploys the collector."""
    return [
        relative_path
        for relative_path, content in files
        if not relative_path.endswith(".md")
        and not TEST_MODULE_NAME.search(Path(relative_path).name)
        and any(pattern.search(content) for pattern in COLLECTOR_DEPLOYMENT_PATTERNS)
    ]


# Files that deploy the collector, in the forms the patterns must find.
DEPLOYS_THE_COLLECTOR = (
    (".github/workflows/one-line.yml", b"run: gcloud run deploy collector --image x\n"),
    (
        ".github/workflows/folded.yml",
        b'run: >-\n  gcloud --project "$PROJECT_ID"\n  run deploy collector\n',
    ),
    (
        "scripts/continued.sh",
        b'gcloud --project "$PROJECT_ID" \\\n  run services update-traffic collector\n',
    ),
    ("scripts/beta.sh", b"gcloud beta run services update collector --image x\n"),
    ("scripts/replace.sh", b"gcloud run services replace service.yaml\n"),
    (
        "scripts/arguments.py",
        b'subprocess.run(["gcloud", "run", "jobs", "execute", "migrate"])\n',
    ),
    (
        "scripts/argument-per-line.py",
        b'subprocess.run(\n    [\n        "gcloud",\n        "run",\n        "deploy",\n    ]\n)\n',
    ),
    (
        ".github/workflows/action.yml",
        b"uses: google-github-actions/deploy-cloudrun@v2\n",
    ),
    (
        ".github/workflows/setting.yml",
        b"service: ${{ vars['telemetry_service'] }}\n",
    ),
)
# Files that deploy nothing, or that the search skips.
DEPLOYS_NOTHING = (
    (
        ".github/workflows/secret-check.yml",
        b'run: gcloud secrets describe "$READ_SECRET_NAME" --format=none\n',
    ),
    (
        ".github/scripts/comment.sh",
        b"# After gcloud authenticates, run deploy-frontend.\n",
    ),
    ("scripts/read-only.sh", b"gcloud run jobs describe migrate\n"),
    (
        ".github/workflows/deploy-account.yml",
        b"account: ${{ secrets.TELEMETRY_GCP_DEPLOY_SERVICE_ACCOUNT }}\n",
    ),
    ("docs/collector.md", b"gcloud run deploy collector\n"),
    ("frontend/tests/test_fixture.py", b"vars.TELEMETRY_SERVICE\n"),
    ("frontend/lib/fixture.test.ts", b"gcloud run deploy collector\n"),
)


def test_collector_deploy_search_finds_deploys_and_only_deploys() -> None:
    assert collector_deploying_files(DEPLOYS_THE_COLLECTOR) == [
        relative_path for relative_path, _ in DEPLOYS_THE_COLLECTOR
    ]
    assert collector_deploying_files(DEPLOYS_NOTHING) == []


def test_no_tracked_file_deploys_the_collector() -> None:
    deploying_files = collector_deploying_files(
        (str(tracked_path.relative_to(ROOT)), tracked_path.read_bytes())
        for tracked_path in tracked_files()
    )

    assert deploying_files == []
