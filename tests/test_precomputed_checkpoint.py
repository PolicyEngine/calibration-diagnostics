import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from evaluation_harness.adapters.precomputed_checkpoint import (
    CHECKPOINT_SCHEMA,
    GAP_TAGS,
    PRESENTATION_KINDS,
    PUBLISHED_TOTALS_INPUT_BASIS,
    checkpoint_calibration_exposure,
    load_precomputed_checkpoint,
    materialize_precomputed_checkpoint_results,
    precomputed_checkpoint_capability_specs,
    silc_income_year_for_system_year,
    silc_income_years_by_system_year,
    validate_comparison,
)
from evaluation_harness.contracts import (
    CalibrationExposure,
    CapabilityResult,
    CapabilityStatus,
    ExecutionMethod,
    FactContract,
    PeriodTreatment,
    SourceType,
    TypedPeriod,
)
from evaluation_harness.planner import EvaluationSourceManifest


PERIOD = TypedPeriod.parse("calendar_year:2026")


def fact(key: str, record_id: str, value: str) -> FactContract:
    return FactContract(
        fact_key=key,
        source="statbel_population_structure",
        jurisdiction="BE",
        period=PERIOD,
        geography_level="country",
        geography_id="BE",
        entity="person",
        measure="people",
        unit="count",
        value=Decimal(value),
        dimensions={},
        universe_constraints=(),
        provenance_class="administrative",
        lineage={"source_record_id": record_id},
    )


def source() -> EvaluationSourceManifest:
    return EvaluationSourceManifest(
        source_id="fixture_source",
        source_type=SourceType.MODEL_DATASET_PAIR,
        dataset_version="fixture_dataset",
        model_version="fixture_engine",
        jurisdictions=frozenset({"BE"}),
        population_period=PERIOD,
        policy_period=PERIOD,
        native_fact_periods=frozenset({PERIOD.canonical}),
        advanced_fact_periods=frozenset(),
        geographies=frozenset({"country"}),
        entities=frozenset({"person"}),
        weights={"person": "person_weight"},
        geography_methods={"country": "national"},
        available=True,
    )


def checkpoint_payload() -> dict:
    return {
        "schema_version": CHECKPOINT_SCHEMA,
        "source_id": "fixture_source",
        "label": "Fixture source",
        "engine": "fixture_engine",
        "dataset": "fixture_dataset",
        "jurisdiction": "BE",
        "population_year": 2026,
        "provenance": "Fixture provenance retained verbatim.",
        "inputs": {"sha256": "abc"},
        "rows": [
            {
                "row_key": "population_sum",
                "role": "target",
                "concept": "two-part population",
                "period": 2026,
                "chronicle_record_ids": ["record-a", "record-b"],
                "benchmark_value": 30,
                "estimate": 31,
                "estimate_basis": "dataset_weights",
                "unit": "persons",
                "note": "calibrated weights",
            },
            {
                "row_key": "simulated_target",
                "role": "target",
                "concept": "simulated calibrated concept",
                "period": 2026,
                "chronicle_record_ids": ["record-c"],
                "benchmark_value": 40,
                "estimate": 38,
                "estimate_basis": "engine_simulated",
                "unit": "persons",
                "note": "independent engine value",
            },
            {
                "row_key": "unsupported_validation",
                "role": "validation",
                "concept": "unavailable concept",
                "period": 2026,
                "chronicle_record_ids": ["record-d"],
                "benchmark_value": 50,
                "estimate": None,
                "estimate_basis": "unsupported",
                "unit": "persons",
                "note": "checkpoint does not contain this estimate",
            },
        ],
    }


def write_checkpoint(path: Path, payload: dict | None = None) -> None:
    path.write_text(json.dumps(payload or checkpoint_payload()))


def fixture_facts() -> tuple[FactContract, ...]:
    return (
        fact("fact-a", "record-a", "10"),
        fact("fact-b", "record-b", "20"),
        fact("fact-c", "record-c", "40"),
        fact("fact-d", "record-d", "50"),
    )


@pytest.mark.parametrize(
    ("record_ids", "basis", "targets", "expected"),
    [
        (
            ("a", "b"),
            "dataset_weights",
            {"a", "b"},
            CalibrationExposure.DIRECT_CALIBRATION_TARGET,
        ),
        (
            ("a",),
            "calibration_measure",
            {"a"},
            CalibrationExposure.DIRECT_CALIBRATION_TARGET,
        ),
        (
            ("a",),
            "engine_simulated",
            {"a"},
            CalibrationExposure.RELATED_CALIBRATION_FAMILY,
        ),
        (
            ("a",),
            "input_carried",
            {"a"},
            CalibrationExposure.OUT_OF_SAMPLE,
        ),
        (
            ("a", "b"),
            "dataset_weights",
            {"a"},
            CalibrationExposure.OUT_OF_SAMPLE,
        ),
        (
            ("a",),
            "unsupported",
            {"a"},
            CalibrationExposure.OUT_OF_SAMPLE,
        ),
    ],
)
def test_checkpoint_calibration_exposure_rule(
    record_ids: tuple[str, ...],
    basis: str,
    targets: set[str],
    expected: CalibrationExposure,
) -> None:
    assert checkpoint_calibration_exposure(record_ids, basis, targets) is expected


