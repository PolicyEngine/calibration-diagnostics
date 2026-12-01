import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from evaluation_harness.contracts import FactContract, TypedPeriod
from evaluation_harness.frontend_bundle import (
    FRONTEND_BUNDLE_SCHEMA,
    verify_frontend_bundle,
)
from evaluation_harness.snapshot import SNAPSHOT_SCHEMA
from scripts.run_full_chronicle_evaluation import (
    BE_MICROCOSM_SOURCE_IDS,
    BE_SOURCE_IDS,
    run,
)


def fact(key: str, record_id: str, value: str) -> FactContract:
    return FactContract(
        fact_key=f"ledger.aggregate_fact.v2:{key:0<24}",
        source="statbel_population_structure",
        jurisdiction="BE",
        period=TypedPeriod.parse("calendar_year:2026"),
        geography_level="country",
        geography_id="BE",
        entity="person",
        measure="statbel.population",
        unit="count",
        value=Decimal(value),
        dimensions={},
        universe_constraints=(),
        provenance_class="administrative",
        lineage={"source_record_id": record_id},
    )


def write_snapshot(path: Path, facts: tuple[FactContract, ...]) -> None:
    path.mkdir()
    content = "".join(f"{row.to_json()}\n" for row in facts)
    (path / "facts.jsonl").write_text(content)
    (path / "snapshot_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": SNAPSHOT_SCHEMA,
                "snapshot_id": "chronicle-be-fixture",
                "fact_count": len(facts),
                "normalized_facts_sha256": hashlib.sha256(
                    content.encode()
                ).hexdigest(),
            }
        )
    )


def write_release(path: Path) -> None:
    release_id = "microcosm-be-fixture"
    release_path = path / "releases" / release_id
    release_path.mkdir(parents=True)
    documents = {
        "build_manifest.json": {
            "build_id": release_id,
            "chronicle": {"commit": "fixture-chronicle"},
        },
        "release_manifest.json": {"build": {"build_id": release_id}},
        "calibration_diagnostics.json": {
            "targets": [
                {
                    "metadata": {
                        "chronicle_record_ids": ["record-a", "record-b"]
                    }
                }
            ]
        },
    }
    for filename, payload in documents.items():
        (release_path / filename).write_text(json.dumps(payload))
    (path / "latest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "release_id": release_id,
                "paths": {
                    "build_manifest": (
                        f"releases/{release_id}/build_manifest.json"
                    ),
                    "release_manifest": (
                        f"releases/{release_id}/release_manifest.json"
                    ),
                    "calibration_diagnostics": (
                        f"releases/{release_id}/calibration_diagnostics.json"
                    ),
                },
            }
        )
    )


BUILD_FOLDER_RELEASE = "microcosm-be-2025-fixture"
BUILD_FOLDER_BUILD = "microcosm-be-2025-fixture-20261125T000000Z"


def write_build_folder_release(path: Path) -> None:
    """A release repository in the layout BE moves to: ``releases.json`` and
    ``releases/<release>/<build>/``, with no ``latest.json``."""

    folder = path / "releases" / BUILD_FOLDER_RELEASE / BUILD_FOLDER_BUILD
    folder.mkdir(parents=True)
    documents = {
        "build_manifest.json": {
            "release": BUILD_FOLDER_RELEASE,
            "build": BUILD_FOLDER_BUILD,
            "chronicle": {"commit": "fixture-chronicle"},
        },
        "release_manifest.json": {
            "schema_version": 1,
            "release": BUILD_FOLDER_RELEASE,
            "build": BUILD_FOLDER_BUILD,
        },
        "calibration_diagnostics.json": {
            "targets": [
                {
                    "metadata": {
                        "chronicle_record_ids": ["record-a", "record-b"]
                    }
                }
            ]
        },
    }
    for filename, payload in documents.items():
        (folder / filename).write_text(json.dumps(payload))
    (path / "releases.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "default": BUILD_FOLDER_RELEASE,
                "releases": {
                    BUILD_FOLDER_RELEASE: {
                        "role": "national",
                        "current": BUILD_FOLDER_BUILD,
                        "builds": {
                            BUILD_FOLDER_BUILD: {
                                "published_at": "2026-11-25T00:00:00+00:00",
                                "withdrawn": False,
                            }
                        },
                    }
                },
            }
        )
    )


