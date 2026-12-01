import hashlib
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from evaluation_harness.contracts import (
    AggregateQuery,
    AlignmentQuality,
    CalibrationExposure,
    CapabilityResult,
    CapabilityStatus,
    ExecutionMethod,
    FactContract,
    MappingQuality,
    PeriodTreatment,
    SourceType,
    TypedPeriod,
)
from evaluation_harness import frontend_bundle as frontend_bundle_module
from evaluation_harness.execution import EvaluationResult
from evaluation_harness.frontend_bundle import (
    DEFAULT_SOURCE_LABELS,
    FRONTEND_BUNDLE_SCHEMA,
    _build_groups,
    _performance_buckets,
    frontend_bundle_partitions,
    publish_frontend_bundle,
    verify_frontend_bundle,
)
from evaluation_harness.full_run import build_run_summary, build_scored_results
from evaluation_harness.publisher import publish_run
from evaluation_harness.snapshot import SNAPSHOT_SCHEMA


def fact(
    key: str,
    *,
    source: str = "irs_soi",
    measure: str = "irs_soi.adjusted_gross_income",
    period: str = "tax_year:2024",
    geography_level: str = "country",
    geography_id: str = "0100000US",
    entity: str = "tax_unit",
    unit: str = "usd",
    value: str = "100",
    jurisdiction: str = "US",
) -> FactContract:
    return FactContract(
        fact_key=key,
        source=source,
        jurisdiction=jurisdiction,
        period=TypedPeriod.parse(period),
        geography_level=geography_level,
        geography_id=geography_id,
        entity=entity,
        measure=measure,
        unit=unit,
        value=Decimal(value),
        dimensions={"filing_status": "all"},
        universe_constraints=({"domain": "all_people"},),
        provenance_class="administrative",
        label=f"Label for {key}",
        lineage={"source_record_id": f"record-{key}"},
        source_metadata={
            "url": "https://example.test/source.csv",
            "source_table": "Example table",
            "source_sha256": "a" * 64,
        },
    )


def supported(chronicle_fact: FactContract, source_id: str) -> CapabilityResult:
    return CapabilityResult(
        snapshot_id="chronicle-test",
        fact_key=chronicle_fact.fact_key,
        source_id=source_id,
        source_type=SourceType.MODEL_DATASET_PAIR,
        mapping_release=f"{source_id}-mapping-v1",
        status=CapabilityStatus.MODEL,
        reason_code=None,
        reason_detail=None,
        execution_method=ExecutionMethod.MODEL,
        mapping_id=f"{source_id}-agi",
        mapping_quality=MappingQuality.EXACT,
        fact_period=chronicle_fact.period,
        population_period=TypedPeriod.parse("tax_year:2024"),
        policy_period=TypedPeriod.parse("tax_year:2024"),
        period_treatment=PeriodTreatment.NATIVE,
        alignment_id=None,
        alignment_quality=AlignmentQuality.NONE,
        entity=chronicle_fact.entity,
        weight_variable="weight",
        required_variables=("agi",),
        geography_method="fixed_country",
        query=AggregateQuery(
            operation="weighted_sum",
            value_expression="agi",
            weight="weight",
        ),
        calibration_exposure=CalibrationExposure.EXTERNAL_VALIDATION,
        score_eligible=True,
    )


def unsupported(
    chronicle_fact: FactContract,
    source_id: str,
    *,
    status: CapabilityStatus,
    reason_code: str,
) -> CapabilityResult:
    return CapabilityResult.unsupported(
        snapshot_id="chronicle-test",
        fact=chronicle_fact,
        source_id=source_id,
        source_type=SourceType.MODEL_DATASET_PAIR,
        mapping_release=f"{source_id}-mapping-v1",
        status=status,
        reason_code=reason_code,
        reason_detail=f"Detail for {reason_code}",
    )


def result(cell: CapabilityResult, estimate: str) -> EvaluationResult:
    return EvaluationResult.from_capability(
        cell,
        estimate=Decimal(estimate),
        dataset_version=f"{cell.source_id}-data-v1",
        model_version=f"{cell.source_id}-model-v1",
    )


def published_inputs(
    tmp_path: Path,
    *,
    include_non_us_snapshot_fact: bool = False,
    include_excluded_geography_fact: bool = False,
) -> tuple[Path, Path]:
    facts = (
        fact("fact-a"),
        fact(
            "fact-b",
            source="census_acs",
            measure="census_acs.population",
            geography_level="state",
            geography_id="0400000US06",
            entity="person",
            unit="count",
            value="200",
        ),
        fact("fact-c", period="tax_year:2023", measure="irs_soi.ordinary_dividends"),
    )
    snapshot_facts = facts
    if include_non_us_snapshot_fact:
        snapshot_facts = (
            *facts,
            fact(
                "fact-be",
                source="statbel",
                measure="statbel.population",
                geography_id="BE",
                entity="person",
                unit="count",
                jurisdiction="BE",
            ),
        )
    if include_excluded_geography_fact:
        snapshot_facts = (
            *snapshot_facts,
            fact(
                "fact-guam",
                source="usda_snap",
                measure="usda_snap.total_benefits",
                geography_level="state",
                geography_id="0400000US66",
                entity="government",
                unit="usd",
            ),
        )
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir(parents=True)
    facts_text = "".join(f"{item.to_json()}\n" for item in snapshot_facts)
    (snapshot / "facts.jsonl").write_text(facts_text)
    (snapshot / "snapshot_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": SNAPSHOT_SCHEMA,
                "snapshot_id": "chronicle-test",
                "fact_count": len(snapshot_facts),
                "normalized_facts_sha256": hashlib.sha256(facts_text.encode()).hexdigest(),
            }
        )
    )

    microcosm_a = replace(
        supported(facts[0], "microcosm"),
        status=CapabilityStatus.CALIBRATION_TARGET,
        calibration_exposure=CalibrationExposure.DIRECT_CALIBRATION_TARGET,
    )
    microcosm_b = supported(facts[1], "microcosm")
    cps_a = supported(facts[0], "cps")
    capabilities = (
        microcosm_a,
        microcosm_b,
        unsupported(
            facts[2],
            "microcosm",
            status=CapabilityStatus.UNSUPPORTED_PERIOD,
            reason_code="period_not_supported",
        ),
        cps_a,
        unsupported(
            facts[1],
            "cps",
            status=CapabilityStatus.UNSUPPORTED_GEOGRAPHY,
            reason_code="geography_not_supported",
        ),
        unsupported(
            facts[2],
            "cps",
            status=CapabilityStatus.UNSUPPORTED_PERIOD,
            reason_code="period_not_supported",
        ),
    )
    results = (
        result(microcosm_a, "101"),
        replace(
            result(microcosm_b, "140"),
            standard_error=Decimal("3"),
            margin_of_error_90=Decimal("4.935"),
        ),
        result(cps_a, "80"),
    )
    scores = build_scored_results(facts, capabilities, results, ())
    summary = build_run_summary(facts, capabilities, results, scores)
    if include_non_us_snapshot_fact or include_excluded_geography_fact:
        summary["evaluation_scope"] = {
            "jurisdictions": ["US"],
            "source_snapshot_fact_count": len(snapshot_facts),
            "included_fact_count": len(facts),
            "excluded_fact_count": len(snapshot_facts) - len(facts),
        }
        if include_excluded_geography_fact:
            summary["evaluation_scope"].update(
                {
                    "excluded_geography_ids": ["0400000US66"],
                    "excluded_geography_fact_count": 1,
                }
            )
    run = tmp_path / "run"
    publish_run(run, capabilities, results, scores=scores, summary=summary)
    return snapshot, run


