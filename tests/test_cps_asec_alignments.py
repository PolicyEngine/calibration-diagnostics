from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from evaluation_harness.contracts import (
    AlignmentQuality,
    CapabilityStatus,
    FactContract,
    PeriodTreatment,
    SourceType,
    TypedPeriod,
)
from evaluation_harness.cps_asec_alignments import (
    CPS_ASEC_ALIGNMENT_COMPILER,
    FIFTY_STATES_DC_GEOGRAPHY_IDS,
    FNS_BENEFITS_MEASURE,
    FNS_HOUSEHOLDS_MEASURE,
    FNS_PERSONS_MEASURE,
    NATIONAL_GEOGRAPHY_ID,
    UnadjustedPeriodRule,
    compile_fns_monthly_calendar_year,
    compile_unadjusted_period_alignments,
    cps_asec_source_plan,
    unadjusted_period_rules,
)
from evaluation_harness.execution import EvaluationResult
from evaluation_harness.full_run import (
    SourcePlan,
    build_full_capability_matrix,
    build_scored_results,
)
from evaluation_harness.integration import IntegrationOverview, load_integration_overview
from evaluation_harness.mappings import MappingRegistry
from evaluation_harness.planner import CapabilityPlanner, EvaluationSourceManifest
from evaluation_harness.update_review import (
    _plan_for_facts,
    review_source_update,
    verification_gate,
)


ROOT = Path(__file__).parents[1]
SOURCE_ID = "census_cps_asec_2026"
YEAR = 2025
MONTHS = tuple(f"2025-{month:02d}" for month in range(1, 13))
GUAM = "0400000US66"
VIRGIN_ISLANDS = "0400000US78"
ENTITIES = {
    FNS_BENEFITS_MEASURE: ("government", "usd"),
    FNS_PERSONS_MEASURE: ("person", "count"),
    FNS_HOUSEHOLDS_MEASURE: ("household", "count"),
}


def snap_fact(
    measure: str,
    geography_id: str,
    month: str,
    value: Decimal | str,
    *,
    unit: str | None = None,
    dimensions: dict | None = None,
) -> FactContract:
    entity, default_unit = ENTITIES[measure]
    return FactContract(
        fact_key=f"fact:{measure}:{geography_id}:{month}",
        source="usda_snap",
        jurisdiction="US",
        period=TypedPeriod(kind="month", value=month),
        geography_level="country" if geography_id == NATIONAL_GEOGRAPHY_ID else "state",
        geography_id=geography_id,
        entity=entity,
        measure=measure,
        unit=unit or default_unit,
        value=Decimal(value),
        dimensions=dict(dimensions or {}),
        universe_constraints=(
            {"domain": "supplemental_nutrition_assistance_program"},
        ),
        provenance_class="administrative",
        aggregation={"method": "sum"},
    )


def other_fact(
    key: str,
    source: str,
    measure: str,
    period: str,
    value: str = "1000",
    *,
    entity: str = "person",
    geography_id: str = NATIONAL_GEOGRAPHY_ID,
) -> FactContract:
    return FactContract(
        fact_key=key,
        source=source,
        jurisdiction="US",
        period=TypedPeriod.parse(period),
        geography_level="country" if geography_id == NATIONAL_GEOGRAPHY_ID else "state",
        geography_id=geography_id,
        entity=entity,
        measure=measure,
        unit="count",
        value=Decimal(value),
        dimensions={},
        universe_constraints=(),
        provenance_class="administrative",
    )


def benefit_value(state_index: int, month_index: int) -> Decimal:
    return Decimal(f"{100000 + 1000 * state_index + month_index}.25")


def territory_value(month_index: int) -> Decimal:
    return Decimal(f"{500 + month_index}.50")


def state_benefits(
    states: tuple[str, ...] = FIFTY_STATES_DC_GEOGRAPHY_IDS,
    months: tuple[str, ...] = MONTHS,
) -> list[FactContract]:
    return [
        snap_fact(
            FNS_BENEFITS_MEASURE,
            geography_id,
            month,
            benefit_value(FIFTY_STATES_DC_GEOGRAPHY_IDS.index(geography_id), m),
        )
        for geography_id in states
        for m, month in enumerate(MONTHS, start=1)
        if month in months
    ]