def test_load_checkpoint_resolves_composite_to_one_summed_score(
    tmp_path: Path,
) -> None:
    checkpoint_path = tmp_path / "checkpoint.json"
    write_checkpoint(checkpoint_path)

    checkpoint = load_precomputed_checkpoint(
        checkpoint_path,
        fixture_facts(),
        calibration_target_record_ids={"record-a", "record-b", "record-c"},
    )

    assert checkpoint.provenance == "Fixture provenance retained verbatim."
    assert checkpoint.row_count == checkpoint.resolved_row_count == 3
    composite = checkpoint.entries[0]
    assert composite.fact_keys == ("fact-a", "fact-b")
    assert composite.anchor_fact_key == "fact-a"
    assert composite.benchmark_value == Decimal("30")
    assert composite.calibration_exposure is (
        CalibrationExposure.DIRECT_CALIBRATION_TARGET
    )
    assert len(checkpoint.aligned_facts) == 2
    assert {row.aligned_value for row in checkpoint.aligned_facts} == {
        Decimal("30")
    }
    assert all(
        row.observed_value in {Decimal("10"), Decimal("20")}
        for row in checkpoint.aligned_facts
    )
    assert [row.score_eligible for row in checkpoint.declarations] == [True, False]
    assert all(row.semantic for row in checkpoint.declarations)
    anchor_alignment = checkpoint.aligned_facts[0]
    assert anchor_alignment.metadata["chronicle_record_ids"] == [
        "record-a",
        "record-b",
    ]
    assert anchor_alignment.metadata["input_fact_keys"] == ["fact-a", "fact-b"]
    assert checkpoint.aligned_facts[1].metadata["group_anchor_alignment_id"] == (
        anchor_alignment.alignment_id
    )


def test_checkpoint_specs_materialize_supported_and_explain_unsupported(
    tmp_path: Path,
) -> None:
    checkpoint_path = tmp_path / "checkpoint.json"
    write_checkpoint(checkpoint_path)
    facts = fixture_facts()
    checkpoint = load_precomputed_checkpoint(
        checkpoint_path,
        facts,
        calibration_target_record_ids={"record-a", "record-b", "record-c"},
    )
    manifest = source()
    specs = {
        spec.fact_key: spec
        for spec in precomputed_checkpoint_capability_specs(
            checkpoint,
            source=manifest,
        )
    }
    assert set(specs) == {"fact-a", "fact-c", "fact-d"}
    assert specs["fact-a"].status is CapabilityStatus.CALIBRATION_TARGET
    assert specs["fact-a"].period_treatment is PeriodTreatment.ALIGNED_FACT
    assert specs["fact-c"].status is CapabilityStatus.MODEL
    assert specs["fact-c"].calibration_exposure is (
        CalibrationExposure.RELATED_CALIBRATION_FAMILY
    )
    assert specs["fact-d"].status is CapabilityStatus.UNSUPPORTED_CONCEPT
    assert specs["fact-d"].reason_code == "checkpoint_estimate_unsupported"
    assert specs["fact-d"].reason_detail == (
        "checkpoint does not contain this estimate"
    )

    capabilities = tuple(
        CapabilityResult.unsupported(
            snapshot_id="snapshot-be",
            fact=row,
            source_id=manifest.source_id,
            source_type=manifest.source_type,
            mapping_release="empty-mappings",
            status=CapabilityStatus.UNSUPPORTED_CONCEPT,
            reason_code="mapping_not_found",
            reason_detail="No ordinary mapping exists.",
        )
        for row in facts
    )
    materialized, results = materialize_precomputed_checkpoint_results(
        capabilities,
        checkpoint,
        source=manifest,
    )
    by_fact = {row.fact_key: row for row in materialized}
    assert by_fact["fact-a"].execution_method is ExecutionMethod.PRECOMPUTED
    assert by_fact["fact-a"].score_eligible
    assert by_fact["fact-b"].reason_code == "mapping_not_found"
    assert by_fact["fact-d"].execution_method is ExecutionMethod.NONE
    assert by_fact["fact-d"].reason_code == "checkpoint_estimate_unsupported"
    assert by_fact["fact-d"].reason_detail == (
        "checkpoint does not contain this estimate"
    )
    assert by_fact["fact-d"].calibration_exposure is (
        CalibrationExposure.OUT_OF_SAMPLE
    )
    result_by_fact = {row.fact_key: row for row in results}
    assert set(result_by_fact) == {"fact-a", "fact-c"}
    assert result_by_fact["fact-a"].estimate == Decimal("31")
    assert result_by_fact["fact-a"].estimate_basis == "dataset_weights"
    assert result_by_fact["fact-c"].estimate_basis == "engine_simulated"


def test_checkpoint_rejects_benchmark_that_is_not_chronicle_sum(
    tmp_path: Path,
) -> None:
    payload = checkpoint_payload()
    payload["rows"][0]["benchmark_value"] = 29
    checkpoint_path = tmp_path / "checkpoint.json"
    write_checkpoint(checkpoint_path, payload)

    with pytest.raises(ValueError, match="benchmark does not match Chronicle sum"):
        load_precomputed_checkpoint(checkpoint_path, fixture_facts())


REPORT_URL = (
    "https://euromod-web.jrc.ec.europa.eu/sites/default/files/2026-02/Y16_CR_FR.pdf"
)


def eu_fact(
    key: str,
    record_id: str,
    value: str,
    *,
    source: str = "eurostat",
    provenance_class: str = "administrative",
    unit: str = "eur",
) -> FactContract:
    return FactContract(
        fact_key=key,
        source=source,
        jurisdiction="FR",
        period=TypedPeriod.parse("calendar_year:2023"),
        geography_level="country",
        geography_id="FR",
        entity="government",
        measure="eurostat.gov_10a_taxag.revenue",
        unit=unit,
        value=Decimal(value),
        dimensions={"geo": "FR"},
        universe_constraints=(),
        provenance_class=provenance_class,
        lineage={"source_record_id": record_id},
    )