def test_performance_buckets_use_ten_and_twenty_five_percent_boundaries() -> None:
    rows = [
        {
            "fact_key": "green",
            "score_eligible": True,
            "absolute_relative_error": "0.10",
        },
        {
            "fact_key": "yellow-low",
            "score_eligible": True,
            "absolute_relative_error": "0.10001",
        },
        {
            "fact_key": "yellow-high",
            "score_eligible": True,
            "absolute_relative_error": "0.25",
        },
        {
            "fact_key": "red",
            "score_eligible": True,
            "absolute_relative_error": "0.25001",
        },
        {
            "fact_key": "unavailable",
            "score_eligible": False,
            "absolute_relative_error": None,
        },
    ]

    assert _performance_buckets(
        rows, {row["fact_key"] for row in rows}, total=5
    ) == {
        "within_bounds": 1,
        "outside_bounds": 2,
        "far_outside_bounds": 1,
        "unavailable": 1,
        "total": 5,
    }


def test_shared_calibration_sample_unions_multiple_microcosm_sources() -> None:
    facts = (fact("fact-a"), fact("fact-b"))
    source_ids = [
        "microcosm_be_v04_axiom",
        "microcosm_be_v04_euromod",
        "euromod_be2025_jrc_silc",
    ]
    direct_by_source = {
        "microcosm_be_v04_axiom": {"fact-a"},
        "microcosm_be_v04_euromod": {"fact-b"},
        "euromod_be2025_jrc_silc": set(),
    }
    capabilities = [
        {
            "source_id": source_id,
            "fact_key": chronicle_fact.fact_key,
            "execution_method": "precomputed",
            "period_treatment": "native",
            "calibration_exposure": (
                "direct_calibration_target"
                if chronicle_fact.fact_key in direct_by_source[source_id]
                else "out_of_sample"
            ),
            "reason_code": None,
        }
        for source_id in source_ids
        for chronicle_fact in facts
    ]

    groups = _build_groups(facts, source_ids, capabilities, [])

    in_sample = next(
        row
        for row in groups
        if row["dimension"] == "populace_calibration_sample"
        and row["key"] == "in_sample"
    )
    assert in_sample["fact_count"] == 2
    assert all(
        value["evaluable"] == 2 for value in in_sample["sources"].values()
    )


def test_frontend_bundle_is_partitioned_complete_and_sparse(tmp_path: Path) -> None:
    snapshot, run = published_inputs(tmp_path)
    output = tmp_path / "frontend"
    manifest = publish_frontend_bundle(
        snapshot,
        run,
        output,
        page_size=2,
        source_labels={
            "microcosm": "Microcosm + PolicyEngine-US",
            "cps": "Public CPS + Tax-Calculator",
        },
    )

    assert manifest["schema_version"] == FRONTEND_BUNDLE_SCHEMA
    assert manifest["fact_count"] == 3
    assert manifest["page_count"] == 2
    assert [part["count"] for part in manifest["partitions"]["facts"]] == [2, 1]

    summary = json.loads((output / "summary.json").read_text())
    assert summary["matrix_complete"] is True
    assert summary["sources"][1]["label"] == "Microcosm + PolicyEngine-US"
    assert summary["sources"][0]["result_count"] == 1
    assert summary["sources"][0]["performance_buckets"] == {
        "within_bounds": 0,
        "outside_bounds": 1,
        "far_outside_bounds": 0,
        "unavailable": 2,
        "total": 3,
    }
    assert summary["sources"][1]["performance_buckets"] == {
        "within_bounds": 1,
        "outside_bounds": 0,
        "far_outside_bounds": 1,
        "unavailable": 1,
        "total": 3,
    }

    first_page = json.loads((output / "facts" / "00001.json").read_text())
    assert [row["fact_key"] for row in first_page["rows"]] == ["fact-a", "fact-b"]
    state = first_page["rows"][1]
    assert state["sources"]["microcosm"]["estimate"] == "140"
    assert state["sources"]["microcosm"]["standard_error"] == "3"
    assert state["sources"]["microcosm"]["margin_of_error_90"] == "4.935"
    assert state["sources"]["cps"] == {
        "status": "unsupported_geography",
        "reason_code": "geography_not_supported",
        "reason_detail": "Detail for geography_not_supported",
        "execution_method": "none",
        "mapping_quality": "none",
        "period_treatment": "unsupported",
        "calibration_exposure": "unknown_exposure",
        "score_eligible": False,
    }
    assert state["provenance"]["url"] == "https://example.test/source.csv"

    index = json.loads((output / "fact-index.json").read_text())
    assert index["facts"] == {"fact-a": 1, "fact-b": 1, "fact-c": 2}
    groups = json.loads((output / "groups.json").read_text())["groups"]
    state_group = next(
        row for row in groups if row["dimension"] == "geography" and row["key"] == "state"
    )
    assert state_group["sources"]["microcosm"]["evaluable"] == 1
    assert state_group["sources"]["microcosm"]["performance_buckets"] == {
        "within_bounds": 0,
        "outside_bounds": 0,
        "far_outside_bounds": 1,
        "unavailable": 0,
        "total": 1,
    }
    assert state_group["sources"]["cps"]["reason_codes"] == {
        "geography_not_supported": 1
    }
    exposure_group = next(
        row
        for row in groups
        if row["dimension"] == "calibration_exposure"
        and row["key"] == "external_validation"
    )
    assert exposure_group["sources"]["cps"]["scored"] == 1
    microcosm_in_sample = next(
        row
        for row in groups
        if row["dimension"] == "populace_calibration_sample"
        and row["key"] == "in_sample"
    )
    assert microcosm_in_sample["fact_count"] == 1
    assert microcosm_in_sample["sources"]["microcosm"]["evaluable"] == 1
    assert microcosm_in_sample["sources"]["cps"]["evaluable"] == 1
    assert microcosm_in_sample["sources"]["cps"]["loss"] == "0.2"
    microcosm_out_of_sample = next(
        row
        for row in groups
        if row["dimension"] == "populace_calibration_sample"
        and row["key"] == "out_of_sample"
    )
    assert microcosm_out_of_sample["fact_count"] == 2
    assert microcosm_out_of_sample["sources"]["microcosm"]["evaluable"] == 1
    assert microcosm_out_of_sample["sources"]["cps"]["evaluable"] == 0
    state_microcosm_in_sample = next(
        row
        for row in groups
        if row["dimension"] == "geography_populace_calibration_sample"
        and row["key"] == "state|in_sample"
    )
    assert state_microcosm_in_sample["fact_count"] == 0
    assert state_microcosm_in_sample["sources"]["microcosm"]["evaluable"] == 0
    assert state_microcosm_in_sample["sources"]["cps"]["evaluable"] == 0
    state_external = next(
        row
        for row in groups
        if row["dimension"] == "geography_calibration_exposure"
        and row["key"] == "state|external_validation"
    )
    assert state_external["sources"]["microcosm"]["evaluable"] == 1
    assert state_external["sources"]["microcosm"]["relative_error_count"] == 1
    assert state_external["sources"]["microcosm"]["loss"] == "0.3"
    empty_state_direct = next(
        row
        for row in groups
        if row["dimension"] == "geography_calibration_exposure"
        and row["key"] == "state|direct_calibration_target"
    )
    assert empty_state_direct["fact_count"] == 0
    assert empty_state_direct["sources"]["microcosm"]["evaluable"] == 0
    assert empty_state_direct["sources"]["microcosm"]["loss"] is None
    assert empty_state_direct["sources"]["microcosm"]["performance_buckets"] == {
        "within_bounds": 0,
        "outside_bounds": 0,
        "far_outside_bounds": 0,
        "unavailable": 0,
        "total": 0,
    }
    unsupported_period = next(
        row
        for row in groups
        if row["dimension"] == "period_treatment" and row["key"] == "unsupported"
    )
    assert unsupported_period["sources"]["cps"]["evaluable"] == 0


def test_frontend_bundle_applies_the_runs_explicit_us_scope(tmp_path: Path) -> None:
    snapshot, run = published_inputs(tmp_path, include_non_us_snapshot_fact=True)
    output = tmp_path / "frontend"

    manifest = publish_frontend_bundle(snapshot, run, output)

    assert manifest["fact_count"] == 3
    summary = json.loads((output / "summary.json").read_text())
    assert summary["jurisdictions"] == ["US"]
    index = json.loads((output / "fact-index.json").read_text())
    assert "fact-be" not in index["facts"]


