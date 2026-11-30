import hashlib
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from evaluation_harness.contracts import (
    AlignmentQuality,
    CalibrationExposure,
    CapabilityStatus,
    FactContract,
    MappingQuality,
    PeriodTreatment,
    PrecomputedCapabilitySpec,
    SourceType,
    TypedPeriod,
)
from evaluation_harness.cps_asec_alignments import (
    CPS_ASEC_ALIGNMENT_COMPILER,
    FNS_PERSONS_MEASURE,
)
from evaluation_harness.full_run import SourcePlan
from evaluation_harness.integration import (
    IntegrationOverview,
    _load_facts,
    load_integration_overview,
)
from evaluation_harness.mappings import MappingRegistry
from evaluation_harness.planner import EvaluationSourceManifest
from evaluation_harness.snapshot import CONSUMER_SCHEMA, SNAPSHOT_SCHEMA, SnapshotDiff
from evaluation_harness.update_review import (
    REVIEW_SCHEMA,
    build_update_review_document,
    compile_update_review,
    publish_update_review,
    review_source_update,
    select_affected_sources,
    validate_snapshot_compatibility,
    verification_gate,
)


ROOT = Path(__file__).parents[1]


def fact(
    key: str,
    semantic: str,
    *,
    value: str = "100",
    geography: str = "country",
    geography_id: str = "0100000US",
    measure: str = "irs_soi.adjusted_gross_income",
) -> FactContract:
    return FactContract(
        fact_key=key,
        semantic_fact_key=semantic,
        source="irs_soi",
        jurisdiction="US",
        period=TypedPeriod.parse("tax_year:2024"),
        geography_level=geography,
        geography_id=geography_id,
        entity="tax_unit",
        measure=measure,
        unit="usd",
        value=Decimal(value),
        dimensions={},
        universe_constraints=(),
        provenance_class="administrative",
        aggregation={"method": "sum"},
    )


def registry() -> MappingRegistry:
    return MappingRegistry.from_data(
        {
            "mapping_release": "test-mappings-v1",
            "mappings": [
                {
                    "mapping_id": "agi",
                    "chronicle_selector": {
                        "sources": ["irs_soi"],
                        "measures": ["irs_soi.adjusted_gross_income"],
                        "units": ["usd"],
                        "entities": ["tax_unit"],
                    },
                    "execution": "model",
                    "source_expression": "agi",
                    "operation": "weighted_sum",
                    "required_variables": ["agi"],
                    "mapping_quality": "exact",
                    "calibration_exposure": "external_validation",
                }
            ],
        }
    )


def source() -> EvaluationSourceManifest:
    return EvaluationSourceManifest(
        source_id="model",
        source_type=SourceType.MODEL_DATASET_PAIR,
        dataset_version="data-v1",
        model_version="model-v1",
        jurisdictions=frozenset({"US"}),
        population_period=TypedPeriod.parse("tax_year:2024"),
        policy_period=TypedPeriod.parse("tax_year:2024"),
        native_fact_periods=frozenset({"tax_year:2024"}),
        advanced_fact_periods=frozenset(),
        geographies=frozenset({"country"}),
        entities=frozenset({"tax_unit"}),
        weights={"tax_unit": "weight"},
        geography_methods={"country": "fixed_country"},
        available=True,
    )


def precomputed_spec(chronicle_fact: FactContract) -> PrecomputedCapabilitySpec:
    return PrecomputedCapabilitySpec(
        source_id="model",
        fact_key=chronicle_fact.fact_key,
        mapping_release="checkpoint-v1",
        status=CapabilityStatus.MODEL,
        mapping_id="checkpoint:" + chronicle_fact.fact_key,
        mapping_quality=MappingQuality.EXACT,
        population_period=TypedPeriod.parse("tax_year:2024"),
        policy_period=TypedPeriod.parse("tax_year:2024"),
        period_treatment=PeriodTreatment.NATIVE,
        alignment_id=None,
        alignment_quality=AlignmentQuality.NONE,
        geography_method="precomputed_national_checkpoint",
        calibration_exposure=CalibrationExposure.EXTERNAL_VALIDATION,
        score_eligible=True,
    )