def territory_benefits() -> list[FactContract]:
    return [
        snap_fact(FNS_BENEFITS_MEASURE, territory, month, territory_value(m))
        for territory in (GUAM, VIRGIN_ISLANDS)
        for m, month in enumerate(MONTHS, start=1)
    ]


def us_summary_benefits() -> list[FactContract]:
    return [
        snap_fact(
            FNS_BENEFITS_MEASURE,
            NATIONAL_GEOGRAPHY_ID,
            month,
            sum(
                (benefit_value(index, m) for index in range(51)),
                Decimal(0),
            )
            + 2 * territory_value(m),
        )
        for m, month in enumerate(MONTHS, start=1)
    ]


def full_benefits() -> list[FactContract]:
    return [*state_benefits(), *territory_benefits(), *us_summary_benefits()]


def expected_states_total() -> Decimal:
    return sum(
        (
            benefit_value(index, m)
            for index in range(51)
            for m in range(1, 13)
        ),
        Decimal(0),
    )


def by_fact_key(rows):
    return {row.source_fact_key: row for row in rows}


def declarations_by_fact_key(rows):
    return {row.fact_key: row for row in rows}


# --------------------------------------------------------------------------
# FNS monthly -> calendar year
# --------------------------------------------------------------------------


def test_complete_state_groups_sum_benefits_and_average_counts() -> None:
    alabama = FIFTY_STATES_DC_GEOGRAPHY_IDS[0]
    facts = [
        *state_benefits(states=(alabama,)),
        *(
            snap_fact(FNS_PERSONS_MEASURE, alabama, month, str(1000 + index))
            for index, month in enumerate(MONTHS)
        ),
    ]
    result = compile_fns_monthly_calendar_year(
        facts, source_id=SOURCE_ID, year=YEAR
    )

    assert len(result.aligned_facts) == 24
    aligned = by_fact_key(result.aligned_facts)
    benefits = aligned[f"fact:{FNS_BENEFITS_MEASURE}:{alabama}:2025-01"]
    # 12 * 100000 + (1 + ... + 12) + 12 * 0.25
    assert benefits.aligned_value == Decimal("1200081.00")
    assert benefits.observed_value == Decimal("100001.25")
    assert benefits.observed_period == TypedPeriod.parse("month:2025-01")
    assert benefits.target_period == TypedPeriod.parse("calendar_year:2025")
    assert benefits.method_quality is AlignmentQuality.VALIDATED
    assert benefits.metadata["benchmark_basis"] == (
        "fns_state_months_calendar_year_sum"
    )
    assert benefits.metadata["input_fact_keys"] == [
        f"fact:{FNS_BENEFITS_MEASURE}:{alabama}:{month}" for month in MONTHS
    ]
    assert benefits.metadata["calendar_year_total"] == "1200081.00"

    persons = aligned[f"fact:{FNS_PERSONS_MEASURE}:{alabama}:2025-06"]
    # (1000 + ... + 1011) / 12
    assert persons.aligned_value == Decimal("1005.5")
    assert persons.metadata["benchmark_basis"] == (
        "fns_state_months_calendar_year_mean"
    )
    assert persons.metadata["calendar_year_total"] == "12066"
    assert {row.status for row in result.aligned_groups} == {"aligned"}
    assert len(result.aligned_groups) == 2
    assert all(not row.semantic for row in result.declarations)
    assert all(
        row.quality is AlignmentQuality.VALIDATED for row in result.declarations
    )

    declarations, aligned_facts = result
    assert declarations == result.declarations
    assert aligned_facts == result.aligned_facts


def test_non_terminating_mean_keeps_the_exact_total() -> None:
    alabama = FIFTY_STATES_DC_GEOGRAPHY_IDS[0]
    facts = [
        snap_fact(
            FNS_HOUSEHOLDS_MEASURE,
            alabama,
            month,
            "1001" if month == "2025-01" else "1000",
        )
        for month in MONTHS
    ]
    result = compile_fns_monthly_calendar_year(
        facts, source_id=SOURCE_ID, year=YEAR
    )
    row = result.aligned_facts[0]
    assert row.aligned_value == Decimal("1000.083333333333")
    assert row.metadata["calendar_year_total"] == "12001"