def eu_facts(**overrides) -> tuple[FactContract, ...]:
    return (
        eu_fact("fact-tax", "eurostat.tax", "74963000000", **overrides),
        eu_fact("fact-benefit", "eurostat.benefit", "8000000000"),
        eu_fact("fact-people", "eurostat.people", "500000", unit="count"),
    )


def estimate_source(**overrides) -> dict:
    value = {
        "report_url": REPORT_URL,
        "report_sha256": "c" * 64,
        "table": "A3.4",
        "table_row": 3,
        "variable": "tin_s",
        "simulated": "Y",
        "pdf_page": 41,
        "printed_value": "74,963",
        "printed_unit": "million national currency per year",
    }
    value.update(overrides)
    return value


def euromod_payload() -> dict:
    return {
        "schema_version": CHECKPOINT_SCHEMA,
        "source_id": "euromod_fr2026_jrc_silc",
        "label": "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)",
        "engine": "EUROMOD FR_2026",
        "dataset": "EU-SILC 2023 (uprated)",
        "jurisdiction": "FR",
        "population_year": 2023,
        "provenance": (
            "EUROMOD totals simulated on uprated EU-SILC survey input, not "
            "administrative statistics."
        ),
        "presentation": {
            "input_basis": "EUROMOD totals simulated on uprated EU-SILC input.",
            "system_year": "2026",
            "input_period": "EU-SILC 2023, income reference year 2022",
        },
        "benchmark_sources": ["eurostat"],
        "rows": [
            {
                "row_key": "a3_4_tin_s_2023",
                "role": "validation",
                "concept": "personal income tax",
                "period": 2023,
                "chronicle_record_ids": ["eurostat.tax"],
                "benchmark_value": 74963000000,
                "estimate": 74963000000,
                "estimate_basis": "engine_simulated",
                "unit": "eur",
                "note": "JRC country report table A3.4",
                "estimate_source": estimate_source(),
            },
            {
                "row_key": "a3_6_bfa_2023",
                "role": "validation",
                "concept": "family benefits",
                "period": 2023,
                "chronicle_record_ids": ["eurostat.benefit"],
                "benchmark_value": 8000000000,
                "estimate": "7612.5e6",
                "estimate_basis": "input_carried",
                "unit": "eur",
                "note": "JRC country report table A3.6",
                "estimate_source": estimate_source(
                    table="A3.6",
                    variable="bfa",
                    simulated="N",
                    printed_value="7,612.5",
                ),
            },
            {
                "row_key": "a3_2_recipients_2023",
                "role": "validation",
                "concept": "recipients",
                "period": 2023,
                "chronicle_record_ids": ["eurostat.people"],
                "benchmark_value": 500000,
                "estimate": None,
                "estimate_basis": "unsupported",
                "unit": "persons",
                "note": "Not comparable with the benchmark universe",
                "estimate_source": estimate_source(
                    table="A3.2",
                    simulated="not_printed",
                    printed_value="n/a",
                    printed_unit="thousand persons",
                ),
            },
        ],
    }


def euromod_source() -> EvaluationSourceManifest:
    return replace(
        source(),
        source_id="euromod_fr2026_jrc_silc",
        jurisdictions=frozenset({"FR"}),
        native_fact_periods=frozenset({"calendar_year:2023"}),
        entities=frozenset({"government"}),
    )


def load_euromod(tmp_path: Path, payload: dict, facts=None):
    path = tmp_path / "euromod.json"
    write_checkpoint(path, payload)
    return load_precomputed_checkpoint(path, facts or eu_facts())


def test_checkpoint_carries_presentation_benchmark_sources_and_estimate_source(
    tmp_path: Path,
) -> None:
    payload = euromod_payload()
    checkpoint = load_euromod(tmp_path, payload)
    assert checkpoint.presentation == payload["presentation"]
    assert checkpoint.benchmark_sources == ("eurostat",)
    by_row = {entry.row_key: entry for entry in checkpoint.entries}
    assert by_row["a3_4_tin_s_2023"].estimate_source == estimate_source()
    assert by_row["a3_6_bfa_2023"].estimate == Decimal("7612500000")

    manifest = euromod_source()
    capabilities = tuple(
        CapabilityResult.unsupported(
            snapshot_id="snapshot-fr",
            fact=row,
            source_id=manifest.source_id,
            source_type=manifest.source_type,
            mapping_release="empty-mappings",
            status=CapabilityStatus.UNSUPPORTED_CONCEPT,
            reason_code="mapping_not_found",
            reason_detail="No ordinary mapping exists.",
        )
        for row in eu_facts()
    )
    _, results = materialize_precomputed_checkpoint_results(
        capabilities, checkpoint, source=manifest
    )
    result_by_fact = {row.fact_key: row for row in results}
    assert set(result_by_fact) == {"fact-tax", "fact-benefit"}
    assert result_by_fact["fact-tax"].estimate_source == estimate_source()
    assert result_by_fact["fact-benefit"].estimate_source["simulated"] == "N"
    assert result_by_fact["fact-benefit"].estimate_basis == "input_carried"


def test_checkpoint_without_new_fields_keeps_its_shape(tmp_path: Path) -> None:
    checkpoint_path = tmp_path / "checkpoint.json"
    write_checkpoint(checkpoint_path)
    checkpoint = load_precomputed_checkpoint(checkpoint_path, fixture_facts())
    assert checkpoint.presentation is None
    assert checkpoint.benchmark_sources is None
    assert all(entry.estimate_source is None for entry in checkpoint.entries)
    assert all(entry.comparison is None for entry in checkpoint.entries)