def test_source_review_flags_mapping_regressions_without_reexecuting_value_only_changes() -> None:
    old_a = fact("old-a", "semantic-a")
    old_b = fact("old-b", "semantic-b")
    old_c = fact(
        "old-c",
        "semantic-c",
        measure="irs_soi.not_mapped",
    )
    new_a = replace(old_a, value=Decimal("125"))
    new_b = replace(
        old_b,
        geography_level="state",
        geography_id="0400000US06",
    )
    new_d = fact(
        "new-d",
        "semantic-d",
        measure="irs_soi.not_mapped",
    )
    plan = SourcePlan(source(), registry())

    review = review_source_update(
        (old_a, old_b, old_c),
        (new_a, new_b, new_d),
        old_plan=plan,
        new_plan=plan,
        from_snapshot="chronicle-old",
        to_snapshot="chronicle-new",
    )

    assert review.mapping_regressions == (
        {
            "semantic_fact_key": "semantic-b",
            "from_fact_key": "old-b",
            "to_fact_key": "old-b",
            "from_status": "evaluable_via_model",
            "to_status": "unsupported_geography",
            "reason_code": "geography_not_supported",
        },
    )
    assert review.value_changes_requiring_rescore == ("semantic-a",)
    assert review.newly_executable == ()
    assert review.requires_classification
    assert review.requires_rescore
    assert not review.requires_execution
    assert review.requires_publish


def test_newly_executable_fact_selects_model_execution() -> None:
    plan = SourcePlan(source(), registry())
    old = (fact("old-a", "semantic-a"),)
    new = (*old, fact("new-b", "semantic-b"))
    review = review_source_update(
        old,
        new,
        old_plan=plan,
        new_plan=plan,
        from_snapshot="chronicle-old",
        to_snapshot="chronicle-new",
    )
    assert review.newly_executable == ("semantic-b",)
    assert review.requires_execution
    assert select_affected_sources([review], action="execute") == ("model",)
    assert select_affected_sources([review], action="publish") == ("model",)


def test_precomputed_final_capabilities_participate_in_update_review() -> None:
    checkpoint_fact = fact(
        "checkpoint-fact",
        "checkpoint-semantic",
        measure="irs_soi.not_mapped",
    )
    old_plan = SourcePlan(
        source(),
        registry(),
        precomputed_capabilities=(precomputed_spec(checkpoint_fact),),
    )
    new_plan = SourcePlan(source(), registry())

    review = review_source_update(
        (checkpoint_fact,),
        (checkpoint_fact,),
        old_plan=old_plan,
        new_plan=new_plan,
        from_snapshot="chronicle-old",
        to_snapshot="chronicle-new",
    )

    assert review.old_executable_count == 1
    assert review.new_executable_count == 0
    assert review.retired_executable == ("checkpoint-semantic",)
    assert review.mapping_regressions[0]["reason_code"] == "mapping_not_found"


def test_new_precomputed_capability_requests_materialization_not_model_execution() -> None:
    checkpoint_fact = fact(
        "checkpoint-fact",
        "checkpoint-semantic",
        measure="irs_soi.not_mapped",
    )
    old_plan = SourcePlan(source(), registry())
    new_plan = SourcePlan(
        source(),
        registry(),
        precomputed_capabilities=(precomputed_spec(checkpoint_fact),),
    )

    review = review_source_update(
        (checkpoint_fact,),
        (checkpoint_fact,),
        old_plan=old_plan,
        new_plan=new_plan,
        from_snapshot="chronicle-old",
        to_snapshot="chronicle-new",
    )

    assert review.newly_executable == ("checkpoint-semantic",)
    assert review.precomputed_materialization_changes == ("checkpoint-semantic",)
    assert review.requires_precomputed_materialization
    assert not review.requires_execution
    assert review.requires_rescore
    assert select_affected_sources([review], action="materialize") == ("model",)


def test_source_version_change_is_not_hidden_by_an_unchanged_query() -> None:
    row = fact("fact-a", "semantic-a")
    old_plan = SourcePlan(source(), registry())
    new_plan = SourcePlan(
        replace(source(), dataset_version="data-v2"),
        registry(),
    )

    review = review_source_update(
        (row,),
        (row,),
        old_plan=old_plan,
        new_plan=new_plan,
        from_snapshot="chronicle-same",
        to_snapshot="chronicle-same",
    )

    assert review.source_changes_requiring_execution == ("semantic-a",)
    assert review.execution_changes == ()
    assert review.requires_classification
    assert review.requires_execution
    assert review.requires_rescore
    assert review.requires_publish