def test_frontend_bundle_applies_explicit_geography_exclusions(tmp_path: Path) -> None:
    snapshot, run = published_inputs(
        tmp_path, include_excluded_geography_fact=True
    )
    output = tmp_path / "frontend"

    manifest = publish_frontend_bundle(snapshot, run, output)

    assert manifest["fact_count"] == 3
    index = json.loads((output / "fact-index.json").read_text())
    assert "fact-guam" not in index["facts"]


def test_frontend_bundle_verifies_source_hashes_and_is_immutable(tmp_path: Path) -> None:
    snapshot, run = published_inputs(tmp_path)
    output = tmp_path / "frontend"
    (run / "scores.jsonl").write_text("tampered\n")
    with pytest.raises(ValueError, match="hash"):
        publish_frontend_bundle(snapshot, run, output)

    snapshot, run = published_inputs(tmp_path / "second")
    publish_frontend_bundle(snapshot, run, output)
    with pytest.raises(FileExistsError):
        publish_frontend_bundle(snapshot, run, output)


def test_verify_frontend_bundle_accepts_published_output(tmp_path: Path) -> None:
    snapshot, run = published_inputs(tmp_path)
    output = tmp_path / "frontend"
    manifest = publish_frontend_bundle(snapshot, run, output, page_size=2)

    verified = verify_frontend_bundle(output)

    assert verified == manifest
    assert [part["path"] for part in frontend_bundle_partitions(verified)] == [
        "summary.json",
        "groups.json",
        "fact-index.json",
        "facts/00001.json",
        "facts/00002.json",
    ]


def test_verify_frontend_bundle_rejects_tampering(tmp_path: Path) -> None:
    snapshot, run = published_inputs(tmp_path)
    output = tmp_path / "frontend"
    publish_frontend_bundle(snapshot, run, output, page_size=2)
    page = output / "facts" / "00002.json"
    original = page.read_bytes()

    page.write_bytes(b'{"rows": []}\n')
    with pytest.raises(ValueError, match="hash mismatch for facts/00002.json"):
        verify_frontend_bundle(output)

    page.write_bytes(original)
    manifest = json.loads((output / "manifest.json").read_text())
    manifest["run_id"] = "evaluation-other"
    (output / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="belongs to another run or snapshot"):
        verify_frontend_bundle(output)

    manifest["partitions"]["facts"].pop()
    (output / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="sequence is incomplete"):
        verify_frontend_bundle(output)

    manifest["schema_version"] = "cross_dataset.frontend_bundle.v0"
    (output / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="unsupported frontend bundle schema"):
        verify_frontend_bundle(output)

    with pytest.raises(ValueError, match="no manifest.json"):
        verify_frontend_bundle(tmp_path / "missing")


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"page": 999}, "inconsistent page metadata"),
        ({"page": True}, "inconsistent page metadata"),
        ({"rows": []}, "inconsistent row count"),
        ({"rows": {}}, "inconsistent row count"),
    ],
)
def test_verify_frontend_bundle_rejects_attested_invalid_fact_pages(
    tmp_path: Path, updates: dict[str, Any], message: str
) -> None:
    snapshot, run = published_inputs(tmp_path)
    output = tmp_path / "frontend"
    publish_frontend_bundle(snapshot, run, output, page_size=2)
    manifest_path = output / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    page_path = output / "facts" / "00001.json"
    page = json.loads(page_path.read_bytes())
    page.update(updates)
    content = json.dumps(page).encode()
    page_path.write_bytes(content)
    manifest["partitions"]["facts"][0]["sha256"] = hashlib.sha256(content).hexdigest()
    manifest_path.write_text(json.dumps(manifest))

    with pytest.raises(ValueError, match=message):
        verify_frontend_bundle(output)


def test_frontend_bundle_partitions_rejects_noncanonical_manifests(
    tmp_path: Path,
) -> None:
    snapshot, run = published_inputs(tmp_path)
    output = tmp_path / "frontend"
    original = publish_frontend_bundle(snapshot, run, output, page_size=2)

    manifest = json.loads(json.dumps(original))
    manifest["partitions"]["extra"] = manifest["partitions"]["summary"]
    with pytest.raises(ValueError, match="unknown partitions: extra"):
        frontend_bundle_partitions(manifest)

    manifest = json.loads(json.dumps(original))
    manifest["partitions"]["facts"][0]["path"] = "facts/./00001.json"
    with pytest.raises(ValueError, match="unsafe path"):
        frontend_bundle_partitions(manifest)

    manifest = json.loads(json.dumps(original))
    manifest["partitions"]["groups"]["path"] = "summary.json"
    with pytest.raises(ValueError, match="paths must be unique"):
        frontend_bundle_partitions(manifest)


def test_us_fixture_run_and_bundle_bytes_are_unchanged(tmp_path: Path) -> None:
    # Pinned before results gained the optional estimate_source field and
    # source summaries gained checkpoint presentation: a run that uses
    # neither keeps its run ID, estimate bytes and bundle partitions.
    snapshot, run = published_inputs(tmp_path)
    run_manifest = json.loads((run / "run_manifest.json").read_text())
    assert run_manifest["run_id"] == "evaluation-db1cb26389e97989a790d8f4"
    assert run_manifest["estimates_sha256"] == (
        "ec5c302a752e1c8c38e68e727771d626fb314c5220ad8eda32b6aff7cafb1ec5"
    )
    assert "estimate_source" not in (run / "estimates.jsonl").read_text()
    manifest = publish_frontend_bundle(snapshot, run, tmp_path / "frontend")
    partitions = manifest["partitions"]
    assert partitions["summary"]["sha256"] == (
        "9d273c5d8f60a891480f3a9b6f3c81137e1d7a62dda5dc3f617b3ba66ee0548b"
    )
    assert partitions["groups"]["sha256"] == (
        "371fe6dd13cde6aea9a7933e3044a4fbc1e174e63a8d06be62caa1b88346c62b"
    )
    assert partitions["facts"][0]["sha256"] == (
        "18abfb846a32a5999814e02d433a21f35b6a42c2348c9510940b2f7cb80469b9"
    )


STANDALONE_SOURCE = "euromod_fr2026_jrc_silc"
# The owner's input-basis sentence, which every EUROMOD-on-EU-SILC figure
# carries and with which such a source's provenance opens.
INPUT_BASIS = (
    "EUROMOD totals simulated on uprated EU-SILC survey input, not "
    "administrative statistics."
)
STANDALONE_PROVENANCE = (
    f"{INPUT_BASIS} Published in the JRC EUROMOD Country Report - France "
    "2022-2025 (2026), Annex 3."
)
ESTIMATE_SOURCE = {
    "report_url": "https://example.test/Y16_CR_FR.pdf",
    "report_sha256": "c" * 64,
    "table": "A3.4",
    "table_row": 3,
    "variable": "tin_s",
    "simulated": "Y",
    "pdf_page": 41,
    "printed_value": "120",
    "printed_unit": "million national currency per year",
}