def comparison(**overrides) -> dict:
    value = {
        "gap_tags": ["definitional"],
        "tag_evidence": {
            "pdf_page": 174,
            "source": "Tax authorities",
            "comments": "incometax + dividend tax",
        },
        "external_survey_based_stated": False,
        "external_scope_beyond_private_households_stated": False,
    }
    value.update(overrides)
    return value


def test_checkpoint_carries_each_rows_comparison(tmp_path: Path) -> None:
    payload = euromod_payload()
    payload["rows"][0]["comparison"] = comparison()
    payload["rows"][2]["comparison"] = comparison(
        gap_tags=["unsourced_external"],
        tag_evidence={"pdf_page": 175, "source": "", "comments": ""},
    )
    checkpoint = load_euromod(tmp_path, payload)
    by_row = {entry.row_key: entry for entry in checkpoint.entries}
    assert by_row["a3_4_tin_s_2023"].comparison == comparison()
    assert by_row["a3_6_bfa_2023"].comparison is None
    # Unsupported rows keep their comparison too.
    assert by_row["a3_2_recipients_2023"].comparison["gap_tags"] == [
        "unsourced_external"
    ]


def test_checkpoint_accepts_credit_and_acknowledgement(tmp_path: Path) -> None:
    payload = euromod_payload()
    payload["presentation"].update(
        {
            "credit": (
                "EUROMOD J2.0+ figures published by the JRC and the French "
                "EUROMOD national team. CC BY 4.0. Reproduced from the report; "
                "we did not run EUROMOD."
            ),
            "acknowledgement": "We did not run EUROMOD.",
        }
    )
    presentation = load_euromod(tmp_path, payload).presentation
    assert list(presentation) == [
        "input_basis",
        "system_year",
        "input_period",
        "credit",
        "acknowledgement",
    ]
    assert presentation["credit"].endswith("we did not run EUROMOD.")


@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("unsourced_external", "must be an object"),
        ({"gap_tags": ["coverage"]}, "missing="),
        ({**comparison(), "note": "x"}, "unknown=\\['note'\\]"),
        # The flags were renamed: the old names are unknown fields.
        (
            {
                **comparison(),
                "external_survey_based": False,
            },
            "unknown=\\['external_survey_based'\\]",
        ),
        (comparison(gap_tags="definitional"), "must be a list of tags"),
        (comparison(gap_tags=[1]), "must be a list of tags"),
        (comparison(gap_tags=["definitional", "definitional"]), "duplicate"),
        (comparison(gap_tags=["scope"]), "unknown tags"),
        # The three tags are the only ones; no fourth value stands for "none".
        (comparison(gap_tags=["unclassified"]), "unknown tags"),
        (comparison(tag_evidence="p. 174"), "tag_evidence must be an object"),
        (
            comparison(tag_evidence={"pdf_page": 174, "source": "NBB"}),
            "missing=\\['comments'\\]",
        ),
        (
            comparison(
                tag_evidence={"pdf_page": 0, "source": "NBB", "comments": "-"}
            ),
            "pdf_page",
        ),
        (
            comparison(
                tag_evidence={"pdf_page": True, "source": "NBB", "comments": "-"}
            ),
            "pdf_page",
        ),
        (
            comparison(
                tag_evidence={"pdf_page": 174, "source": None, "comments": "-"}
            ),
            "must be a string",
        ),
        (
            comparison(
                tag_evidence={"pdf_page": 174, "source": "x" * 601, "comments": "-"}
            ),
            "longer than",
        ),
        # unsourced_external holds exactly when the Source cell is blank or "-".
        (
            comparison(
                tag_evidence={"pdf_page": 174, "source": "-", "comments": "only"}
            ),
            "unsourced_external",
        ),
        (
            comparison(
                gap_tags=["unsourced_external"],
                tag_evidence={"pdf_page": 174, "source": "NBB", "comments": "-"},
            ),
            "unsourced_external",
        ),
        (
            comparison(
                gap_tags=["unsourced_external", "coverage"],
                tag_evidence={"pdf_page": 174, "source": "", "comments": "-"},
            ),
            "needs report text",
        ),
        (
            comparison(
                tag_evidence={
                    "pdf_page": 174,
                    "source": "Tax authorities",
                    "comments": "incometax + dividend tax",
                    "note": "",
                }
            ),
            "note must be a non-empty single line",
        ),
        (
            comparison(
                tag_evidence={
                    "pdf_page": 174,
                    "source": "Tax authorities",
                    "comments": "incometax + dividend tax",
                    "note": "line one\nline two",
                }
            ),
            "note must be a non-empty single line",
        ),
        (
            comparison(
                tag_evidence={
                    "pdf_page": 174,
                    "source": "Tax authorities",
                    "comments": "incometax + dividend tax",
                    "note": "x" * 201,
                }
            ),
            "note is longer than",
        ),
        (
            comparison(
                tag_evidence={
                    "pdf_page": 174,
                    "source": "Tax authorities",
                    "comments": "incometax + dividend tax",
                    "reading": "x",
                }
            ),
            "unknown=\\['reading'\\]",
        ),
        (comparison(external_survey_based_stated=0), "true or false"),
        (
            comparison(external_scope_beyond_private_households_stated="false"),
            "true or false",
        ),
    ],
)
def test_checkpoint_rejects_malformed_comparison(
    tmp_path: Path, value: object, match: str
) -> None:
    payload = euromod_payload()
    payload["rows"][0]["comparison"] = value
    with pytest.raises(ValueError, match=match):
        load_euromod(tmp_path, payload)


