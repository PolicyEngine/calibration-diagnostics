from pathlib import Path

from scripts.verify_evaluation_harness import build_commands


def test_default_manual_verification_matches_the_public_harness_checks() -> None:
    commands = build_commands()

    assert [label for label, _ in commands] == [
        "Install locked harness dependencies",
        "Run the Python harness suite",
        "Run the Public CPS + Tax-Calculator numerical gate",
    ]
    assert commands[0][1] == [
        "uv",
        "sync",
        "--frozen",
        "--extra",
        "taxcalc-cps",
    ]
    assert commands[-1][1][-1] == "scripts/verify_taxcalc_cps_adapter.py"


def test_local_inputs_enable_the_microcosm_and_acs_numerical_gates() -> None:
    commands = build_commands(
        microcosm_dataset=Path("/data/microcosm.h5"),
        acs_pums_aggregates=Path("/data/acs.parquet"),
    )

    assert commands[0][1][-2:] == ["--extra", "microcosm"]
    assert commands[-2][1][-2:] == [
        "scripts/verify_microcosm_adapter.py",
        "/data/microcosm.h5",
    ]
    assert commands[-1][1][-2:] == ["--aggregates", "/data/acs.parquet"]


def test_cps_asec_aggregates_enable_the_raw_cps_asec_numerical_gate() -> None:
    commands = build_commands(cps_asec_aggregates=Path("/data/cps-asec.parquet"))

    assert commands[0][1] == [
        "uv",
        "sync",
        "--frozen",
        "--extra",
        "taxcalc-cps",
    ]
    assert commands[-1] == (
        "Run the Raw CPS ASEC numerical gate",
        [
            "uv",
            "run",
            "python",
            "scripts/verify_cps_asec_adapter.py",
            "--aggregates",
            "/data/cps-asec.parquet",
        ],
    )


def test_every_local_gate_runs_after_the_public_gate_in_a_fixed_order() -> None:
    commands = build_commands(
        microcosm_dataset=Path("/data/microcosm.h5"),
        acs_pums_aggregates=Path("/data/acs.parquet"),
        cps_asec_aggregates=Path("/data/cps-asec.parquet"),
    )

    assert [label for label, _ in commands[2:]] == [
        "Run the Public CPS + Tax-Calculator numerical gate",
        "Run the Microcosm + PolicyEngine-US numerical gate",
        "Run the Raw ACS PUMS numerical gate",
        "Run the Raw CPS ASEC numerical gate",
    ]