def checkpoint_payload(source_id: str, supported_second_row: bool) -> dict:
    labels = {
        "microcosm_be_v04_axiom": "Microcosm-BE v0.4 × Axiom rules engine",
        "microcosm_be_v04_euromod": "Microcosm-BE v0.4 × EUROMOD BE_2025",
        "euromod_be2025_jrc_silc": (
            "EUROMOD BE_2025 on EU-SILC (JRC country report 2025)"
        ),
    }
    first_basis = {
        "microcosm_be_v04_axiom": "dataset_weights",
        "microcosm_be_v04_euromod": "calibration_measure",
        "euromod_be2025_jrc_silc": "engine_simulated",
    }[source_id]
    second_basis = "engine_simulated" if supported_second_row else "unsupported"
    # Standalone checkpoints must name their benchmark sources.
    standalone = (
        {"benchmark_sources": ["statbel_population_structure"]}
        if source_id not in BE_MICROCOSM_SOURCE_IDS
        else {}
    )
    return {
        **standalone,
        "schema_version": "microcosm_be.evaluation_source_checkpoint.v1",
        "source_id": source_id,
        "label": labels[source_id],
        "engine": f"{source_id}-engine",
        "dataset": f"{source_id}-dataset",
        "jurisdiction": "BE",
        "population_year": 2026,
        "provenance": "Fixture source provenance.",
        "inputs": {"chronicle_commit": "fixture-chronicle"},
        "rows": [
            {
                "row_key": "population_sum",
                "role": "target",
                "concept": "population sum",
                "period": 2026,
                "chronicle_record_ids": ["record-a", "record-b"],
                "benchmark_value": 30,
                "estimate": 31,
                "estimate_basis": first_basis,
                "unit": "persons",
                "note": "reviewed fixture estimate",
            },
            {
                "row_key": "population_validation",
                "role": "validation",
                "concept": "population validation",
                "period": 2026,
                "chronicle_record_ids": ["record-c"],
                "benchmark_value": 40,
                "estimate": 39 if supported_second_row else None,
                "estimate_basis": second_basis,
                "unit": "persons",
                "note": "reviewed fixture support decision",
            },
        ],
    }


def test_be_end_to_end_publishes_three_source_frontend_bundle(
    tmp_path: Path,
) -> None:
    snapshot = tmp_path / "snapshot"
    write_snapshot(
        snapshot,
        (
            fact("a", "record-a", "10"),
            fact("b", "record-b", "20"),
            fact("c", "record-c", "40"),
        ),
    )
    release = tmp_path / "release"
    write_release(release)
    checkpoints: list[Path] = []
    for source_id in BE_SOURCE_IDS:
        path = tmp_path / f"{source_id}.json"
        path.write_text(
            json.dumps(
                checkpoint_payload(
                    source_id,
                    supported_second_row=(
                        source_id != "euromod_be2025_jrc_silc"
                    ),
                )
            )
        )
        checkpoints.append(path)

    output = tmp_path / "run"
    run(
        snapshot,
        None,
        None,
        output,
        jurisdictions=["BE"],
        precomputed_checkpoints=checkpoints,
        microcosm_release_dir=release,
    )

    bundle = output / "frontend"
    manifest = json.loads((bundle / "manifest.json").read_text())
    assert manifest["schema_version"] == FRONTEND_BUNDLE_SCHEMA
    assert manifest["jurisdictions"] == ["BE"]
    assert manifest["source_ids"] == sorted(BE_SOURCE_IDS)
    assert manifest["fact_count"] == 3
    assert set(manifest["partitions"]) == {
        "summary",
        "groups",
        "fact_index",
        "facts",
    }
    summary = json.loads((bundle / "summary.json").read_text())
    assert [row["source_id"] for row in summary["sources"]] == sorted(
        BE_SOURCE_IDS
    )
    assert {row["result_count"] for row in summary["sources"]} == {1, 2}
    assert all("score" in row and "performance_buckets" in row for row in summary["sources"])
    for partition in (
        manifest["partitions"]["summary"],
        manifest["partitions"]["groups"],
        manifest["partitions"]["fact_index"],
        *manifest["partitions"]["facts"],
    ):
        assert hashlib.sha256((bundle / partition["path"]).read_bytes()).hexdigest() == partition["sha256"]