def test_gap_tags_are_exactly_the_three_owner_tags() -> None:
    assert GAP_TAGS == ("definitional", "coverage", "unsourced_external")


@pytest.mark.parametrize("tag", GAP_TAGS)
def test_every_gap_tag_validates_with_fitting_evidence(tag: str) -> None:
    source = "" if tag == "unsourced_external" else "NBB"
    comments = "-" if tag == "unsourced_external" else "only"
    value = comparison(
        gap_tags=[tag],
        tag_evidence={"pdf_page": 1, "source": source, "comments": comments},
    )
    assert validate_comparison(value, context="row") == value


def test_empty_gap_tags_mean_the_report_states_no_gap_type(
    tmp_path: Path,
) -> None:
    # A sourced External whose cells name no scope: the list is empty, and
    # stays an explicit empty list rather than a fourth tag.
    value = comparison(
        gap_tags=[],
        tag_evidence={"pdf_page": 142, "source": "NBB", "comments": "-"},
    )
    assert validate_comparison(value, context="row") == value
    payload = euromod_payload()
    payload["rows"][0]["comparison"] = value
    (entry, *_rest) = load_euromod(tmp_path, payload).entries
    assert entry.comparison["gap_tags"] == []
    # An unsourced External still needs its tag.
    with pytest.raises(ValueError, match="unsourced_external"):
        validate_comparison(
            comparison(
                gap_tags=[],
                tag_evidence={"pdf_page": 142, "source": "-", "comments": "-"},
            ),
            context="row",
        )


def test_tag_evidence_keeps_the_taggers_note() -> None:
    value = comparison(
        gap_tags=[],
        tag_evidence={
            "pdf_page": 120,
            "source": "Statistical Information On Social Welfare Service",
            "comments": "For number of PRSI taxpayers, we only count Class A",
            "note": "The comment is about payer numbers, not amounts.",
        },
    )
    assert validate_comparison(value, context="row") == value


# A sentence of the Belgian report's prose (section 4.1.2, footnote 35).
PROSE = {
    "pdf_page": 107,
    "text": (
        "Therefore, the validation is carried out using the amounts and "
        "beneficiaries of regular income support only."
    ),
}


def prose_comparison(prose: object = None, **evidence) -> dict:
    return comparison(
        gap_tags=["definitional"],
        tag_evidence={
            "pdf_page": 149,
            "source": "NBB (amounts)/POD MI (recipients)",
            "comments": "<2018 = 2018; >2022 = 2022",
            "prose": PROSE if prose is None else prose,
            **evidence,
        },
    )


def test_tag_evidence_keeps_a_prose_statement(tmp_path: Path) -> None:
    # A tag the report states in its prose, not in its Source or Comments
    # cell, keeps the report's sentence and its PDF page.
    value = prose_comparison()
    assert validate_comparison(value, context="row") == value
    payload = euromod_payload()
    payload["rows"][0]["comparison"] = value
    (entry, *_rest) = load_euromod(tmp_path, payload).entries
    assert entry.comparison["tag_evidence"]["prose"] == PROSE
    assert list(entry.comparison["tag_evidence"]) == [
        "pdf_page",
        "source",
        "comments",
        "prose",
    ]


def test_a_prose_statement_is_report_text_for_a_definitional_tag() -> None:
    # The cells print no source and no comment; the prose sentence carries
    # the definitional tag.
    value = comparison(
        gap_tags=["definitional", "unsourced_external"],
        tag_evidence={"pdf_page": 149, "source": "", "comments": "", "prose": PROSE},
    )
    assert validate_comparison(value, context="row") == value


@pytest.mark.parametrize(
    ("gap_tags", "source"),
    [
        # "The report states no gap type" beside the report's own statement.
        ([], "NBB (amounts)/POD MI (recipients)"),
        # unsourced_external rests on the blank Source cell, not on prose.
        (["unsourced_external"], ""),
    ],
)
def test_a_prose_statement_needs_a_tag_that_rests_on_it(
    gap_tags: list[str], source: str
) -> None:
    value = comparison(
        gap_tags=gap_tags,
        tag_evidence={"pdf_page": 149, "source": source, "comments": "-", "prose": PROSE},
    )
    with pytest.raises(ValueError, match="prose needs a definitional or coverage tag"):
        validate_comparison(value, context="row")
    # Without the prose the same row is valid.
    del value["tag_evidence"]["prose"]
    assert validate_comparison(value, context="row") == value