def test_incomplete_and_absent_groups_are_skipped_and_reported() -> None:
    alabama, alaska = FIFTY_STATES_DC_GEOGRAPHY_IDS[:2]
    facts = [
        *state_benefits(states=(alabama,)),
        *state_benefits(states=(alaska,), months=MONTHS[:11]),
        snap_fact(FNS_BENEFITS_MEASURE, alabama, "2024-12", "99"),
        *(
            snap_fact(FNS_PERSONS_MEASURE, alabama, month, "10")
            for month in MONTHS[:3]
        ),
    ]
    result = compile_fns_monthly_calendar_year(
        facts, source_id=SOURCE_ID, year=YEAR
    )

    aligned_keys = {row.source_fact_key for row in result.aligned_facts}
    assert aligned_keys == {
        f"fact:{FNS_BENEFITS_MEASURE}:{alabama}:{month}" for month in MONTHS
    }
    statuses = {
        (row.measure, row.geography_id): row for row in result.diagnostics
    }
    incomplete = statuses[(FNS_BENEFITS_MEASURE, alaska)]
    assert incomplete.status == "incomplete"
    assert incomplete.months_missing == ("2025-12",)
    persons = statuses[(FNS_PERSONS_MEASURE, alabama)]
    assert persons.status == "incomplete"
    assert persons.months_present == MONTHS[:3]
    absent = statuses[(FNS_HOUSEHOLDS_MEASURE, alabama)]
    assert absent.status == "absent"
    assert absent.months_present == ()
    national = statuses[(FNS_BENEFITS_MEASURE, NATIONAL_GEOGRAPHY_ID)]
    assert national.status == "absent"
    # Every expected group is reported: 3 measures x (51 states + nation).
    assert len(result.diagnostics) == 3 * 52
    summary = result.to_dict()
    assert summary["group_statuses"] == {
        "absent": 3 * 52 - 3,
        "aligned": 1,
        "incomplete": 2,
    }


def test_snapshot_without_fns_monthly_facts_compiles_nothing_without_raising() -> None:
    result = compile_fns_monthly_calendar_year(
        [other_fact("irs", "irs_soi", "irs_soi.returns", "tax_year:2024")],
        source_id=SOURCE_ID,
        year=YEAR,
    )
    assert result.declarations == ()
    assert result.aligned_facts == ()
    assert result.aligned_groups == ()


def test_duplicate_month_raises() -> None:
    alabama = FIFTY_STATES_DC_GEOGRAPHY_IDS[0]
    facts = state_benefits(states=(alabama,))
    facts.append(replace(facts[0], fact_key="fact:revised-january"))
    with pytest.raises(ValueError, match="two facts for 0400000US01 2025-01"):
        compile_fns_monthly_calendar_year(facts, source_id=SOURCE_ID, year=YEAR)


def test_wrong_or_mixed_unit_raises() -> None:
    alabama = FIFTY_STATES_DC_GEOGRAPHY_IDS[0]
    facts = state_benefits(states=(alabama,))
    facts[5] = replace(facts[5], unit="count")
    with pytest.raises(ValueError, match="has unit 'count'"):
        compile_fns_monthly_calendar_year(facts, source_id=SOURCE_ID, year=YEAR)


def test_non_finite_value_raises() -> None:
    alabama = FIFTY_STATES_DC_GEOGRAPHY_IDS[0]
    facts = state_benefits(states=(alabama,))
    facts[3] = replace(facts[3], value=Decimal("NaN"))
    with pytest.raises(ValueError, match="non-finite"):
        compile_fns_monthly_calendar_year(facts, source_id=SOURCE_ID, year=YEAR)


def test_mixed_entities_in_one_group_raise() -> None:
    alabama = FIFTY_STATES_DC_GEOGRAPHY_IDS[0]
    facts = state_benefits(states=(alabama,))
    facts[7] = replace(facts[7], entity="household")
    with pytest.raises(ValueError, match="mix entities"):
        compile_fns_monthly_calendar_year(facts, source_id=SOURCE_ID, year=YEAR)


def test_dimensioned_slices_are_excluded_not_grouped() -> None:
    alabama = FIFTY_STATES_DC_GEOGRAPHY_IDS[0]
    facts = state_benefits(states=(alabama,))
    sliced = replace(
        facts[0],
        fact_key="fact:sliced",
        dimensions={"usda_snap.household_type": "elderly"},
    )
    result = compile_fns_monthly_calendar_year(
        [*facts, sliced], source_id=SOURCE_ID, year=YEAR
    )
    assert len(result.aligned_facts) == 12
    assert result.excluded_fact_keys == ("fact:sliced",)