def standalone_inputs(
    tmp_path: Path,
    *,
    checkpoint_summary: dict[str, Any] | None = None,
    periods: tuple[str, str, str] = ("calendar_year:2023",) * 3,
) -> tuple[Path, Path]:
    facts = tuple(
        fact(
            key,
            source="eurostat",
            measure="eurostat.gov_10a_taxag.revenue",
            period=period,
            geography_id="FR",
            entity="government",
            unit="eur",
            value=value,
            jurisdiction="FR",
        )
        for (key, value), period in zip(
            (("fact-a", "100"), ("fact-b", "200"), ("fact-c", "300")), periods
        )
    )
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir(parents=True)
    facts_text = "".join(f"{item.to_json()}\n" for item in facts)
    (snapshot / "facts.jsonl").write_text(facts_text)
    (snapshot / "snapshot_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": SNAPSHOT_SCHEMA,
                "snapshot_id": "chronicle-test",
                "fact_count": len(facts),
                "normalized_facts_sha256": hashlib.sha256(
                    facts_text.encode()
                ).hexdigest(),
            }
        )
    )
    # As the runner builds a checkpoint source: no policy period of its own.
    first, second = (
        replace(
            supported(row, STANDALONE_SOURCE),
            calibration_exposure=CalibrationExposure.OUT_OF_SAMPLE,
            policy_period=None,
        )
        for row in facts[:2]
    )
    capabilities = (
        first,
        second,
        unsupported(
            facts[2],
            STANDALONE_SOURCE,
            status=CapabilityStatus.UNSUPPORTED_CONCEPT,
            reason_code="checkpoint_estimate_unsupported",
        ),
    )
    # The first result has no report cell, so the Parquet writer must not
    # take its column set from the first row.
    results = (
        result(first, "90"),
        replace(
            result(second, "120000000"),
            estimate_basis="engine_simulated",
            estimate_source=dict(ESTIMATE_SOURCE),
        ),
    )
    scores = build_scored_results(facts, capabilities, results, ())
    summary = build_run_summary(facts, capabilities, results, scores)
    summary["evaluation_scope"] = {
        "jurisdictions": ["FR"],
        "source_snapshot_fact_count": len(facts),
        "included_fact_count": len(facts),
        "excluded_fact_count": 0,
        "excluded_geography_ids": [],
        "excluded_geography_fact_count": 0,
    }
    summary["precomputed_checkpoints"] = {
        STANDALONE_SOURCE: checkpoint_summary
        if checkpoint_summary is not None
        else {
            "label": "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)",
            "provenance": STANDALONE_PROVENANCE,
            "presentation": {
                "input_basis": INPUT_BASIS,
                "system_year": "2026",
                "input_period": "EU-SILC 2023, income reference year 2022",
            },
        }
    }
    run = tmp_path / "run"
    publish_run(run, capabilities, results, scores=scores, summary=summary)
    return snapshot, run


def test_frontend_bundle_without_microcosm_has_no_sample_groups(
    tmp_path: Path,
) -> None:
    snapshot, run = standalone_inputs(tmp_path)
    output = tmp_path / "frontend"

    manifest = publish_frontend_bundle(snapshot, run, output)

    assert verify_frontend_bundle(output) == manifest
    assert manifest["jurisdictions"] == ["FR"]
    assert manifest["source_ids"] == [STANDALONE_SOURCE]
    groups = json.loads((output / "groups.json").read_text())["groups"]
    dimensions = {row["dimension"] for row in groups}
    assert "populace_calibration_sample" not in dimensions
    assert "geography_populace_calibration_sample" not in dimensions
    assert {"ledger_source", "calibration_exposure"} <= dimensions

    summary = json.loads((output / "summary.json").read_text())
    (source_summary,) = summary["sources"]
    assert source_summary["label"] == (
        "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)"
    )
    assert source_summary["provenance"] == STANDALONE_PROVENANCE
    assert source_summary["presentation"] == {
        "input_basis": INPUT_BASIS,
        "system_year": "2026",
        "input_period": "EU-SILC 2023, income reference year 2022",
    }

    rows = {
        row["fact_key"]: row
        for row in json.loads((output / "facts" / "00001.json").read_text())["rows"]
    }
    assert rows["fact-b"]["sources"][STANDALONE_SOURCE]["estimate_source"] == (
        ESTIMATE_SOURCE
    )
    assert "estimate_source" not in rows["fact-a"]["sources"][STANDALONE_SOURCE]
    assert "estimate_source" not in rows["fact-c"]["sources"][STANDALONE_SOURCE]


def test_run_rows_omit_estimate_source_only_when_absent(tmp_path: Path) -> None:
    import pyarrow.parquet as pq

    _, run = standalone_inputs(tmp_path)
    estimates = [
        json.loads(line) for line in (run / "estimates.jsonl").read_text().splitlines()
    ]
    by_fact = {row["fact_key"]: row for row in estimates}
    assert "estimate_source" not in by_fact["fact-a"]
    assert by_fact["fact-b"]["estimate_source"] == ESTIMATE_SOURCE
    table = pq.read_table(run / "estimates.parquet")
    assert "estimate_source" in table.column_names
    parquet_sources = dict(
        zip(table.column("fact_key").to_pylist(), table.column("estimate_source").to_pylist())
    )
    assert parquet_sources["fact-a"] is None
    assert json.loads(parquet_sources["fact-b"]) == ESTIMATE_SOURCE


def test_frontend_bundle_labels_prefer_explicit_then_checkpoint_labels(
    tmp_path: Path,
) -> None:
    snapshot, run = standalone_inputs(tmp_path)
    publish_frontend_bundle(
        snapshot,
        run,
        tmp_path / "frontend",
        source_labels={STANDALONE_SOURCE: "Explicit label"},
    )
    summary = json.loads((tmp_path / "frontend" / "summary.json").read_text())
    assert summary["sources"][0]["label"] == "Explicit label"


def test_frontend_bundle_omits_absent_checkpoint_presentation(
    tmp_path: Path,
) -> None:
    snapshot, run = standalone_inputs(tmp_path, checkpoint_summary={})
    publish_frontend_bundle(snapshot, run, tmp_path / "frontend")
    summary = json.loads((tmp_path / "frontend" / "summary.json").read_text())
    (source_summary,) = summary["sources"]
    assert "presentation" not in source_summary
    assert "provenance" not in source_summary
    assert source_summary["label"] == "Euromod Fr2026 Jrc Silc"


@pytest.mark.parametrize(
    "checkpoint_summary",
    [
        {"presentation": {"system_year": ""}},
        {"presentation": "2026"},
        {"provenance": ""},
    ],
)
def test_frontend_bundle_rejects_malformed_checkpoint_display_fields(
    tmp_path: Path, checkpoint_summary: dict[str, Any]
) -> None:
    snapshot, run = standalone_inputs(tmp_path, checkpoint_summary=checkpoint_summary)
    with pytest.raises(ValueError, match="malformed"):
        publish_frontend_bundle(snapshot, run, tmp_path / "frontend")


def test_publish_script_keeps_checkpoint_labels_from_the_run_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    from scripts import publish_cross_dataset_frontend_bundle

    snapshot, run = standalone_inputs(tmp_path)
    output = tmp_path / "frontend"
    monkeypatch.setattr(
        "sys.argv",
        [
            "publish_cross_dataset_frontend_bundle.py",
            "--snapshot",
            str(snapshot),
            "--run",
            str(run),
            "--output",
            str(output),
        ],
    )
    publish_cross_dataset_frontend_bundle.main()
    capsys.readouterr()
    summary = json.loads((output / "summary.json").read_text())
    assert summary["sources"][0]["label"] == (
        "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)"
    )
    assert summary["sources"][0]["presentation"]["system_year"] == "2026"


COMPARISON = {
    "gap_tags": ["unsourced_external"],
    "tag_evidence": {"pdf_page": 174, "source": "", "comments": ""},
    "external_survey_based_stated": False,
    "external_scope_beyond_private_households_stated": False,
}
COMPARISON_FIELDS = {
    "gap_tags",
    "tag_evidence",
    "external_survey_based_stated",
    "external_scope_beyond_private_households_stated",
}
FIGURE_LABEL_FIELDS = {"input_basis", "credit", "silc_income_year", "policy_period"}
# The labels only a reproduced-totals figure carries. Every cell whose
# capability states a policy period carries it, on main as here.
REPRODUCED_FIGURE_LABEL_FIELDS = {"input_basis", "credit", "silc_income_year"}
# The summary measures a reported-totals source never publishes.
SUMMARY_MEASURE_FIELDS = {"display_score", "loss", "performance_buckets"}


def standalone_summary(**extra: Any) -> dict[str, Any]:
    return {
        "label": "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)",
        "provenance": STANDALONE_PROVENANCE,
        "presentation": {
            "kind": "published_totals",
            "input_basis": INPUT_BASIS,
            "system_year": "2026",
            "input_period": "EU-SILC 2023, income reference year 2022",
            "silc_income_year": "2022",
            "credit": (
                "EUROMOD J2.0+ figures published by the JRC and the French "
                "EUROMOD national team. CC BY 4.0. Reproduced from the report; "
                "we did not run EUROMOD."
            ),
        },
        **extra,
    }