@pytest.mark.parametrize(
    ("prose", "match"),
    [
        ("p. 107", "prose must be an object"),
        ({"pdf_page": 107}, "missing=\\['text'\\]"),
        ({"text": PROSE["text"]}, "missing=\\['pdf_page'\\]"),
        ({**PROSE, "page": 105}, "unknown=\\['page'\\]"),
        ({**PROSE, "pdf_page": 0}, "prose pdf_page must be an integer"),
        ({**PROSE, "pdf_page": "107"}, "prose pdf_page must be an integer"),
        ({**PROSE, "pdf_page": True}, "prose pdf_page must be an integer"),
        ({**PROSE, "text": ""}, "prose text must be the report's sentence"),
        ({**PROSE, "text": 7}, "prose text must be the report's sentence"),
        (
            {**PROSE, "text": "Therefore, the validation\nis carried out"},
            "prose text must be the report's sentence",
        ),
        (
            {**PROSE, "text": "Therefore,  the validation is carried out"},
            "prose text must be the report's sentence",
        ),
        (
            {**PROSE, "text": " Therefore, the validation is carried out"},
            "prose text must be the report's sentence",
        ),
        ({**PROSE, "text": "x" * 601}, "prose text is longer than"),
    ],
)
def test_tag_evidence_rejects_a_malformed_prose_statement(
    prose: object, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        validate_comparison(prose_comparison(prose), context="row")


@pytest.mark.parametrize(
    ("presentation", "match"),
    [
        ({}, "non-empty object"),
        ("EUROMOD", "non-empty object"),
        ({"input_basis": ""}, "non-empty string"),
        ({"system_year": 2026}, "non-empty string"),
        ({"input_basis": "x", "colour": "red"}, "unknown fields"),
        ({"kind": "run_output"}, "kind 'run_output' is unknown"),
        ({"kind": ""}, "non-empty string"),
    ],
)
def test_checkpoint_rejects_malformed_presentation(
    tmp_path: Path, presentation: object, match: str
) -> None:
    payload = euromod_payload()
    payload["presentation"] = presentation
    with pytest.raises(ValueError, match=match):
        load_euromod(tmp_path, payload)


# What a reported-totals presentation must state.
PUBLISHED_TOTALS_PRESENTATION = {
    "credit": (
        "EUROMOD J2.0+ figures published by the JRC and the French EUROMOD "
        "national team. CC BY 4.0. Reproduced from the report; we did not run "
        "EUROMOD."
    ),
    "silc_income_year": "2022",
    "system_year": "2026",
    "input_basis": (
        "EUROMOD totals simulated on uprated EU-SILC survey input, not "
        "administrative statistics."
    ),
    "kind": "published_totals",
}


def test_checkpoint_declares_its_kind(tmp_path: Path) -> None:
    assert PRESENTATION_KINDS == ("published_totals",)
    assert PUBLISHED_TOTALS_INPUT_BASIS == (
        "EUROMOD totals simulated on uprated EU-SILC survey input, not "
        "administrative statistics."
    )
    payload = euromod_payload()
    payload["presentation"] = dict(PUBLISHED_TOTALS_PRESENTATION)
    # Returned in the contract's field order, kind first.
    assert list(load_euromod(tmp_path, payload).presentation) == [
        "kind",
        "input_basis",
        "system_year",
        "silc_income_year",
        "credit",
    ]


def without(field: str) -> dict:
    return {
        key: value
        for key, value in PUBLISHED_TOTALS_PRESENTATION.items()
        if key != field
    }


@pytest.mark.parametrize(
    ("presentation", "match"),
    [
        # Each label a reported figure carries is required.
        (without("input_basis"), "requires \\['input_basis'\\]"),
        (without("credit"), "requires \\['credit'\\]"),
        (without("system_year"), "requires \\['system_year'\\]"),
        (without("silc_income_year"), "requires \\['silc_income_year'\\]"),
        # The input basis is the exact sentence, not a paraphrase.
        (
            {
                **PUBLISHED_TOTALS_PRESENTATION,
                "input_basis": "EUROMOD totals simulated on uprated EU-SILC input.",
            },
            "input_basis to be exactly",
        ),
        (
            {
                **PUBLISHED_TOTALS_PRESENTATION,
                "input_basis": PUBLISHED_TOTALS_PRESENTATION["input_basis"] + " ",
            },
            "input_basis to be exactly",
        ),
        # The credit names the JRC and the national team, and the licence.
        (
            {**PUBLISHED_TOTALS_PRESENTATION, "credit": "JRC, CC BY 4.0."},
            "EUROMOD national team",
        ),
        (
            {
                **PUBLISHED_TOTALS_PRESENTATION,
                "credit": (
                    "Figures published by the JRC and the French EUROMOD "
                    "national team."
                ),
            },
            "CC BY 4.0",
        ),
    ],
)
def test_published_totals_presentation_states_every_label(
    tmp_path: Path, presentation: dict, match: str
) -> None:
    payload = euromod_payload()
    payload["presentation"] = presentation
    with pytest.raises(ValueError, match=match):
        load_euromod(tmp_path, payload)


@pytest.mark.parametrize(
    "value",
    [
        "202",
        "2023 ",
        # Matching is exact: "$" alone would also match before a final newline.
        "2023\n",
        "2022 or 2023\n",
        "\n2023",
        "2023/2024",
        "2023 and 2024",
        "2024 or 2023",
        "2023 or 2023",
        "not stated",
        "Not stated in the report",
        # A year is four ASCII digits from 1000 on: the label reaches every
        # figure unchanged.
        "２０２３",
        "٢٠٢٣",
        "0000",
        "0023",
        "3023",
        "2022 or ２０２３",
        "2021 (2022 system); ２０２３ (2023–2025 systems)",
        "2021 (２０２２ system); 2023 (2023–2025 systems)",
        "2021 (2022 system); 2023 (2023–２０２５ systems)",
        "2021 (0000 system); 2023 (0001–0003 systems)",
        # Per run of system years: in order, without gaps, a run's noun
        # matching its length, and each run differing from the one before.
        "2021 (2022 system)",
        "2021 (2022 system);2023 (2023–2025 systems)",
        "2021 (2022 system); 2023 (2023–2025 systems)\n",
        "2021 (2022 systems); 2023 (2023–2025 systems)",
        "2021 (2022 system); 2023 (2023–2025 system)",
        "2021 (2022 system); 2023 (2024–2025 systems)",
        "2023 (2023–2025 systems); 2021 (2022 system)",
        "2021 (2022 system); 2023 (2023–2023 systems)",
        "2021 (2022 system); 2023 (2025–2023 systems)",
        "2021 (2022 system); 2023 (2023-2025 systems)",
        "2023 (2022 system); 2023 (2023–2025 systems)",
        "2021 (2022 system); 2024 or 2023 (2023–2025 systems)",
        "not stated (2022 system); 2023 (2023–2025 systems)",
    ],
)
def test_presentation_rejects_a_malformed_silc_income_year(
    tmp_path: Path, value: str
) -> None:
    payload = euromod_payload()
    payload["presentation"] = {**PUBLISHED_TOTALS_PRESENTATION, "silc_income_year": value}
    with pytest.raises(ValueError, match="silc_income_year must be one four-digit"):
        load_euromod(tmp_path, payload)


def test_presentation_accepts_two_silc_income_years(tmp_path: Path) -> None:
    payload = euromod_payload()
    payload["presentation"] = {
        **PUBLISHED_TOTALS_PRESENTATION,
        "silc_income_year": "2022 or 2023",
    }
    presentation = load_euromod(tmp_path, payload).presentation
    assert presentation["silc_income_year"] == "2022 or 2023"


@pytest.mark.parametrize(
    ("value", "by_year"),
    [
        ("2023", None),
        ("2022 or 2023", None),
        ("not stated in the report", None),
        (
            "2021 (2022 system); 2023 (2023–2025 systems)",
            {2022: "2021", 2023: "2023", 2024: "2023", 2025: "2023"},
        ),
        (
            "not stated in the report (2022 system); 2023 (2023–2025 systems)",
            {
                2022: "not stated in the report",
                2023: "2023",
                2024: "2023",
                2025: "2023",
            },
        ),
        (
            "2021 (2021–2022 systems); 2022 or 2023 (2023 system); 2023 (2024 system)",
            {2021: "2021", 2022: "2021", 2023: "2022 or 2023", 2024: "2023"},
        ),
    ],
)
def test_presentation_states_a_silc_income_year_per_run_of_system_years(
    tmp_path: Path, value: str, by_year: dict[int, str] | None
) -> None:
    # A report that runs its 2022 system on an earlier EU-SILC wave (the
    # Lithuanian report: EU-SILC 2022, income year 2021) states one value
    # per run of system years; each figure takes its own system year's.
    assert silc_income_years_by_system_year(value) == by_year
    for year in (2022, 2023, 2024):
        assert silc_income_year_for_system_year(value, year) == (
            value if by_year is None else by_year[year]
        )
    payload = euromod_payload()
    payload["presentation"] = {**PUBLISHED_TOTALS_PRESENTATION, "silc_income_year": value}
    assert load_euromod(tmp_path, payload).presentation["silc_income_year"] == value


def test_a_figure_outside_the_stated_system_years_has_no_silc_income_year() -> None:
    with pytest.raises(ValueError, match="names no SILC income year for system year 2026"):
        silc_income_year_for_system_year(
            "2021 (2022 system); 2023 (2023–2025 systems)", 2026
        )


def test_a_row_outside_its_sources_stated_system_years_is_refused(
    tmp_path: Path,
) -> None:
    # The fixture's rows describe 2023; the label covers 2021 and 2022. The
    # bundle publisher refuses such a figure too (test_frontend_bundle), but
    # only after the evaluation has run.
    payload = euromod_payload()
    payload["presentation"] = {
        **PUBLISHED_TOTALS_PRESENTATION,
        "silc_income_year": "2021 (2021 system); 2023 (2022 system)",
    }
    with pytest.raises(
        ValueError,
        match="row 'a3_4_tin_s_2023'.*names no SILC income year for system year 2023",
    ):
        load_euromod(tmp_path, payload)
    # A presentation that declares no kind describes no system year per row.
    del payload["presentation"]["kind"]
    assert load_euromod(tmp_path, payload).resolved_row_count == 3


def test_a_reported_totals_row_needs_a_calendar_system_year(tmp_path: Path) -> None:
    facts = tuple(
        replace(fact, period=TypedPeriod.parse("tax_year:2023")) for fact in eu_facts()
    )
    payload = euromod_payload()
    payload["presentation"] = dict(PUBLISHED_TOTALS_PRESENTATION)
    with pytest.raises(
        ValueError,
        match="row 'a3_4_tin_s_2023' has period tax_year:2023, not a calendar",
    ):
        load_euromod(tmp_path, payload, facts)
    del payload["presentation"]["kind"]
    assert load_euromod(tmp_path, payload, facts).resolved_row_count == 3


def test_checkpoint_accepts_partial_presentation(tmp_path: Path) -> None:
    payload = euromod_payload()
    payload["presentation"] = {"system_year": "2026"}
    assert load_euromod(tmp_path, payload).presentation == {"system_year": "2026"}


def test_checkpoint_rejects_printed_value_that_is_not_the_estimate(
    tmp_path: Path,
) -> None:
    payload = euromod_payload()
    payload["rows"][0]["estimate"] = 74963000001
    with pytest.raises(ValueError, match="not the row estimate"):
        load_euromod(tmp_path, payload)


def test_checkpoint_scales_thousand_persons_exactly(tmp_path: Path) -> None:
    payload = euromod_payload()
    row = payload["rows"][2]
    row.update(
        {
            "estimate": 512300,
            "estimate_basis": "engine_simulated",
            "estimate_source": estimate_source(
                printed_value="512.3", printed_unit="thousand persons"
            ),
        }
    )
    checkpoint = load_euromod(tmp_path, payload)
    assert checkpoint.entries[2].estimate == Decimal("512300")
    row["estimate"] = 512000
    with pytest.raises(ValueError, match="not the row estimate"):
        load_euromod(tmp_path, payload)


@pytest.mark.parametrize(
    ("row_index", "basis", "simulated"),
    [
        # A cell EUROMOD does not simulate cannot claim engine_simulated.
        (0, "engine_simulated", "N"),
        # An input-carried row must cite a cell printed as not simulated.
        (1, "input_carried", "Y"),
        (1, "input_carried", "not_printed"),
        # An unsimulated cell is input_carried, never another basis.
        (2, "unsupported", "N"),
    ],
)
def test_checkpoint_rejects_simulated_flag_that_disagrees_with_basis(
    tmp_path: Path, row_index: int, basis: str, simulated: str
) -> None:
    payload = euromod_payload()
    row = payload["rows"][row_index]
    row["estimate_basis"] = basis
    row["estimate_source"]["simulated"] = simulated
    with pytest.raises(ValueError, match="disagrees with estimate_basis"):
        load_euromod(tmp_path, payload)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"report_url": "Y16_CR_FR.pdf"}, "https URL"),
        ({"report_url": "http://example.test/Y16_CR_FR.pdf"}, "https URL"),
        ({"report_sha256": "C" * 64}, "hex"),
        ({"report_sha256": "c" * 63}, "hex"),
        # Exact: "$" alone would also match before a final newline.
        ({"report_sha256": "c" * 64 + "\n"}, "hex"),
        ({"printed_value": "74,963\n"}, "printed number"),
        ({"printed_value": "74,963 "}, "printed number"),
        ({"printed_value": "７４,９６３"}, "printed number"),
        ({"table": ""}, "table"),
        ({"variable": 7}, "variable"),
        ({"table_row": 0}, "table_row"),
        ({"pdf_page": True}, "pdf_page"),
        ({"pdf_page": "41"}, "pdf_page"),
        ({"simulated": "yes"}, "simulated"),
        ({"printed_value": 74963}, "printed_value"),
        ({"printed_value": "74.963,0"}, "printed number"),
        ({"printed_value": "7,49,63"}, "printed number"),
        ({"printed_unit": "EUR million"}, "printed_unit"),
        ({"printed_unit": "thousand persons"}, "does not fit row unit"),
        ({"note": "free text"}, "unknown"),
    ],
)
def test_checkpoint_validates_estimate_source_types(
    tmp_path: Path, overrides: dict, match: str
) -> None:
    payload = euromod_payload()
    payload["rows"][0]["estimate_source"] = estimate_source(**overrides)
    with pytest.raises(ValueError, match=match):
        load_euromod(tmp_path, payload)


