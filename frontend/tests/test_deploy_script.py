"""The deployment requires its configuration and passes no Hugging Face token."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github/scripts/deploy-dashboard.sh"
CONFIGURATION = (
    "MODAL_TOKEN_ID",
    "MODAL_TOKEN_SECRET",
    "MICROCOSM_MODAL_KEY",
    "MICROCOSM_MODAL_SECRET",
    "MICROCOSM_TELEMETRY_COLLECTOR_URL",
    "VERCEL_TOKEN",
    "VERCEL_AUTOMATION_BYPASS_SECRET",
)
# The Hugging Face token settings the deployment once read or passed on. The
# dashboard reads calibration data from the collector's store, so it needs none.
HUGGING_FACE_TOKEN_SETTINGS = (
    "HF_RELEASE_READ_TOKEN",
    "HF_TOKEN",
    "HUGGINGFACE_TOKEN",
    "POPULACE_UK_STAGING_HF_TOKEN",
)
# The settings the Vercel candidate receives with `vercel deploy --env`.
CANDIDATE_ENVIRONMENT = {
    "MICROCOSM_CALCULATION_URL",
    "MICROCOSM_MODAL_KEY",
    "MICROCOSM_MODAL_SECRET",
    "MICROCOSM_TELEMETRY_COLLECTOR_URL",
    "MICROCOSM_BACKEND_SOURCE_COMMIT",
}


def _environment():
    """The complete configuration, without any Hugging Face token the shell has."""
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in HUGGING_FACE_TOKEN_SETTINGS
    }
    return {**environment, **{name: f"test-{name}" for name in CONFIGURATION}}


def test_missing_configuration_stops_deployment_without_printing_secrets():
    environment = _environment()
    environment.pop("VERCEL_TOKEN")
    result = subprocess.run(
        ["bash", str(SCRIPT), "require-configuration"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "VERCEL_TOKEN" in result.stderr
    assert "test-" not in result.stdout + result.stderr


def test_complete_configuration_without_a_hugging_face_token_passes():
    result = subprocess.run(
        ["bash", str(SCRIPT), "require-configuration"],
        env=_environment(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_frontend_receives_no_hugging_face_token(tmp_path):
    arguments_file = tmp_path / "arguments.json"
    stub = tmp_path / "bunx"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "Path(os.environ['ARGUMENTS_FILE']).write_text(json.dumps(sys.argv[1:]))\n"
        "print('https://candidate.vercel.app')\n"
    )
    stub.chmod(0o755)
    environment = {
        **_environment(),
        # A former token still present in the job's environment is not passed on.
        **{name: f"test-former-{name}" for name in HUGGING_FACE_TOKEN_SETTINGS},
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "ARGUMENTS_FILE": str(arguments_file),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "VERCEL_CLI_VERSION": "58.8.0",
        "VERCEL_PROJECT_ID": "test-project",
        "MICROCOSM_CALCULATION_URL": "https://test.modal.run",
        "MICROCOSM_BACKEND_SOURCE_COMMIT": "test-commit",
    }
    result = subprocess.run(
        ["bash", str(SCRIPT), "deploy-frontend"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    arguments = json.loads(arguments_file.read_text())
    passed_environment_names = {
        arguments[position + 1].split("=", 1)[0]
        for position, argument in enumerate(arguments)
        if argument == "--env"
    }
    assert passed_environment_names == CANDIDATE_ENVIRONMENT
    assert not any("test-former-" in argument for argument in arguments)
    assert not any(
        name in argument
        for argument in arguments
        for name in HUGGING_FACE_TOKEN_SETTINGS
    )


READ_SECRET_METADATA_CALL = [
    "secrets",
    "describe",
    "test-read-secret",
    "--project",
    "test-project",
    "--format=none",
]


def _read_secret_check(tmp_path, gcloud_exit_code=0, **configuration):
    """Run check-read-secret-exists with a gcloud that records every call.

    Returns the script's result and the arguments of each gcloud call, in order.
    """
    calls_file = tmp_path / "gcloud-calls.jsonl"
    stub = tmp_path / "gcloud"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "with open(os.environ['GCLOUD_CALLS_FILE'], 'a') as calls:\n"
        "    calls.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"sys.exit({gcloud_exit_code})\n"
    )
    stub.chmod(0o755)
    environment = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GCLOUD_CALLS_FILE": str(calls_file),
        **configuration,
    }
    result = subprocess.run(
        ["bash", str(SCRIPT), "check-read-secret-exists"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    gcloud_calls = (
        [json.loads(call) for call in calls_file.read_text().splitlines()]
        if calls_file.exists()
        else []
    )
    return result, gcloud_calls


def test_read_secret_check_reads_only_the_secret_metadata(tmp_path):
    result, gcloud_calls = _read_secret_check(
        tmp_path, PROJECT_ID="test-project", READ_SECRET_NAME="test-read-secret"
    )
    assert result.returncode == 0
    # Every call is recorded, so any other call, such as one that reads the
    # secret's value with `gcloud secrets versions access`, fails this test.
    assert gcloud_calls == [READ_SECRET_METADATA_CALL]


def test_missing_read_secret_stops_deployment(tmp_path):
    result, gcloud_calls = _read_secret_check(
        tmp_path,
        gcloud_exit_code=1,
        PROJECT_ID="test-project",
        READ_SECRET_NAME="test-read-secret",
    )
    assert result.returncode != 0
    assert "test-read-secret" in result.stderr
    assert gcloud_calls == [READ_SECRET_METADATA_CALL]


@pytest.mark.parametrize("missing_name", ["PROJECT_ID", "READ_SECRET_NAME"])
@pytest.mark.parametrize("missing_value", [None, ""], ids=["unset", "empty"])
def test_read_secret_check_requires_its_configuration(
    tmp_path, missing_name, missing_value
):
    # GitHub Actions expands `${{ vars.NAME }}` to an empty string when the
    # variable doesn't exist, so the deploy passes an empty value, not none.
    configuration = {"PROJECT_ID": "test-project", "READ_SECRET_NAME": "test-secret"}
    if missing_value is None:
        configuration.pop(missing_name)
    else:
        configuration[missing_name] = missing_value
    result, gcloud_calls = _read_secret_check(tmp_path, **configuration)
    assert result.returncode != 0
    assert missing_name in result.stderr
    assert gcloud_calls == []