def test_national_benchmark_is_the_51_states_with_territory_difference() -> None:
    result = compile_fns_monthly_calendar_year(
        full_benefits(), source_id=SOURCE_ID, year=YEAR
    )
    aligned = by_fact_key(result.aligned_facts)
    states_total = expected_states_total()
    territory_total = 2 * sum(
        (territory_value(m) for m in range(1, 13)), Decimal(0)
    )

    national = aligned[
        f"fact:{FNS_BENEFITS_MEASURE}:{NATIONAL_GEOGRAPHY_ID}:2025-01"
    ]
    assert national.aligned_value == states_total
    assert national.metadata["benchmark_basis"] == (
        "fns_50_states_dc_months_calendar_year_sum"
    )
    assert Decimal(national.metadata["us_summary_calendar_year_value"]) == (
        states_total + territory_total
    )
    assert Decimal(national.metadata["territory_difference"]) == territory_total
    assert len(national.metadata["benchmark_state_group_anchor_alignment_ids"]) == 51
    assert national.metadata["input_fact_keys"] == [
        f"fact:{FNS_BENEFITS_MEASURE}:{NATIONAL_GEOGRAPHY_ID}:{month}"
        for month in MONTHS
    ]

    state_anchors = [
        aligned[f"fact:{FNS_BENEFITS_MEASURE}:{geography_id}:2025-01"]
        for geography_id in FIFTY_STATES_DC_GEOGRAPHY_IDS
    ]
    assert sum(
        (row.aligned_value for row in state_anchors), Decimal(0)
    ) == national.aligned_value

    # The territories are reported, never aligned.
    for territory in (GUAM, VIRGIN_ISLANDS):
        assert not any(territory in key for key in aligned)
    outside = [
        row for row in result.diagnostics if row.status == "outside_fifty_states_dc"
    ]
    assert {row.geography_id for row in outside} == {GUAM, VIRGIN_ISLANDS}
    assert len(result.aligned_facts) == 52 * 12


def test_national_mean_uses_the_same_arithmetic_over_states() -> None:
    facts = [
        snap_fact(FNS_PERSONS_MEASURE, geography_id, month, "100")
        for geography_id in FIFTY_STATES_DC_GEOGRAPHY_IDS
        for month in MONTHS
    ]
    facts.extend(
        snap_fact(FNS_PERSONS_MEASURE, NATIONAL_GEOGRAPHY_ID, month, "5130")
        for month in MONTHS
    )
    result = compile_fns_monthly_calendar_year(
        facts, source_id=SOURCE_ID, year=YEAR
    )
    national = by_fact_key(result.aligned_facts)[
        f"fact:{FNS_PERSONS_MEASURE}:{NATIONAL_GEOGRAPHY_ID}:2025-07"
    ]
    assert national.aligned_value == Decimal("5100")
    assert national.metadata["benchmark_basis"] == (
        "fns_50_states_dc_months_calendar_year_mean"
    )
    assert national.metadata["us_summary_calendar_year_value"] == "5130"
    assert national.metadata["territory_difference"] == "30"


def test_fifty_complete_states_give_no_national_alignment() -> None:
    wyoming = FIFTY_STATES_DC_GEOGRAPHY_IDS[-1]
    facts = [
        *state_benefits(states=FIFTY_STATES_DC_GEOGRAPHY_IDS[:-1]),
        *state_benefits(states=(wyoming,), months=MONTHS[:-1]),
        *us_summary_benefits(),
    ]
    result = compile_fns_monthly_calendar_year(
        facts, source_id=SOURCE_ID, year=YEAR
    )
    assert not any(
        row.source_fact_key.startswith(
            f"fact:{FNS_BENEFITS_MEASURE}:{NATIONAL_GEOGRAPHY_ID}:"
        )
        for row in result.aligned_facts
    )
    assert len(result.aligned_facts) == 50 * 12
    national = next(
        row
        for row in result.diagnostics
        if row.measure == FNS_BENEFITS_MEASURE
        and row.geography_id == NATIONAL_GEOGRAPHY_ID
    )
    assert national.status == "state_groups_incomplete"
    assert wyoming in (national.detail or "")