def test_scoring_change_requires_rescore_without_model_execution() -> None:
    row = fact("fact-a", "semantic-a")
    old_registry = registry()
    new_registry = replace(
        old_registry,
        mappings=(
            replace(
                old_registry.mappings[0],
                mapping_quality=MappingQuality.APPROXIMATE,
            ),
        ),
    )

    review = review_source_update(
        (row,),
        (row,),
        old_plan=SourcePlan(source(), old_registry),
        new_plan=SourcePlan(source(), new_registry),
        from_snapshot="chronicle-same",
        to_snapshot="chronicle-same",
    )

    assert review.scoring_changes_requiring_rescore == ("semantic-a",)
    assert review.execution_changes == ()
    assert not review.requires_execution
    assert review.requires_rescore
    assert review.requires_publish


def test_alignment_identity_change_is_a_rescore_not_a_materialization() -> None:
    row = replace(
        fact("fact-a", "semantic-a"),
        period=TypedPeriod.parse("tax_year:2023"),
    )
    base = replace(
        precomputed_spec(row),
        status=CapabilityStatus.PROJECTED,
        period_treatment=PeriodTreatment.ALIGNED_FACT,
        alignment_id="alignment-v1",
        alignment_quality=AlignmentQuality.VALIDATED,
    )

    review = review_source_update(
        (row,),
        (row,),
        old_plan=SourcePlan(
            source(), registry(), precomputed_capabilities=(base,)
        ),
        new_plan=SourcePlan(
            source(),
            registry(),
            precomputed_capabilities=(
                replace(base, alignment_id="alignment-v2"),
            ),
        ),
        from_snapshot="chronicle-same",
        to_snapshot="chronicle-same",
    )

    assert review.scoring_changes_requiring_rescore == ("semantic-a",)
    assert review.precomputed_materialization_changes == ()
    assert not review.requires_precomputed_materialization
    assert not review.requires_execution
    assert review.requires_rescore


def test_both_active_adapter_gates_keep_ten_directly_testable_facts() -> None:
    for integration_name in ("microcosm_policyengine_us", "taxcalc_cps"):
        integration = ROOT / "integrations" / integration_name
        overview = load_integration_overview(integration / "overview.yaml")
        plan = SourcePlan(
            overview.source,
            MappingRegistry.from_yaml(integration / "mappings.yaml"),
        )
        gate = verification_gate(
            overview,
            overview.verification_facts,
            plan=plan,
            snapshot_id=overview.chronicle_snapshot_id,
        )
        assert gate.expected_count == 10
        assert gate.matched_count == 10
        assert gate.testable_count == 10
        assert gate.failures == ()
        assert gate.passed


def test_verification_gate_rejects_a_ten_na_completion() -> None:
    integration = ROOT / "integrations" / "taxcalc_cps"
    overview = load_integration_overview(integration / "overview.yaml")
    plan = SourcePlan(
        overview.source,
        MappingRegistry.from_yaml(integration / "mappings.yaml"),
    )
    unsupported = tuple(
        replace(
            item,
            geography_level="congressional_district",
            geography_id="5001700US0601",
        )
        for item in overview.verification_facts
    )
    gate = verification_gate(
        overview,
        unsupported,
        plan=plan,
        snapshot_id="chronicle-new",
    )
    assert gate.matched_count == 10
    assert gate.testable_count == 0
    assert len(gate.failures) == 10
    assert not gate.passed