def test_checkpoint_requires_every_estimate_source_field(tmp_path: Path) -> None:
    payload = euromod_payload()
    del payload["rows"][0]["estimate_source"]["pdf_page"]
    with pytest.raises(ValueError, match="missing=\\['pdf_page'\\]"):
        load_euromod(tmp_path, payload)
    payload["rows"][0]["estimate_source"] = "Y16_CR_FR.pdf p. 41"
    with pytest.raises(ValueError, match="must be an object"):
        load_euromod(tmp_path, payload)


@pytest.mark.parametrize(
    "provenance_class", ["survey_aggregate", "model_output", "census"]
)
def test_benchmark_sources_refuse_non_administrative_benchmarks(
    tmp_path: Path, provenance_class: str
) -> None:
    with pytest.raises(ValueError, match="administrative facts only"):
        load_euromod(
            tmp_path,
            euromod_payload(),
            eu_facts(provenance_class=provenance_class),
        )


def test_benchmark_sources_refuse_other_sources_even_on_unsupported_rows(
    tmp_path: Path,
) -> None:
    facts = (
        eu_fact("fact-tax", "eurostat.tax", "74963000000"),
        eu_fact("fact-benefit", "eurostat.benefit", "8000000000"),
        eu_fact(
            "fact-people",
            "eurostat.people",
            "500000",
            unit="count",
            source="insee.recipients",
        ),
    )
    with pytest.raises(ValueError, match="outside benchmark_sources"):
        load_euromod(tmp_path, euromod_payload(), facts)