def test_only_the_january_anchor_is_score_eligible_and_ids_are_unique() -> None:
    result = compile_fns_monthly_calendar_year(
        full_benefits(), source_id=SOURCE_ID, year=YEAR
    )
    eligible = [row for row in result.declarations if row.score_eligible]
    assert len(eligible) == 52
    assert {row.source_period for row in eligible} == {
        TypedPeriod.parse("month:2025-01")
    }
    ids = [row.alignment_id for row in result.declarations]
    assert len(ids) == len(set(ids))
    assert all(alignment_id.startswith(SOURCE_ID + ":") for alignment_id in ids)
    assert ids == [row.alignment_id for row in result.aligned_facts]

    declarations = declarations_by_fact_key(result.declarations)
    for row in result.aligned_facts:
        anchor_key = row.metadata["input_fact_keys"][0]
        assert row.metadata["group_anchor_alignment_id"] == (
            declarations[anchor_key].alignment_id
        )
        assert row.metadata["independent_group_score"] is (
            row.source_fact_key == anchor_key
        )
        assert declarations[row.source_fact_key].score_eligible is (
            row.source_fact_key == anchor_key
        )


# --------------------------------------------------------------------------
# Planner and scoring with a toy aggregate source
# --------------------------------------------------------------------------


def source() -> EvaluationSourceManifest:
    return EvaluationSourceManifest(
        source_id=SOURCE_ID,
        source_type=SourceType.AGGREGATE_DATASET,
        dataset_version="census-cps-asec-2026-public-use-csv@test",
        model_version=None,
        jurisdictions=frozenset({"US"}),
        population_period=TypedPeriod.parse("calendar_year:2025"),
        policy_period=None,
        native_fact_periods=frozenset({"calendar_year:2025"}),
        advanced_fact_periods=frozenset(),
        geographies=frozenset({"country", "state"}),
        entities=frozenset({"person", "household"}),
        weights={"person": "MARSUPWT", "household": "HSUP_WGT"},
        geography_methods={
            "country": "asec_state_or_country",
            "state": "asec_state_or_country",
        },
        available=True,
        geography_id_prefixes={
            "country": ("0100000US",),
            "state": FIFTY_STATES_DC_GEOGRAPHY_IDS,
        },
    )


def mappings() -> MappingRegistry:
    snap = {
        "execution": "direct",
        "operation": "weighted_sum",
        "execution_entity": "household",
        "mapping_quality": "exact",
        "supported_constraint_domains": [
            "supplemental_nutrition_assistance_program"
        ],
        "calibration_exposure": "external_validation",
    }
    return MappingRegistry.from_data(
        {
            "mapping_release": "cps-asec-alignment-test-v1",
            "mappings": [
                {
                    **snap,
                    "mapping_id": "snap-benefits",
                    "chronicle_selector": {
                        "sources": ["usda_snap"],
                        "measures": [FNS_BENEFITS_MEASURE],
                        "units": ["usd"],
                        "entities": ["government"],
                    },
                    "source_expression": "HFDVAL",
                },
                {
                    **snap,
                    "mapping_id": "snap-persons",
                    "chronicle_selector": {
                        "sources": ["usda_snap"],
                        "measures": [FNS_PERSONS_MEASURE],
                        "units": ["count"],
                        "entities": ["person"],
                    },
                    "source_expression": "SNAP_PERSON_MONTHS",
                },
                {
                    "mapping_id": "medicaid-total",
                    "chronicle_selector": {
                        "sources": ["cms_medicaid"],
                        "measures": ["cms_medicaid.total_medicaid_enrollment"],
                        "units": ["count"],
                        "entities": ["person"],
                    },
                    "execution": "direct",
                    "source_expression": "NOW_CAID_YES",
                    "operation": "weighted_sum",
                    "mapping_quality": "approximate",
                    "calibration_exposure": "external_validation",
                },
            ],
        }
    )


def overview(verification_facts: tuple[FactContract, ...] = ()) -> IntegrationOverview:
    return IntegrationOverview(
        integration_id=SOURCE_ID,
        chronicle_snapshot_id="chronicle-baseline",
        source=source(),
        verification_facts=verification_facts,
        alignment_policy={
            "compiler": CPS_ASEC_ALIGNMENT_COMPILER,
            "income_year": YEAR,
        },
        overview_path=ROOT / "integrations" / SOURCE_ID / "overview.yaml",
    )