def fact_cells(output: Path) -> dict[str, dict[str, Any]]:
    return {
        row["fact_key"]: row["sources"][STANDALONE_SOURCE]
        for row in json.loads((output / "facts" / "00001.json").read_text())["rows"]
    }


def test_frontend_bundle_merges_row_annotations_into_their_cells(
    tmp_path: Path,
) -> None:
    snapshot, run = standalone_inputs(
        tmp_path,
        checkpoint_summary=standalone_summary(row_annotations={"fact-b": COMPARISON}),
    )
    output = tmp_path / "frontend"
    manifest = publish_frontend_bundle(snapshot, run, output)
    assert verify_frontend_bundle(output) == manifest

    cells = fact_cells(output)
    annotated = cells["fact-b"]
    assert annotated["gap_tags"] == ["unsourced_external"]
    assert annotated["tag_evidence"] == {"pdf_page": 174, "source": "", "comments": ""}
    # False flags are kept: the report's cells do not state either.
    assert annotated["external_survey_based_stated"] is False
    assert annotated["external_scope_beyond_private_households_stated"] is False
    assert annotated["estimate_source"] == ESTIMATE_SOURCE
    for fact_key in ("fact-a", "fact-c"):
        assert not COMPARISON_FIELDS & set(cells[fact_key])

    summary = json.loads((output / "summary.json").read_text())
    (source_summary,) = summary["sources"]
    assert source_summary["presentation"]["credit"].endswith(
        "we did not run EUROMOD."
    )
    assert "row_annotations" not in source_summary


@pytest.mark.parametrize(
    ("row_annotations", "match"),
    [
        ([], "malformed row_annotations"),
        ({"fact-z": COMPARISON}, "not in the bundle"),
        ({"fact-b": {**COMPARISON, "gap_tags": ["scope"]}}, "unknown tags"),
        (
            {
                "fact-b": {
                    **COMPARISON,
                    "tag_evidence": {"pdf_page": 174, "source": "NBB", "comments": ""},
                }
            },
            "unsourced_external",
        ),
    ],
)
def test_frontend_bundle_rejects_malformed_row_annotations(
    tmp_path: Path, row_annotations: object, match: str
) -> None:
    snapshot, run = standalone_inputs(
        tmp_path,
        checkpoint_summary=standalone_summary(row_annotations=row_annotations),
    )
    with pytest.raises(ValueError, match=match):
        publish_frontend_bundle(snapshot, run, tmp_path / "frontend")


def test_frontend_bundle_leaves_out_provenance_without_presentation(
    tmp_path: Path,
) -> None:
    snapshot, run = standalone_inputs(
        tmp_path,
        checkpoint_summary={
            "label": "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)",
            "provenance": "Text recorded before checkpoints carried presentation.",
        },
    )
    publish_frontend_bundle(snapshot, run, tmp_path / "frontend")
    summary = json.loads((tmp_path / "frontend" / "summary.json").read_text())
    (source_summary,) = summary["sources"]
    assert "provenance" not in source_summary
    assert "presentation" not in source_summary
    assert source_summary["label"] == (
        "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)"
    )


def group_cells(output: Path, source_id: str) -> list[dict[str, Any]]:
    return [
        group["sources"][source_id]
        for group in json.loads((output / "groups.json").read_text())["groups"]
    ]


def test_presentation_source_publishes_no_summary_measure(tmp_path: Path) -> None:
    # Two compared facts, far fewer than 30: the data itself, not just the
    # page, carries no display score, mean gap or gap-band summary for a
    # reported-totals source.
    snapshot, run = standalone_inputs(
        tmp_path, checkpoint_summary=standalone_summary()
    )
    output = tmp_path / "frontend"
    manifest = publish_frontend_bundle(snapshot, run, output)
    assert verify_frontend_bundle(output) == manifest

    recorded = json.loads((run / "summary.json").read_text())["sources"][
        STANDALONE_SOURCE
    ]["score"]
    assert recorded["display_score"] is not None
    assert recorded["loss"] is not None
    (source_summary,) = json.loads((output / "summary.json").read_text())["sources"]
    # The counts stay; the two summary measures are null.
    assert source_summary["score"] == {
        **recorded,
        "display_score": None,
        "loss": None,
    }
    assert source_summary["score"]["scored"] == 2
    assert "performance_buckets" not in source_summary
    cells = group_cells(output, STANDALONE_SOURCE)
    assert cells
    for cell in cells:
        assert not SUMMARY_MEASURE_FIELDS & set(cell)
        assert {"evaluable", "scored", "relative_error_count", "reason_codes"} <= set(
            cell
        )


@pytest.mark.parametrize(
    "checkpoint_summary",
    [
        # No presentation: runs whose checkpoints predate it keep their bytes.
        {},
        # A presentation that declares no kind is not reported totals, even
        # with the input-basis sentence: withholding keys on the kind.
        {
            "label": "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)",
            "provenance": STANDALONE_PROVENANCE,
            "presentation": {
                "input_basis": INPUT_BASIS,
                "system_year": "2026",
                "input_period": "EU-SILC 2023, income reference year 2022",
            },
        },
    ],
)
def test_source_without_published_totals_kind_keeps_its_summary_measure(
    tmp_path: Path, checkpoint_summary: dict[str, Any]
) -> None:
    snapshot, run = standalone_inputs(tmp_path, checkpoint_summary=checkpoint_summary)
    output = tmp_path / "frontend"
    publish_frontend_bundle(snapshot, run, output)
    (source_summary,) = json.loads((output / "summary.json").read_text())["sources"]
    assert source_summary["score"]["display_score"] is not None
    assert source_summary["score"]["loss"] is not None
    assert source_summary["performance_buckets"]["total"] == 3
    assert all(
        SUMMARY_MEASURE_FIELDS <= set(cell)
        for cell in group_cells(output, STANDALONE_SOURCE)
    )
    # Only a reported-totals figure carries the figure labels. This source's
    # capabilities state no policy period (as the runner builds a checkpoint
    # source), so a policy_period here could only come from the presentation:
    # a presentation without kind adds none, and its bundle keeps its bytes.
    assert not any(
        FIGURE_LABEL_FIELDS & set(cell) for cell in fact_cells(output).values()
    )
    assert all(
        "policy_period" not in cell for cell in fact_cells(output).values()
    )


def test_presentation_source_figures_state_input_basis_credit_and_year(
    tmp_path: Path,
) -> None:
    no_gap_type = {
        "gap_tags": [],
        "tag_evidence": {
            "pdf_page": 120,
            "source": "Tax authority",
            "comments": "-",
            "note": "The comment is about payer numbers, not amounts.",
        },
        "external_survey_based_stated": False,
        "external_scope_beyond_private_households_stated": False,
    }
    snapshot, run = standalone_inputs(
        tmp_path,
        checkpoint_summary=standalone_summary(row_annotations={"fact-b": no_gap_type}),
    )
    output = tmp_path / "frontend"
    manifest = publish_frontend_bundle(snapshot, run, output)
    assert verify_frontend_bundle(output) == manifest

    credit = standalone_summary()["presentation"]["credit"]
    cells = fact_cells(output)
    # Each figure, read on its own (one fact from the API), says what it is,
    # whose it is, which SILC income year it rests on and which system year
    # it describes.
    for fact_key in ("fact-a", "fact-b"):
        assert cells[fact_key]["input_basis"] == INPUT_BASIS
        assert cells[fact_key]["credit"] == credit
        assert cells[fact_key]["silc_income_year"] == "2022"
        assert cells[fact_key]["policy_period"] == "calendar_year:2023"
        # The row's estimate basis stays on the cell.
        assert "estimate_basis" in cells[fact_key]
    # A cell with no figure gains nothing.
    assert "estimate" not in cells["fact-c"]
    assert not FIGURE_LABEL_FIELDS & set(cells["fact-c"])
    # A compared row whose report cells state no gap type keeps an explicit
    # empty list, and the tagger's note reaches the cell.
    assert cells["fact-b"]["gap_tags"] == []
    assert cells["fact-b"]["tag_evidence"]["note"] == (
        "The comment is about payer numbers, not amounts."
    )
    assert "gap_tags" not in cells["fact-a"]
    # The source summary declares what its figures are.
    (source_summary,) = json.loads((output / "summary.json").read_text())["sources"]
    assert source_summary["presentation"]["kind"] == "published_totals"