def test_verification_gate_asks_score_eligibility_only_of_exact_mappings() -> None:
    facts = tuple(fact(f"fact-{index}", f"semantic-{index}") for index in range(10))
    overview = IntegrationOverview(
        integration_id="model",
        chronicle_snapshot_id="chronicle-old",
        source=source(),
        verification_facts=facts,
        alignment_policy={"compiler": CPS_ASEC_ALIGNMENT_COMPILER},
        overview_path=ROOT / "overview.yaml",
    )
    other_integration = replace(overview, alignment_policy={})
    exact = registry()
    approximate = replace(
        exact,
        mappings=(replace(exact.mappings[0], mapping_quality=MappingQuality.APPROXIMATE),),
    )
    exact_unscored = replace(
        exact,
        mappings=(
            replace(
                exact.mappings[0],
                unscored_fact_keys=frozenset(item.fact_key for item in facts),
            ),
        ),
    )

    def gate(mappings: MappingRegistry, review_overview: IntegrationOverview = overview):
        return verification_gate(
            review_overview,
            facts,
            plan=SourcePlan(source(), mappings),
            snapshot_id="chronicle-new",
        )

    assert gate(exact).passed
    assert gate(exact, other_integration).passed
    # An approximately mapped fact executes and is shown with its error, but
    # is never scored: it is testable without score eligibility.
    approximate_gate = gate(approximate)
    assert approximate_gate.testable_count == 10
    assert approximate_gate.failures == ()
    assert approximate_gate.passed
    # Only the Raw CPS ASEC source verifies against approximate mappings; for
    # any other integration an approximately mapped verification fact blocks.
    other_gate = gate(approximate, other_integration)
    assert other_gate.testable_count == 0
    assert len(other_gate.failures) == 10
    assert not other_gate.passed
    # An exactly mapped fact that is not score-eligible still fails.
    unscored_gate = gate(exact_unscored)
    assert unscored_gate.testable_count == 0
    assert len(unscored_gate.failures) == 10
    assert not unscored_gate.passed


def write_snapshot(path: Path, *, consumer_schema: str = CONSUMER_SCHEMA) -> Path:
    path.mkdir()
    row = fact("fact-a", "semantic-a")
    facts = row.to_json() + "\n"
    (path / "facts.jsonl").write_text(facts)
    (path / "snapshot_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": SNAPSHOT_SCHEMA,
                "snapshot_id": "chronicle-test",
                "consumer_schema_version": consumer_schema,
                "fact_count": 1,
                "normalized_facts_sha256": hashlib.sha256(facts.encode()).hexdigest(),
            }
        )
    )
    return path


def test_snapshot_compatibility_checks_schema_hash_count_and_consumer_contract(
    tmp_path: Path,
) -> None:
    compatible = validate_snapshot_compatibility(write_snapshot(tmp_path / "ok"))
    assert compatible["snapshot_id"] == "chronicle-test"
    assert compatible["fact_count"] == 1

    with pytest.raises(ValueError, match="consumer schema"):
        validate_snapshot_compatibility(
            write_snapshot(tmp_path / "bad", consumer_schema="ledger.consumer_fact.v2")
        )


def test_update_review_publication_is_immutable_and_content_addressed(
    tmp_path: Path,
) -> None:
    plan = SourcePlan(source(), registry())
    old = (fact("old-a", "semantic-a"),)
    new = (replace(old[0], value=Decimal("125")),)
    source_review = review_source_update(
        old,
        new,
        old_plan=plan,
        new_plan=plan,
        from_snapshot="chronicle-old",
        to_snapshot="chronicle-new",
    )
    diff = SnapshotDiff(
        from_snapshot="chronicle-old",
        to_snapshot="chronicle-new",
        added=(),
        removed=(),
        changed_values=("old-a",),
        changed_definitions=(),
        key_churn=(),
    )
    document = build_update_review_document(
        diff,
        [source_review],
        [],
    )
    assert document["schema_version"] == REVIEW_SCHEMA
    assert document["affected_sources"]["rescore"] == ["model"]
    output = tmp_path / "review"
    manifest = publish_update_review(document, output)
    assert manifest["review_id"].startswith("chronicle-review-")
    assert (output / "review.json").exists()
    assert (output / "review_manifest.json").exists()
    with pytest.raises(FileExistsError):
        publish_update_review(document, output)


CPS_ASEC_INTEGRATION = ROOT / "integrations" / "census_cps_asec_2026"


def write_fact_snapshot(path: Path, snapshot_id: str, facts) -> Path:
    path.mkdir()
    payload = "".join(row.to_json() + "\n" for row in facts)
    (path / "facts.jsonl").write_text(payload)
    (path / "snapshot_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": SNAPSHOT_SCHEMA,
                "snapshot_id": snapshot_id,
                "consumer_schema_version": CONSUMER_SCHEMA,
                "fact_count": len(facts),
                "normalized_facts_sha256": hashlib.sha256(payload.encode()).hexdigest(),
            }
        )
    )
    return path