def test_planner_projects_monthly_facts_and_scores_only_the_anchor() -> None:
    alabama = FIFTY_STATES_DC_GEOGRAPHY_IDS[0]
    facts = [
        *state_benefits(states=(alabama,)),
        *(
            snap_fact(FNS_HOUSEHOLDS_MEASURE, alabama, month, "500")
            for month in MONTHS
        ),
        snap_fact(FNS_BENEFITS_MEASURE, alabama, "2024-12", "1"),
    ]
    result = compile_fns_monthly_calendar_year(
        facts, source_id=SOURCE_ID, year=YEAR
    )
    planner = CapabilityPlanner(mappings(), alignments=result.declarations)
    capabilities = {
        fact.fact_key: planner.classify(fact, source()) for fact in facts
    }

    for month in MONTHS:
        capability = capabilities[f"fact:{FNS_BENEFITS_MEASURE}:{alabama}:{month}"]
        assert capability.status is CapabilityStatus.PROJECTED
        assert capability.period_treatment is PeriodTreatment.ALIGNED_FACT
        assert capability.alignment_quality is AlignmentQuality.VALIDATED
        assert capability.entity == "household"
        assert capability.query is not None
        assert capability.score_eligible is (month == "2025-01")

    # Households are aligned, so they are uncovered for the concept, not the period.
    households = capabilities[f"fact:{FNS_HOUSEHOLDS_MEASURE}:{alabama}:2025-01"]
    assert households.reason_code == "mapping_not_found"
    outside_year = capabilities[f"fact:{FNS_BENEFITS_MEASURE}:{alabama}:2024-12"]
    assert outside_year.reason_code == "period_not_supported"


def test_scored_results_use_the_aligned_calendar_year_benchmark() -> None:
    facts = tuple(full_benefits())
    plan, aligned_facts = cps_asec_source_plan(overview(), mappings(), facts)
    capabilities = build_full_capability_matrix(facts, (plan,), snapshot_id="s")
    executable = [row for row in capabilities if row.query is not None]
    assert len(executable) == 52 * 12
    results = [
        EvaluationResult.from_capability(
            row,
            estimate=Decimal("42007171436.06"),
            dataset_version=plan.source.dataset_version,
            model_version=None,
            standard_error=Decimal("1"),
            margin_of_error_90=Decimal("1.645"),
        )
        for row in executable
    ]
    scored = {
        row.fact_key: row
        for row in build_scored_results(facts, capabilities, results, aligned_facts)
    }
    national = scored[f"fact:{FNS_BENEFITS_MEASURE}:{NATIONAL_GEOGRAPHY_ID}:2025-01"]
    assert national.benchmark_value == expected_states_total()
    assert national.benchmark_period == TypedPeriod.parse("calendar_year:2025")
    assert national.observed_period == TypedPeriod.parse("month:2025-01")
    assert national.benchmark_basis == "fns_50_states_dc_months_calendar_year_sum"
    assert national.score_eligible
    assert sum(row.score_eligible for row in scored.values()) == 52
    february = scored[f"fact:{FNS_BENEFITS_MEASURE}:{NATIONAL_GEOGRAPHY_ID}:2025-02"]
    assert february.benchmark_value == national.benchmark_value
    assert not february.score_eligible
    # Territory rows are refused by the reviewed geography prefixes.
    guam = next(row for row in capabilities if row.fact_key.endswith(f"{GUAM}:2025-01"))
    assert guam.reason_code == "geography_vintage_not_supported"


# --------------------------------------------------------------------------
# Unadjusted period comparisons
# --------------------------------------------------------------------------


def unadjusted_facts() -> list[FactContract]:
    return [
        other_fact(
            "cms-dec-2025",
            "cms_medicaid",
            "cms_medicaid.total_medicaid_enrollment",
            "month:2025-12",
            "70000000",
        ),
        other_fact(
            "cms-dec-2025-child",
            "cms_medicaid",
            "cms_medicaid.medicaid_chip_child_enrollment",
            "month:2025-12",
            geography_id="0400000US06",
        ),
        other_fact(
            "cms-dec-2024",
            "cms_medicaid",
            "cms_medicaid.total_medicaid_enrollment",
            "month:2024-12",
        ),
        other_fact(
            "ssi-dec-2025",
            "ssa",
            "ssa.ssi_federal_payment_recipient_count",
            "month:2025-12",
            "7400000",
        ),
        other_fact(
            "ssi-cy-2024",
            "ssa",
            "ssa.ssi_federal_payment_recipient_count",
            "calendar_year:2024",
        ),
        other_fact(
            "tanf-fy-2025",
            "hhs_acf_tanf",
            "hhs_acf_tanf.average_monthly_tanf_total_families",
            "fiscal_year:2025",
            "800000",
            entity="family",
        ),
        other_fact(
            "tanf-fy-2024",
            "hhs_acf_tanf",
            "hhs_acf_tanf.average_monthly_tanf_total_families",
            "fiscal_year:2024",
            entity="family",
        ),
        other_fact(
            "tanf-financial-fy-2025",
            "hhs_acf_tanf",
            "hhs_acf_tanf.basic_assistance_expenditures",
            "fiscal_year:2025",
        ),
    ]