def test_each_figure_states_the_silc_income_year_of_its_own_system_year(
    tmp_path: Path,
) -> None:
    # The Lithuanian report runs its 2022 system on EU-SILC 2022 (income year
    # 2021) and its 2023-2025 systems on EU-SILC 2024 (income year 2023).
    summary = standalone_summary()
    summary["presentation"]["silc_income_year"] = (
        "2021 (2022 system); 2023 (2023–2025 systems)"
    )
    snapshot, run = standalone_inputs(
        tmp_path,
        checkpoint_summary=summary,
        periods=("calendar_year:2022", "calendar_year:2023", "calendar_year:2022"),
    )
    output = tmp_path / "frontend"
    manifest = publish_frontend_bundle(snapshot, run, output)
    assert verify_frontend_bundle(output) == manifest
    cells = fact_cells(output)
    assert cells["fact-a"]["policy_period"] == "calendar_year:2022"
    assert cells["fact-a"]["silc_income_year"] == "2021"
    assert cells["fact-b"]["policy_period"] == "calendar_year:2023"
    assert cells["fact-b"]["silc_income_year"] == "2023"
    # A cell with no figure gains nothing.
    assert not FIGURE_LABEL_FIELDS & set(cells["fact-c"])
    # The source keeps the whole label.
    (source_summary,) = json.loads((output / "summary.json").read_text())["sources"]
    assert source_summary["presentation"]["silc_income_year"] == (
        "2021 (2022 system); 2023 (2023–2025 systems)"
    )


def test_a_report_that_does_not_state_a_system_years_input_says_so_on_its_figures(
    tmp_path: Path,
) -> None:
    summary = standalone_summary()
    summary["presentation"]["silc_income_year"] = (
        "not stated in the report (2022 system); 2023 (2023–2025 systems)"
    )
    snapshot, run = standalone_inputs(
        tmp_path,
        checkpoint_summary=summary,
        periods=("calendar_year:2022", "calendar_year:2023", "calendar_year:2023"),
    )
    output = tmp_path / "frontend"
    publish_frontend_bundle(snapshot, run, output)
    cells = fact_cells(output)
    assert cells["fact-a"]["silc_income_year"] == "not stated in the report"
    assert cells["fact-b"]["silc_income_year"] == "2023"


def test_a_figure_outside_its_sources_stated_system_years_is_refused(
    tmp_path: Path,
) -> None:
    # The fixture's figures describe 2023; the label states 2022 and 2024.
    summary = standalone_summary()
    summary["presentation"]["silc_income_year"] = (
        "2021 (2021–2022 systems); 2023 (2024–2025 systems)"
    )
    with pytest.raises(ValueError, match="malformed checkpoint presentation"):
        publish_frontend_bundle(
            *standalone_inputs(tmp_path, checkpoint_summary=summary),
            tmp_path / "frontend",
        )
    summary["presentation"]["silc_income_year"] = (
        "2021 (2021 system); 2023 (2022 system)"
    )
    with pytest.raises(
        ValueError,
        match="figure 'fact-a'.*names no SILC income year for system year 2023",
    ):
        publish_frontend_bundle(
            *standalone_inputs(tmp_path / "second", checkpoint_summary=summary),
            tmp_path / "second" / "frontend",
        )


@pytest.mark.parametrize(
    ("presentation", "match"),
    [
        ({"kind": "run_output", "input_basis": INPUT_BASIS}, "kind 'run_output'"),
        ({"kind": "", "input_basis": INPUT_BASIS}, "non-empty string"),
        # A reported-totals presentation without a label its figures carry.
        (
            {
                key: value
                for key, value in standalone_summary()["presentation"].items()
                if key != "silc_income_year"
            },
            "malformed checkpoint presentation.*silc_income_year",
        ),
        (
            {
                key: value
                for key, value in standalone_summary()["presentation"].items()
                if key != "credit"
            },
            "malformed checkpoint presentation.*credit",
        ),
    ],
)
def test_frontend_bundle_refuses_an_unknown_presentation_kind(
    tmp_path: Path, presentation: dict[str, str], match: str
) -> None:
    snapshot, run = standalone_inputs(
        tmp_path,
        checkpoint_summary={**standalone_summary(), "presentation": presentation},
    )
    with pytest.raises(ValueError, match=match):
        publish_frontend_bundle(snapshot, run, tmp_path / "frontend")


# The text the published Belgium run (evaluation-f28ca06a0b0d2baf13c87f2f)
# records as provenance for all three of its checkpoints, the EUROMOD-on-EU-SILC
# source included.
MICROCOSM_BE_PROVENANCE = (
    "Microcosm-BE: synthetic Belgian population calibrated to Belgian "
    "administrative and national-accounts targets (sums of Chronicle facts; "
    "surveys validation-only). Support records: US survey donor pool, "
    "reweighted; a Belgian donor pool is the planned upgrade. Cross-engine "
    "agreement is evidence about the encodings."
)
BE_SOURCE_IDS = (
    "euromod_be2025_jrc_silc",
    "microcosm_be_v04_axiom",
    "microcosm_be_v04_euromod",
)
# The labels the Belgium checkpoint builder writes (f"Microcosm-BE {key} ...").
# Published Belgium bundles carry the built-in labels instead ("v0.4").
BE_CHECKPOINT_LABELS = {
    "euromod_be2025_jrc_silc": "EUROMOD BE_2025 on EU-SILC (JRC country report 2025)",
    "microcosm_be_v04_axiom": "Microcosm-BE v04 × Axiom rules engine",
    "microcosm_be_v04_euromod": "Microcosm-BE v04 × EUROMOD BE_2025",
    # The label scripts/build_euromod_jrc_checkpoints.py writes.
    "euromod_be2026_jrc_silc": "EUROMOD J2.0+ on EU-SILC (JRC country report 2026)",
}
# A new Belgium run: the Microcosm pair, which runs EUROMOD on Microcosm-BE,
# and the totals reproduced from the 2026 JRC country report.
BE_2026_SOURCE_IDS = (
    "euromod_be2026_jrc_silc",
    "microcosm_be_v04_axiom",
    "microcosm_be_v04_euromod",
)
# A source summary's keys before checkpoints carried presentation.
MAIN_SOURCE_SUMMARY_KEYS = {
    "source_id",
    "label",
    "source_type",
    "dataset_version",
    "model_version",
    "capability_count",
    "result_count",
    "score",
    "performance_buckets",
    "capability_statuses",
    "reason_codes",
    "period_treatments",
}
# A run summary's checkpoint entry before checkpoints carried presentation,
# benchmark sources or row comparisons.
MAIN_CHECKPOINT_SUMMARY_KEYS = {
    "label",
    "provenance",
    "checkpoint_sha256",
    "surface_row_count",
    "resolved_row_count",
    "supported_row_count",
    "unsupported_row_count",
    "estimate_basis_counts",
    "calibration_exposure_counts",
    "unresolved_record_ids",
    "unresolved_rows",
}


def be_fact(key: str, value: str) -> FactContract:
    return fact(
        key,
        source="statbel_population_structure",
        measure="statbel.population",
        period="calendar_year:2026",
        geography_id="BE",
        entity="person",
        unit="count",
        value=value,
        jurisdiction="BE",
    )