def cps_asec_snap_facts(
    *, drop_persons: tuple[str, str] | None = None
) -> tuple[FactContract, ...]:
    """The fixture's 624 FNS benefit facts and persons facts in their shape.

    ``drop_persons`` is a (geography_id, month) whose persons fact is left out.
    Provenance fields are dropped to keep the snapshots small.
    """

    benefits = tuple(
        replace(fact, lineage={}, source_metadata={}, observed_measure={}, label=None)
        for fact in _load_facts(CPS_ASEC_INTEGRATION / "fns_monthly_fixture" / "facts.jsonl")
    )
    persons = tuple(
        replace(
            fact,
            fact_key=f"{fact.fact_key}:persons",
            semantic_fact_key=f"{fact.semantic_fact_key}:persons",
            measure=FNS_PERSONS_MEASURE,
            entity="person",
            unit="count",
            value=Decimal(1000),
        )
        for fact in benefits
        if (fact.geography_id, fact.period.value) != drop_persons
    )
    return (*benefits, *persons)


def test_cps_asec_review_refuses_a_candidate_the_full_run_would_refuse(
    tmp_path: Path,
) -> None:
    pin = load_integration_overview(
        CPS_ASEC_INTEGRATION / "overview.yaml"
    ).chronicle_snapshot_id
    # Texas's July 2025 persons fact is missing: the run's SNAP anchor gate
    # refuses these facts, though all ten verification facts are present.
    incomplete = cps_asec_snap_facts(drop_persons=("0400000US48", "2025-07"))
    baseline = write_fact_snapshot(tmp_path / "baseline", pin, incomplete)

    # As the pinned baseline, the incomplete snapshot is accepted.
    complete = write_fact_snapshot(
        tmp_path / "complete", "chronicle-complete", cps_asec_snap_facts()
    )
    document = compile_update_review(baseline, complete, [CPS_ASEC_INTEGRATION])
    assert document["verification_gates"][0]["passed"]
    assert document["ready_for_evaluation"]

    # As the candidate, the same facts are refused, as the full run refuses them.
    candidate = write_fact_snapshot(tmp_path / "candidate", "chronicle-candidate", incomplete)
    with pytest.raises(
        ValueError,
        match=r"monthly_participating_persons: 2 of 52 geographies have none: "
        r"0100000US \(0 scoreable of 1 facts\), 0400000US48 \(0 scoreable of 1 facts\)",
    ):
        compile_update_review(baseline, candidate, [CPS_ASEC_INTEGRATION])


def pep_population_fact(key: str, *age_bounds: dict) -> FactContract:
    """A calendar-2025 national PEP resident population fact with age bounds."""

    return FactContract(
        fact_key=key,
        semantic_fact_key=key,
        source="census_pep",
        jurisdiction="US",
        period=TypedPeriod.parse("calendar_year:2025"),
        geography_level="country",
        geography_id="0100000US",
        entity="person",
        measure="census_pep.resident_population",
        unit="count",
        value=Decimal("6000000"),
        dimensions={},
        universe_constraints=({"domain": "resident_population"}, *age_bounds),
        provenance_class="census",
        aggregation={"method": "sum"},
    )


def age_at_least(value: int) -> dict:
    return {"operator": ">=", "role": "filter", "unit": "years", "value": value, "variable": "age"}


def test_cps_asec_review_refuses_a_candidate_with_an_age_bound_the_run_rejects(
    tmp_path: Path,
) -> None:
    pin = load_integration_overview(
        CPS_ASEC_INTEGRATION / "overview.yaml"
    ).chronicle_snapshot_id
    snap = cps_asec_snap_facts()
    baseline = write_fact_snapshot(tmp_path / "baseline", pin, snap)

    # Age 85 and over is a whole A_AGE code: the candidate passes.
    whole = write_fact_snapshot(
        tmp_path / "whole",
        "chronicle-whole",
        (*snap, pep_population_fact("pep-85-plus", age_at_least(85))),
    )
    document = compile_update_review(baseline, whole, [CPS_ASEC_INTEGRATION])
    assert document["verification_gates"][0]["passed"]
    assert document["ready_for_evaluation"]

    # Age 82 and over splits the 80-84 code. The executor would raise on the
    # query, so the review refuses the candidate when it builds the plan
    # instead of reporting it ready.
    split = write_fact_snapshot(
        tmp_path / "split",
        "chronicle-split",
        (*snap, pep_population_fact("pep-82-plus", age_at_least(82))),
    )
    with pytest.raises(
        ValueError, match=r"pep-82-plus: .*splits top-coded A_AGE code 80"
    ):
        compile_update_review(baseline, split, [CPS_ASEC_INTEGRATION])