def test_unadjusted_rules_keep_the_value_and_change_only_the_period() -> None:
    result = compile_unadjusted_period_alignments(
        unadjusted_facts(),
        source_id=SOURCE_ID,
        rules=unadjusted_period_rules(YEAR),
    )
    aligned = by_fact_key(result.aligned_facts)
    assert set(aligned) == {
        "cms-dec-2025",
        "cms-dec-2025-child",
        "ssi-dec-2025",
        "tanf-fy-2025",
    }
    expected = {
        "cms-dec-2025": (
            "month:2026-03",
            "cms_december_2025_enrollment_vs_asec_interview_coverage_unadjusted",
        ),
        "ssi-dec-2025": (
            "calendar_year:2025",
            "ssa_december_2025_recipients_vs_asec_any_receipt_in_2025_unadjusted",
        ),
        "tanf-fy-2025": (
            "calendar_year:2025",
            "acf_fy2025_average_monthly_vs_calendar_2025_unadjusted",
        ),
    }
    for key, (target, basis) in expected.items():
        row = aligned[key]
        assert row.target_period == TypedPeriod.parse(target)
        assert row.aligned_value == row.observed_value
        assert row.method_quality is AlignmentQuality.APPROXIMATE
        assert row.metadata["benchmark_basis"] == basis
    assert all(not row.score_eligible for row in result.declarations)
    assert all(
        row.quality is AlignmentQuality.APPROXIMATE for row in result.declarations
    )
    ids = [row.alignment_id for row in result.declarations]
    assert len(ids) == len(set(ids))
    assert all(alignment_id.startswith(SOURCE_ID + ":") for alignment_id in ids)
    assert {row.rule_id: row.aligned_fact_count for row in result.diagnostics} == {
        "cms_medicaid_december_enrollment": 2,
        "ssa_ssi_december_recipients": 1,
        "acf_tanf_fiscal_year_caseload": 1,
    }

    planner = CapabilityPlanner(mappings(), alignments=result.declarations)
    medicaid = planner.classify(unadjusted_facts()[0], source())
    assert medicaid.period_treatment is PeriodTreatment.ALIGNED_FACT
    assert medicaid.status is CapabilityStatus.PROJECTED
    assert medicaid.alignment_quality is AlignmentQuality.APPROXIMATE
    assert not medicaid.score_eligible


def test_unadjusted_rules_reject_contradictions() -> None:
    december = TypedPeriod.parse("month:2025-12")
    with pytest.raises(ValueError, match="must change the period"):
        UnadjustedPeriodRule(
            rule_id="same",
            source="ssa",
            measures=frozenset({"ssa.x"}),
            source_period=december,
            target_period=december,
            benchmark_basis="same",
        )
    rule = unadjusted_period_rules(YEAR)[1]
    with pytest.raises(ValueError, match="both cover"):
        compile_unadjusted_period_alignments(
            (), source_id=SOURCE_ID, rules=(rule, replace(rule, rule_id="again"))
        )
    nan = replace(unadjusted_facts()[3], value=Decimal("NaN"))
    with pytest.raises(ValueError, match="non-finite"):
        compile_unadjusted_period_alignments(
            (nan,), source_id=SOURCE_ID, rules=unadjusted_period_rules(YEAR)
        )


# --------------------------------------------------------------------------
# One plan for the run and the review
# --------------------------------------------------------------------------


def test_source_plan_combines_both_alignment_sets() -> None:
    facts = (*full_benefits(), *unadjusted_facts())
    result = cps_asec_source_plan(overview(), mappings(), facts)
    assert result.plan.source == source()
    assert result.plan.mappings == mappings()
    assert len(result.plan.alignments) == 52 * 12 + 4
    assert [row.alignment_id for row in result.plan.alignments] == [
        row.alignment_id for row in result.aligned_facts
    ]
    diagnostics = result.diagnostics
    assert diagnostics["income_year"] == YEAR
    assert diagnostics["fns_monthly_calendar_year"]["declared_anchor_count"] == 52
    # The unadjusted alignments are never scored; only the 52 benefit anchors are.
    assert diagnostics["score_eligible_cell_count"] == 52
    assert diagnostics["unadjusted_period_comparisons"]["alignment_count"] == 4
    result.require_fns_alignments()