def be_main_shaped_inputs(
    tmp_path: Path,
    *,
    source_ids: tuple[str, ...] = BE_SOURCE_IDS,
    checkpoint_extra: dict[str, dict[str, Any]] | None = None,
) -> tuple[Path, Path]:
    """A Belgium run as the runner on main recorded it.

    ``source_ids`` and ``checkpoint_extra`` (fields added to, or replacing,
    a source's checkpoint entry) shape a later Belgium run; the defaults are
    the published run's shape.
    """

    facts = (be_fact("fact-a", "10"), be_fact("fact-b", "20"), be_fact("fact-c", "40"))
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir(parents=True)
    facts_text = "".join(f"{item.to_json()}\n" for item in facts)
    (snapshot / "facts.jsonl").write_text(facts_text)
    (snapshot / "snapshot_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": SNAPSHOT_SCHEMA,
                "snapshot_id": "chronicle-test",
                "fact_count": len(facts),
                "normalized_facts_sha256": hashlib.sha256(
                    facts_text.encode()
                ).hexdigest(),
            }
        )
    )
    capabilities: list[CapabilityResult] = []
    results: list[EvaluationResult] = []
    for source_id in source_ids:
        microcosm = source_id.startswith("microcosm")
        first = replace(
            supported(facts[0], source_id),
            status=(
                CapabilityStatus.CALIBRATION_TARGET
                if microcosm
                else CapabilityStatus.MODEL
            ),
            calibration_exposure=(
                CalibrationExposure.DIRECT_CALIBRATION_TARGET
                if microcosm
                else CalibrationExposure.OUT_OF_SAMPLE
            ),
        )
        second = replace(
            supported(facts[1], source_id),
            calibration_exposure=CalibrationExposure.OUT_OF_SAMPLE,
        )
        third = (
            supported(facts[2], source_id)
            if microcosm
            else unsupported(
                facts[2],
                source_id,
                status=CapabilityStatus.UNSUPPORTED_CONCEPT,
                reason_code="checkpoint_estimate_unsupported",
            )
        )
        capabilities.extend((first, second, third))
        results.extend((result(first, "11"), result(second, "25")))
        if microcosm:
            results.append(result(third, "38"))
    scores = build_scored_results(facts, capabilities, results, ())
    summary = build_run_summary(facts, capabilities, results, scores)
    summary["precomputed_checkpoints"] = {
        source_id: {
            "label": BE_CHECKPOINT_LABELS[source_id],
            "provenance": MICROCOSM_BE_PROVENANCE,
            "checkpoint_sha256": "d" * 64,
            "surface_row_count": 3,
            "resolved_row_count": 3,
            "supported_row_count": 3 if source_id.startswith("microcosm") else 2,
            "unsupported_row_count": 0 if source_id.startswith("microcosm") else 1,
            "estimate_basis_counts": {},
            "calibration_exposure_counts": {},
            "unresolved_record_ids": {},
            "unresolved_rows": {},
            **(checkpoint_extra or {}).get(source_id, {}),
        }
        for source_id in source_ids
    }
    run = tmp_path / "run"
    publish_run(run, capabilities, results, scores=scores, summary=summary)
    return snapshot, run


def bundle_files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_be_bundle_bytes_match_a_publisher_that_reads_no_checkpoint_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Re-publishing an existing Belgium run must reproduce its bundle byte for
    # byte, or the Hugging Face publish refuses the run directory.  The
    # publisher on main read nothing from the run summary's
    # precomputed_checkpoints; with that read switched off here, both
    # publishers must write identical files.
    snapshot, run = be_main_shaped_inputs(tmp_path)
    current = publish_frontend_bundle(snapshot, run, tmp_path / "current")
    monkeypatch.setattr(
        frontend_bundle_module, "_checkpoint_summaries", lambda run_summary: {}
    )
    without_checkpoints = publish_frontend_bundle(snapshot, run, tmp_path / "main")
    assert current == without_checkpoints
    assert bundle_files(tmp_path / "current") == bundle_files(tmp_path / "main")

    summary = json.loads((tmp_path / "current" / "summary.json").read_text())
    assert [row["source_id"] for row in summary["sources"]] == list(BE_SOURCE_IDS)
    assert all(set(row) == MAIN_SOURCE_SUMMARY_KEYS for row in summary["sources"])
    assert [row["label"] for row in summary["sources"]] == [
        DEFAULT_SOURCE_LABELS[source_id] for source_id in BE_SOURCE_IDS
    ]
    # The Microcosm-BE text recorded for the EUROMOD source never reaches the
    # bundle, and no cell gains comparison fields.
    for content in bundle_files(tmp_path / "current").values():
        text = content.decode()
        assert "Microcosm-BE: synthetic" not in text
        assert "gap_tags" not in text
        assert "estimate_source" not in text


def test_be_fixture_run_and_bundle_bytes_match_main(tmp_path: Path) -> None:
    # Absolute pins for the published Belgium run's shape. Computed with
    # main's harness at 1e5e147 (evaluation_harness from git archive): it
    # builds this fixture's run with the same run ID and estimate bytes, and
    # publishes the same three partitions. A change here changes the bytes
    # of a Belgium bundle on Hugging Face.
    snapshot, run = be_main_shaped_inputs(tmp_path)
    run_manifest = json.loads((run / "run_manifest.json").read_text())
    assert run_manifest["run_id"] == "evaluation-94988ea962e8ad0ed05877e4"
    assert run_manifest["estimates_sha256"] == (
        "7839bd7a4d318d94a79ebda059d6d792069d476f2e7364c58919afa353ec9baa"
    )
    manifest = publish_frontend_bundle(snapshot, run, tmp_path / "frontend")
    partitions = manifest["partitions"]
    assert partitions["summary"]["sha256"] == (
        "ddc3960b8c9774d9ae71d2f407821f5151cd6ac4009cf04066a58c5c10419fcc"
    )
    assert partitions["groups"]["sha256"] == (
        "e89afffb0ad69313718833b0370e05c56b0946d3a7603259149aefaf6070cf9c"
    )
    assert [partition["sha256"] for partition in partitions["facts"]] == [
        "b59e8d264b590557291d9dfc58927105c52de7cb827aa4d388a247c75cfd2b44"
    ]


def test_checkpoint_summary_adds_keys_only_for_fields_a_checkpoint_has(
    tmp_path: Path,
) -> None:
    from evaluation_harness.adapters.precomputed_checkpoint import (
        CHECKPOINT_SCHEMA,
        load_precomputed_checkpoint,
    )
    from scripts.run_full_chronicle_evaluation import _checkpoint_summary

    facts = (be_fact("fact-a", "10"),)
    payload = {
        "schema_version": CHECKPOINT_SCHEMA,
        "source_id": "euromod_be2025_jrc_silc",
        "label": DEFAULT_SOURCE_LABELS["euromod_be2025_jrc_silc"],
        "engine": "EUROMOD BE_2025 (JRC baseline)",
        "dataset": "eu_silc_be (JRC input, not held)",
        "jurisdiction": "BE",
        "population_year": 2025,
        "provenance": MICROCOSM_BE_PROVENANCE,
        "rows": [
            {
                "row_key": "population",
                "role": "validation",
                "concept": "population",
                "period": 2026,
                "chronicle_record_ids": ["record-fact-a"],
                "benchmark_value": 10,
                "estimate": 11,
                "estimate_basis": "engine_simulated",
                "unit": "count",
                "note": "fixture row",
            }
        ],
    }
    path = tmp_path / "euromod_be2025_jrc_silc.json"
    path.write_text(json.dumps(payload))
    # An existing Belgium checkpoint: exactly the keys the runner on main wrote.
    recorded = _checkpoint_summary(load_precomputed_checkpoint(path, facts))
    assert set(recorded) == MAIN_CHECKPOINT_SUMMARY_KEYS

    payload["presentation"] = {"input_basis": "EUROMOD totals."}
    payload["rows"][0]["comparison"] = COMPARISON
    path.write_text(json.dumps(payload))
    recorded = _checkpoint_summary(load_precomputed_checkpoint(path, facts))
    assert set(recorded) == MAIN_CHECKPOINT_SUMMARY_KEYS | {
        "presentation",
        "row_annotations",
    }
    assert recorded["row_annotations"] == {"fact-a": COMPARISON}