def test_be_run_summary_records_the_build_releases_json_selects(
    tmp_path: Path,
) -> None:
    snapshot = tmp_path / "snapshot"
    write_snapshot(
        snapshot,
        (
            fact("a", "record-a", "10"),
            fact("b", "record-b", "20"),
            fact("c", "record-c", "40"),
        ),
    )
    release = tmp_path / "release"
    write_build_folder_release(release)
    checkpoints: list[Path] = []
    for source_id in BE_SOURCE_IDS:
        path = tmp_path / f"{source_id}.json"
        path.write_text(
            json.dumps(checkpoint_payload(source_id, supported_second_row=True))
        )
        checkpoints.append(path)

    output = tmp_path / "run"
    run(
        snapshot,
        None,
        None,
        output,
        jurisdictions=["BE"],
        precomputed_checkpoints=checkpoints,
        microcosm_release_dir=release,
    )

    folder = f"releases/{BUILD_FOLDER_RELEASE}/{BUILD_FOLDER_BUILD}"
    recorded = json.loads((output / "summary.json").read_text())[
        "microcosm_be_release"
    ]
    assert recorded["release_id"] == f"{BUILD_FOLDER_RELEASE}/{BUILD_FOLDER_BUILD}"
    assert recorded["resolver_provenance"] == "local_release_directory"
    assert recorded["artifact_paths"] == {
        "build_manifest": f"{folder}/build_manifest.json",
        "release_manifest": f"{folder}/release_manifest.json",
        "calibration_diagnostics": f"{folder}/calibration_diagnostics.json",
    }
    assert recorded["artifact_sha256"] == {
        label: hashlib.sha256((release / path).read_bytes()).hexdigest()
        for label, path in recorded["artifact_paths"].items()
    }
    assert recorded["calibration_target_record_id_count"] == 2


def write_be_inputs(tmp_path: Path) -> tuple[Path, Path, list[Path]]:
    snapshot = tmp_path / "snapshot"
    write_snapshot(
        snapshot,
        (
            fact("a", "record-a", "10"),
            fact("b", "record-b", "20"),
            fact("c", "record-c", "40"),
        ),
    )
    release = tmp_path / "release"
    write_release(release)
    microcosm = []
    for source_id in BE_MICROCOSM_SOURCE_IDS:
        path = tmp_path / f"{source_id}.json"
        path.write_text(
            json.dumps(checkpoint_payload(source_id, supported_second_row=True))
        )
        microcosm.append(path)
    return snapshot, release, microcosm


STANDALONE_INPUT_BASIS = (
    "EUROMOD totals simulated on uprated EU-SILC survey input, not "
    "administrative statistics."
)


def standalone_payload(source_id: str, rows: list[dict]) -> dict:
    payload = checkpoint_payload("euromod_be2025_jrc_silc", supported_second_row=True)
    payload.update(
        {
            "source_id": source_id,
            "label": f"{source_id} label",
            # A source other than a Microcosm build opens its provenance with
            # its presentation input_basis (the bundle publisher refuses
            # anything else).
            "provenance": STANDALONE_INPUT_BASIS,
            "presentation": {
                "input_basis": STANDALONE_INPUT_BASIS,
                "system_year": "2025",
            },
            "rows": rows,
        }
    )
    payload["inputs"] = {"chronicle_commit": "another-chronicle-commit"}
    return payload


def cells_by_record(bundle: Path) -> dict[str, dict]:
    manifest = json.loads((bundle / "manifest.json").read_text())
    cells: dict[str, dict] = {}
    for partition in manifest["partitions"]["facts"]:
        for row in json.loads((bundle / partition["path"]).read_text())["rows"]:
            cells[row["provenance"]["source_record_id"]] = row["sources"]
    return cells