def test_source_plan_fails_closed_only_when_asked() -> None:
    facts = tuple(unadjusted_facts())
    result = cps_asec_source_plan(overview(), mappings(), facts)
    assert result.fns.aligned_facts == ()
    with pytest.raises(ValueError, match="no complete FNS monthly SNAP group"):
        cps_asec_source_plan(
            overview(), mappings(), facts, require_fns_alignments=True
        )


def test_source_plan_validates_the_alignment_policy() -> None:
    with pytest.raises(ValueError, match="alignment compiler"):
        cps_asec_source_plan(
            replace(overview(), alignment_policy={"income_year": YEAR}),
            mappings(),
            (),
        )
    with pytest.raises(ValueError, match="income_year is invalid"):
        cps_asec_source_plan(
            replace(
                overview(),
                alignment_policy={
                    "compiler": CPS_ASEC_ALIGNMENT_COMPILER,
                    "income_year": "2025",
                },
            ),
            mappings(),
            (),
        )
    with pytest.raises(ValueError, match="unknown keys"):
        cps_asec_source_plan(
            replace(
                overview(),
                alignment_policy={
                    "compiler": CPS_ASEC_ALIGNMENT_COMPILER,
                    "income_year": YEAR,
                    "build_year": YEAR,
                },
            ),
            mappings(),
            (),
        )
    with pytest.raises(ValueError, match="does not match alignment income year"):
        cps_asec_source_plan(
            replace(
                overview(),
                source=replace(
                    source(),
                    population_period=TypedPeriod.parse("calendar_year:2024"),
                ),
            ),
            mappings(),
            (),
        )


def verification_facts(facts: list[FactContract]) -> tuple[FactContract, ...]:
    keys = {
        f"fact:{FNS_BENEFITS_MEASURE}:{geography_id}:2025-01"
        for geography_id in (NATIONAL_GEOGRAPHY_ID, *FIFTY_STATES_DC_GEOGRAPHY_IDS[:9])
    }
    return tuple(fact for fact in facts if fact.fact_key in keys)


def test_update_review_plan_carries_the_alignments_and_passes_the_gate() -> None:
    new_facts = full_benefits()
    old_facts = [
        fact for fact in new_facts if fact.period.value in MONTHS[:3]
    ]
    cps_overview = overview(verification_facts(new_facts))
    assert len(cps_overview.verification_facts) == 10

    old_plan = _plan_for_facts(cps_overview, mappings(), tuple(old_facts))
    new_plan = _plan_for_facts(cps_overview, mappings(), tuple(new_facts))
    assert old_plan.alignments == ()
    assert new_plan == cps_asec_source_plan(
        cps_overview, mappings(), new_facts
    ).plan

    review = review_source_update(
        old_facts,
        new_facts,
        old_plan=old_plan,
        new_plan=new_plan,
        from_snapshot="chronicle-old",
        to_snapshot="chronicle-new",
    )
    assert review.mapping_regressions == ()
    assert review.old_executable_count == 0
    assert review.new_executable_count == 52 * 12
    assert review.requires_execution

    gate = verification_gate(
        cps_overview, new_facts, plan=new_plan, snapshot_id="chronicle-new"
    )
    assert gate.testable_count == 10
    assert gate.passed
    old_gate = verification_gate(
        cps_overview, old_facts, plan=old_plan, snapshot_id="chronicle-old"
    )
    assert old_gate.testable_count == 0
    assert not old_gate.passed


def test_other_integrations_review_plans_are_unchanged() -> None:
    facts = tuple(full_benefits())
    for integration_name in ("census_acs_pums", "taxcalc_cps"):
        integration = ROOT / "integrations" / integration_name
        other = load_integration_overview(integration / "overview.yaml")
        registry = MappingRegistry.from_yaml(integration / "mappings.yaml")
        assert other.alignment_policy.get("compiler") is None
        assert _plan_for_facts(other, registry, facts) == SourcePlan(
            other.source, registry
        )