def be2026_checkpoint_entry() -> dict[str, Any]:
    """The display fields the EUROMOD JRC builder writes for Belgium."""

    from scripts import build_euromod_jrc_checkpoints as builder

    reports = builder.load_yaml(builder.REPORTS_PATH)
    report = reports["countries"]["BE"]
    return {
        "provenance": (
            f"{INPUT_BASIS} Published in the JRC EUROMOD Country Report - "
            "Belgium 2022-2025 (2026), Annex 3."
        ),
        "presentation": {
            "kind": "published_totals",
            "input_basis": INPUT_BASIS,
            "system_year": "2022–2025 (one row per tax-benefit system year)",
            "input_period": " ".join(report["input_period"].split()),
            # The main-shaped Belgium fixture dates its facts 2026, outside
            # the report's 2022-2025 systems, so the entry states the SILC
            # income year Belgium's report gives for its 2023-2025 systems
            # for every figure; test_euromod_jrc_checkpoints pins the
            # per-system-year label the builder writes.
            "silc_income_year": builder.silc_income_year_value(
                builder.silc_income_years_by_system_year(
                    "BE", report, reports["system_years"]
                )[2025]
            ),
            "credit": builder._report_text(reports, report, "credit"),
            "acknowledgement": builder._report_text(
                reports, report, "acknowledgement"
            ),
        },
    }


def test_belgium_page_acknowledges_only_the_reproduced_figures(
    tmp_path: Path,
) -> None:
    # The Belgium page shows figures we produced by running EUROMOD on
    # Microcosm-BE beside figures reproduced from the JRC country report, so
    # the page's acknowledgement must speak of the reproduced figures only.
    snapshot, run = be_main_shaped_inputs(
        tmp_path,
        source_ids=BE_2026_SOURCE_IDS,
        checkpoint_extra={"euromod_be2026_jrc_silc": be2026_checkpoint_entry()},
    )
    output = tmp_path / "frontend"
    manifest = publish_frontend_bundle(snapshot, run, output)
    assert verify_frontend_bundle(output) == manifest

    summary = json.loads((output / "summary.json").read_text())
    by_source = {row["source_id"]: row for row in summary["sources"]}
    assert list(by_source) == list(BE_2026_SOURCE_IDS)
    acknowledgements = [
        row["presentation"]["acknowledgement"]
        for row in summary["sources"]
        if "acknowledgement" in row.get("presentation", {})
    ]
    (acknowledgement,) = acknowledgements
    assert acknowledgement.startswith(
        "The EUROMOD-on-EU-SILC figures here are reproduced from the published "
        "EUROMOD Country Reports (EUROMOD J2.0+, tax-benefit systems "
        "2022–2025); we did not run EUROMOD to produce them."
    )
    # No sentence denies that any EUROMOD run is on the page.
    assert "we did not run EUROMOD." not in acknowledgement
    assert "The reproduced figures are the JRC's and the national teams'" in (
        acknowledgement
    )

    # The Microcosm × EUROMOD source is our own run: no presentation, no
    # reproduced-figure labels, and its summary measure stays.
    euromod_run = by_source["microcosm_be_v04_euromod"]
    assert set(euromod_run) == MAIN_SOURCE_SUMMARY_KEYS
    assert euromod_run["label"] == DEFAULT_SOURCE_LABELS["microcosm_be_v04_euromod"]
    assert euromod_run["score"]["display_score"] is not None
    reproduced = by_source["euromod_be2026_jrc_silc"]
    assert reproduced["presentation"]["kind"] == "published_totals"
    assert reproduced["score"]["display_score"] is None
    assert reproduced["score"]["loss"] is None
    assert "performance_buckets" not in reproduced
    for group in json.loads((output / "groups.json").read_text())["groups"]:
        assert not SUMMARY_MEASURE_FIELDS & set(
            group["sources"]["euromod_be2026_jrc_silc"]
        )
        # Our own runs keep every measure.
        assert SUMMARY_MEASURE_FIELDS <= set(
            group["sources"]["microcosm_be_v04_euromod"]
        )

    rows = json.loads((output / "facts" / "00001.json").read_text())["rows"]
    for row in rows:
        for source_id in ("microcosm_be_v04_axiom", "microcosm_be_v04_euromod"):
            # Our own runs gain no reproduced-figure label. A Microcosm cell
            # keeps the policy period its capability states, as it does on main.
            assert not REPRODUCED_FIGURE_LABEL_FIELDS & set(row["sources"][source_id])
    figures = [
        row["sources"]["euromod_be2026_jrc_silc"]
        for row in rows
        if "estimate" in row["sources"]["euromod_be2026_jrc_silc"]
    ]
    assert len(figures) == 2
    for cell in figures:
        assert cell["input_basis"] == INPUT_BASIS
        assert cell["credit"].startswith(
            "EUROMOD J2.0+ figures published by the JRC and the Belgian EUROMOD "
            "national team"
        )
        # The Belgian report's EU-SILC 2024 input: income year 2023.
        assert cell["silc_income_year"] == "2023"
        # This fixture's capabilities state a policy period, which the cell
        # keeps; a checkpoint source's has none, and its cells take the row's
        # period (test_presentation_source_figures_state_input_basis_credit_and_year).
        assert "policy_period" in cell


@pytest.mark.parametrize(
    ("entry", "source_id"),
    [
        # The published Belgium run's EUROMOD source, had its checkpoint
        # gained presentation: the Microcosm-BE text must not reach it.
        (
            {"presentation": {"input_basis": INPUT_BASIS}},
            "euromod_be2025_jrc_silc",
        ),
        # Opens with the input basis but describes a Microcosm build.
        (
            {
                "presentation": {"input_basis": INPUT_BASIS},
                "provenance": f"{INPUT_BASIS} {MICROCOSM_BE_PROVENANCE}",
            },
            "euromod_be2025_jrc_silc",
        ),
        # Presentation with no input basis to open the provenance.
        (
            {
                "presentation": {"system_year": "2025"},
                "provenance": INPUT_BASIS,
            },
            "euromod_be2025_jrc_silc",
        ),
    ],
)
def test_non_microcosm_provenance_must_open_with_its_input_basis(
    tmp_path: Path, entry: dict[str, Any], source_id: str
) -> None:
    snapshot, run = be_main_shaped_inputs(
        tmp_path, checkpoint_extra={source_id: entry}
    )
    with pytest.raises(
        ValueError, match="provenance must start with its presentation input_basis"
    ):
        publish_frontend_bundle(snapshot, run, tmp_path / "frontend")


def test_microcosm_source_keeps_its_own_provenance_with_presentation(
    tmp_path: Path,
) -> None:
    snapshot, run = be_main_shaped_inputs(
        tmp_path,
        checkpoint_extra={
            "microcosm_be_v04_axiom": {"presentation": {"system_year": "2026"}}
        },
    )
    output = tmp_path / "frontend"
    publish_frontend_bundle(snapshot, run, output)
    by_source = {
        row["source_id"]: row
        for row in json.loads((output / "summary.json").read_text())["sources"]
    }
    microcosm = by_source["microcosm_be_v04_axiom"]
    assert microcosm["provenance"] == MICROCOSM_BE_PROVENANCE
    assert microcosm["presentation"] == {"system_year": "2026"}
    assert "provenance" not in by_source["euromod_be2025_jrc_silc"]
    # A presentation without the published_totals kind withholds nothing: the
    # Microcosm source keeps its score, mean gap and buckets, in the summary
    # and in every group, and its figures gain no reproduced-figure label.
    assert microcosm["score"]["display_score"] is not None
    assert microcosm["score"]["loss"] is not None
    assert "performance_buckets" in microcosm
    assert all(
        SUMMARY_MEASURE_FIELDS <= set(cell)
        for cell in group_cells(output, "microcosm_be_v04_axiom")
    )
    for row in json.loads((output / "facts" / "00001.json").read_text())["rows"]:
        assert not REPRODUCED_FIGURE_LABEL_FIELDS & set(
            row["sources"]["microcosm_be_v04_axiom"]
        )