def test_be_runs_standalone_checkpoints_on_their_own_surface_out_of_sample(
    tmp_path: Path,
) -> None:
    snapshot, release, microcosm = write_be_inputs(tmp_path)
    base_rows = checkpoint_payload("euromod_be2025_jrc_silc", True)["rows"]
    # A different surface: the summed row alone, on record IDs the release
    # targets, plus a second standalone source compared on record-c only.  Neither
    # shares the Microcosm checkpoints' surface or Chronicle commit.
    first = tmp_path / "euromod_be2025_jrc_silc.json"
    first.write_text(
        json.dumps(standalone_payload("euromod_be2025_jrc_silc", base_rows[:1]))
    )
    second = tmp_path / "euromod_be2026_jrc_silc.json"
    second.write_text(
        json.dumps(standalone_payload("euromod_be2026_jrc_silc", base_rows[1:]))
    )

    output = tmp_path / "run"
    run(
        snapshot,
        None,
        None,
        output,
        jurisdictions=["BE"],
        precomputed_checkpoints=[second, *microcosm, first],
        microcosm_release_dir=release,
    )

    bundle = output / "frontend"
    manifest = verify_frontend_bundle(bundle)
    assert manifest["source_ids"] == sorted(
        [*BE_MICROCOSM_SOURCE_IDS, "euromod_be2025_jrc_silc", "euromod_be2026_jrc_silc"]
    )
    cells = cells_by_record(bundle)
    assert cells["record-a"]["microcosm_be_v04_axiom"]["calibration_exposure"] == (
        "direct_calibration_target"
    )
    # Release target IDs reach the Microcosm checkpoints only: the standalone
    # EUROMOD row on the same record IDs is out of sample, not a related
    # calibration family.
    assert cells["record-a"]["euromod_be2025_jrc_silc"]["calibration_exposure"] == (
        "out_of_sample"
    )
    assert cells["record-c"]["euromod_be2026_jrc_silc"]["estimate"] == "39"
    assert cells["record-c"]["euromod_be2025_jrc_silc"]["status"] == (
        "unsupported_concept"
    )

    run_summary = json.loads((output / "summary.json").read_text())
    assert run_summary["microcosm_be_release"][
        "calibration_exposure_source_ids"
    ] == list(BE_MICROCOSM_SOURCE_IDS)
    recorded = run_summary["precomputed_checkpoints"]
    assert recorded["euromod_be2025_jrc_silc"]["calibration_exposure_counts"] == {
        "out_of_sample": 1
    }
    assert recorded["euromod_be2025_jrc_silc"]["presentation"] == {
        "input_basis": STANDALONE_INPUT_BASIS,
        "system_year": "2025",
    }
    assert "presentation" not in recorded["microcosm_be_v04_axiom"]
    summary = json.loads((bundle / "summary.json").read_text())
    by_source = {row["source_id"]: row for row in summary["sources"]}
    assert by_source["euromod_be2025_jrc_silc"]["label"] == (
        "euromod_be2025_jrc_silc label"
    )
    assert by_source["euromod_be2025_jrc_silc"]["provenance"].startswith("EUROMOD")
    # Belgium keeps its Microcosm calibration-sample groups.
    groups = json.loads((bundle / "groups.json").read_text())["groups"]
    assert any(row["dimension"] == "populace_calibration_sample" for row in groups)


def test_be_still_requires_the_microcosm_pair_on_one_surface(tmp_path: Path) -> None:
    snapshot, release, microcosm = write_be_inputs(tmp_path)
    standalone = tmp_path / "euromod_be2025_jrc_silc.json"
    standalone.write_text(
        json.dumps(checkpoint_payload("euromod_be2025_jrc_silc", True))
    )

    def run_with(paths: list[Path], name: str) -> None:
        run(
            snapshot,
            None,
            None,
            tmp_path / name,
            jurisdictions=["BE"],
            precomputed_checkpoints=paths,
            microcosm_release_dir=release,
        )

    with pytest.raises(ValueError, match="two Microcosm checkpoints"):
        run_with(microcosm, "no-standalone")
    with pytest.raises(ValueError, match="two Microcosm checkpoints"):
        run_with([microcosm[0], standalone], "one-microcosm")

    narrowed = checkpoint_payload("microcosm_be_v04_euromod", True)
    narrowed["rows"] = narrowed["rows"][:1]
    microcosm[1].write_text(json.dumps(narrowed))
    with pytest.raises(ValueError, match="same Chronicle row surface"):
        run_with([*microcosm, standalone], "different-surface")


def test_be_refuses_a_standalone_checkpoint_for_another_jurisdiction(
    tmp_path: Path,
) -> None:
    snapshot, release, microcosm = write_be_inputs(tmp_path)
    foreign = standalone_payload("euromod_fr2026_jrc_silc", [])
    foreign["jurisdiction"] = "FR"
    path = tmp_path / "euromod_fr2026_jrc_silc.json"
    path.write_text(json.dumps(foreign))
    with pytest.raises(ValueError, match="declares FR"):
        run(
            snapshot,
            None,
            None,
            tmp_path / "run",
            jurisdictions=["BE"],
            precomputed_checkpoints=[*microcosm, path],
            microcosm_release_dir=release,
        )