def test_benchmark_sources_match_dotted_source_names_by_root(
    tmp_path: Path,
) -> None:
    checkpoint = load_euromod(
        tmp_path,
        euromod_payload(),
        eu_facts(source="eurostat.gov_10a_taxag"),
    )
    assert checkpoint.resolved_row_count == 3


@pytest.mark.parametrize(
    "benchmark_sources",
    [[], "eurostat", ["eurostat", "eurostat"], ["eurostat.gov_10a_taxag"], [""]],
)
def test_checkpoint_rejects_malformed_benchmark_sources(
    tmp_path: Path, benchmark_sources: object
) -> None:
    payload = euromod_payload()
    payload["benchmark_sources"] = benchmark_sources
    with pytest.raises(ValueError, match="benchmark_sources"):
        load_euromod(tmp_path, payload)


def test_survey_benchmarks_still_load_without_benchmark_sources(
    tmp_path: Path,
) -> None:
    # Checkpoints that do not name benchmark sources (the Belgium Microcosm
    # checkpoints) keep their earlier behaviour.
    payload = euromod_payload()
    del payload["benchmark_sources"]
    checkpoint = load_euromod(
        tmp_path, payload, eu_facts(provenance_class="survey_aggregate")
    )
    assert checkpoint.resolved_row_count == 3
