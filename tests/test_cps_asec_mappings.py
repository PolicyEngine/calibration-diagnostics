"""The raw CPS ASEC 2026 mappings: design table, scoring rule and refusals."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from evaluation_harness.adapters.cps_asec import STATE_GEOIDS, US_GEOID
from evaluation_harness.contracts import (
    AlignmentQuality,
    CapabilityStatus,
    FactContract,
    MappingQuality,
    PeriodTreatment,
    TypedPeriod,
)
from evaluation_harness.cps_asec_alignments import (
    FNS_BENEFITS_MEASURE,
    FNS_PERSONS_MEASURE,
    cps_asec_source_plan,
)
from evaluation_harness.full_run import build_full_capability_matrix
from evaluation_harness.integration import _load_facts, load_integration_overview
from evaluation_harness.mappings import MappingRegistry


ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "integrations" / "census_cps_asec_2026"
ALABAMA = "0400000US01"
SSI_UNDER_18 = "ledger.aggregate_fact.v2:71d904cf7405557c6af27ee7"
SSI_ALL_AGES = "ledger.aggregate_fact.v2:e41104b5f07e3a2d9fa0dffa"
PREFIX = "census-cps-asec-"

# Design §6: statistic, run entity, quality, calibration exposure. The
# 2026-11-30 definitional audit left no mapping exact.
DESIGN = {
    # Approximate: the survey credits the interview state, FNS the issuing
    # state; nationally, SNAP that Guam or the USVI issued to people living in a
    # state by the interview is on the survey side only (inferred).
    "snap-benefits": ("HFDVAL", "household", "approximate", "external_validation"),
    # Approximate: HFOODNO x HFOODMO assumes full-month coverage of every
    # covered person, a construction difference.
    "snap-persons": ("SNAP_PERSON_MONTHS", "household", "approximate", "external_validation"),
    # Approximate: BEA includes lump sums (survivors' lump sums, SSFA back pay).
    "bea-nipa-social-security": ("SS_VAL", "person", "approximate", "external_validation"),
    # Approximate: UC_VAL includes supplemental and union strike benefits.
    "bea-nipa-unemployment": ("UC_VAL", "person", "approximate", "external_validation"),
    # Approximate: BEA includes VA Community Care payments and non-VA payments.
    "bea-nipa-veterans": ("VET_VAL", "person", "approximate", "external_validation"),
    # Approximate: BEA wages include pay in kind.
    "bea-regional-wages-national": ("WSAL_VAL", "person", "approximate", "external_validation"),
    "bea-regional-wages-states": ("WSAL_VAL", "person", "approximate", "external_validation"),
    "bea-nipa-interest": ("INT_VAL", "person", "approximate", "external_validation"),
    "bea-nipa-dividends": ("DIV_VAL", "person", "approximate", "external_validation"),
    "bea-nipa-nonfarm-proprietors": ("SEMP_VAL", "person", "approximate", "external_validation"),
    "bea-nipa-farm-proprietors": ("FRSE_VAL", "person", "approximate", "external_validation"),
    "bea-regional-proprietors": ("PROPRIETOR_VAL", "person", "approximate", "external_validation"),
    "pep-population": ("__ones__", "person", "approximate", "used_in_imputation_or_reweighting"),
    "medicaid-total": ("NOW_CAID_YES", "person", "approximate", "external_validation"),
    "medicaid-chip-total": ("NOW_MCAID_YES", "person", "approximate", "external_validation"),
    "chip-total": ("NOW_PCHIP_YES", "person", "approximate", "external_validation"),
    "aca-marketplace": ("MRK_YES", "person", "approximate", "external_validation"),
    "ssi-recipients": ("SSI_RECIPIENTS", "person", "approximate", "external_validation"),
    "tanf-families": ("TANF_PERSON_MONTHS", "person", "approximate", "external_validation"),
}
# The four national BEA cells and the 52 SNAP benefit anchors were scored
# before the audit; every one is now executed and shown unscored.
FORMERLY_SCORED = {
    PREFIX + name
    for name in (
        "bea-nipa-social-security",
        "bea-nipa-unemployment",
        "bea-nipa-veterans",
        "bea-regional-wages-national",
    )
}
SNAP_BENEFITS = PREFIX + "snap-benefits"
SNAP_PERSONS = PREFIX + "snap-persons"
SNAP = {SNAP_BENEFITS, SNAP_PERSONS}
CMS_MAPPINGS = {PREFIX + name for name in ("medicaid-total", "medicaid-chip-total", "chip-total")}


def _fact(
    key: str,
    source: str,
    measure: str,
    period: str,
    *,
    geography_id: str = US_GEOID,
    entity: str = "person",
    unit: str = "count",
    dimensions: dict | None = None,
    constraints: tuple = (),
    aggregation: str = "sum",
    provenance_class: str = "administrative",
) -> FactContract:
    return FactContract(
        fact_key=key,
        source=source,
        jurisdiction="US",
        period=TypedPeriod.parse(period),
        geography_level="country" if geography_id == US_GEOID else "state",
        geography_id=geography_id,
        entity=entity,
        measure=measure,
        unit=unit,
        value=Decimal(1000),
        dimensions=dict(dimensions or {}),
        universe_constraints=constraints,
        provenance_class=provenance_class,
        assertion="observation",
        aggregation={"method": aggregation},
    )


def _age(operator: str, value: int) -> dict:
    return {"operator": operator, "role": "filter", "unit": "years", "value": value, "variable": "age"}


def _nipa(key: str, measure: str, series_code: str, domain: str) -> FactContract:
    return _fact(
        key,
        "bea",
        measure,
        "calendar_year:2025",
        unit="usd",
        dimensions={"bea_nipa.series_code": series_code},
        constraints=(
            {"domain": domain},
            {"operator": "==", "role": "filter", "value": series_code, "variable": "bea_nipa.series_code"},
        ),
        provenance_class="model_output",
    )


def _regional(key: str, measure: str, geo_name: str, line_code: int, geography_id: str) -> FactContract:
    return _fact(
        key,
        "bea",
        measure,
        "calendar_year:2025",
        geography_id=geography_id,
        unit="usd",
        dimensions={
            "bea_regional.geo_name": geo_name,
            "bea_regional.line_code": line_code,
            "bea_regional.table_name": "SAINC5N",
        },
        constraints=(
            {"domain": "personal_income"},
            {"operator": "==", "role": "filter", "value": geo_name, "variable": "bea_regional.geo_name"},
            {"operator": "==", "role": "filter", "value": "SAINC5N", "variable": "bea_regional.table_name"},
            {"operator": "==", "role": "filter", "value": line_code, "variable": "bea_regional.line_code"},
        ),
        provenance_class="model_output",
    )


def _ssa(key: str, *bounds: dict) -> FactContract:
    return _fact(
        key,
        "ssa",
        "ssa.ssi_federal_payment_recipient_count",
        "month:2025-12",
        constraints=({"domain": "social_security_and_ssi_payments"}, *bounds),
    )


def _cms(key: str, measure: str) -> FactContract:
    return _fact(
        key,
        "cms_medicaid",
        measure,
        "month:2025-12",
        geography_id=ALABAMA,
        constraints=({"domain": "medicaid_chip_enrollment"},),
    )


# One synthetic fact per mapping in the shape Chronicle exports, and the
# cell each must classify to: (status, mapping, period treatment).
SYNTHETIC = {
    "ss": (
        _nipa("ss", "bea_nipa.social_security_benefits", "W823RC", "personal_current_transfer_receipts"),
        CapabilityStatus.APPROXIMATE,
        "bea-nipa-social-security",
    ),
    "uc": (
        _nipa("uc", "bea_nipa.unemployment_insurance_benefits", "W825RC", "personal_current_transfer_receipts"),
        CapabilityStatus.APPROXIMATE,
        "bea-nipa-unemployment",
    ),
    "vet": (
        _nipa("vet", "bea_nipa.veterans_benefits", "W826RC", "personal_current_transfer_receipts"),
        CapabilityStatus.APPROXIMATE,
        "bea-nipa-veterans",
    ),
    "interest": (
        _nipa("interest", "bea_nipa.personal_interest_income", "A064RC", "personal_income"),
        CapabilityStatus.APPROXIMATE,
        "bea-nipa-interest",
    ),
    "dividends": (
        _nipa("dividends", "bea_nipa.personal_dividend_income", "B703RC", "personal_income"),
        CapabilityStatus.APPROXIMATE,
        "bea-nipa-dividends",
    ),
    "nonfarm": (
        _nipa("nonfarm", "bea_nipa.nonfarm_proprietors_income", "A045RC", "personal_income"),
        CapabilityStatus.APPROXIMATE,
        "bea-nipa-nonfarm-proprietors",
    ),
    "farm": (
        _nipa("farm", "bea_nipa.farm_proprietors_income", "B042RC", "personal_income"),
        CapabilityStatus.APPROXIMATE,
        "bea-nipa-farm-proprietors",
    ),
    "wages-us": (
        _regional("wages-us", "bea_regional.wages_and_salaries", "United States", 50, US_GEOID),
        CapabilityStatus.APPROXIMATE,
        "bea-regional-wages-national",
    ),
    "wages-al": (
        _regional("wages-al", "bea_regional.wages_and_salaries", "Alabama", 50, ALABAMA),
        CapabilityStatus.APPROXIMATE,
        "bea-regional-wages-states",
    ),
    "proprietors-us": (
        _regional("proprietors-us", "bea_regional.proprietors_income", "United States", 70, US_GEOID),
        CapabilityStatus.APPROXIMATE,
        "bea-regional-proprietors",
    ),
    "proprietors-al": (
        _regional("proprietors-al", "bea_regional.proprietors_income", "Alabama", 70, ALABAMA),
        CapabilityStatus.APPROXIMATE,
        "bea-regional-proprietors",
    ),
    "pep-80-84": (
        _fact(
            "pep-80-84",
            "census_pep",
            "census_pep.resident_population",
            "calendar_year:2025",
            constraints=({"domain": "resident_population"}, _age("<", 85), _age(">=", 80)),
            provenance_class="census",
        ),
        CapabilityStatus.APPROXIMATE,
        "pep-population",
    ),
    "pep-al-85-plus": (
        _fact(
            "pep-al-85-plus",
            "census_pep",
            "census_pep.resident_population",
            "calendar_year:2025",
            geography_id=ALABAMA,
            constraints=({"domain": "resident_population"}, _age(">=", 85)),
            provenance_class="census",
        ),
        CapabilityStatus.APPROXIMATE,
        "pep-population",
    ),
    "medicaid": (
        _cms("medicaid", "cms_medicaid.total_medicaid_enrollment"),
        CapabilityStatus.PROJECTED,
        "medicaid-total",
    ),
    "medicaid-chip": (
        _cms("medicaid-chip", "cms_medicaid.total_medicaid_chip_enrollment"),
        CapabilityStatus.PROJECTED,
        "medicaid-chip-total",
    ),
    "chip": (
        _cms("chip", "cms_medicaid.total_chip_enrollment"),
        CapabilityStatus.PROJECTED,
        "chip-total",
    ),
    "aca": (
        _fact(
            "aca",
            "cms_aca",
            "cms_aca.marketplace_effectuated_enrollment",
            "calendar_year:2025",
            geography_id=ALABAMA,
            constraints=({"domain": "aca_marketplace_effectuated_enrollment"},),
            aggregation="mean",
        ),
        CapabilityStatus.APPROXIMATE,
        "aca-marketplace",
    ),
    "ssi-65-plus": (
        _ssa("ssi-65-plus", _age(">=", 65)),
        CapabilityStatus.PROJECTED,
        "ssi-recipients",
    ),
    "ssi-18-64": (
        _ssa("ssi-18-64", _age("<", 65), _age(">=", 18)),
        CapabilityStatus.PROJECTED,
        "ssi-recipients",
    ),
    "tanf": (
        _fact(
            "tanf",
            "hhs_acf_tanf",
            "hhs_acf_tanf.average_monthly_tanf_total_families",
            "fiscal_year:2025",
            entity="family",
            constraints=({"domain": "tanf_caseload"},),
            aggregation="mean",
        ),
        CapabilityStatus.PROJECTED,
        "tanf-families",
    ),
}
# Unadjusted period comparisons: observed period -> compared period.
UNADJUSTED_TARGETS = {
    "medicaid": "month:2026-03",
    "medicaid-chip": "month:2026-03",
    "chip": "month:2026-03",
    "ssi-65-plus": "calendar_year:2025",
    "ssi-18-64": "calendar_year:2025",
    "tanf": "calendar_year:2025",
}


@pytest.fixture(scope="module")
def registry() -> MappingRegistry:
    return MappingRegistry.from_yaml(INTEGRATION / "mappings.yaml")


@pytest.fixture(scope="module")
def classified(registry):
    overview = load_integration_overview(INTEGRATION / "overview.yaml")
    benefits = _load_facts(INTEGRATION / "fns_monthly_fixture" / "facts.jsonl")
    # FNS monthly persons in the benefit facts' shape: person entity, counts.
    persons = [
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
    ]
    others = [fact for fact, _, _ in SYNTHETIC.values()]
    excluded = [_ssa(SSI_UNDER_18, _age("<", 18)), _ssa(SSI_ALL_AGES)]
    facts = (*benefits, *persons, *others, *excluded)
    compiled = cps_asec_source_plan(overview, registry, facts, require_fns_alignments=True)
    plan, aligned = compiled
    cells = build_full_capability_matrix(facts, [plan], snapshot_id="synthetic")
    return {
        "facts": {fact.fact_key: fact for fact in facts},
        "cells": {cell.fact_key: cell for cell in cells},
        "aligned": {item.source_fact_key: item for item in aligned},
        "benefits": benefits,
        "persons": persons,
    }


# ---------------------------------------------------------------------------
# The mapping file


def test_mappings_follow_the_design_table(registry) -> None:
    mappings = {mapping.mapping_id: mapping for mapping in registry.mappings}

    assert registry.mapping_release == "census-cps-asec-2026-chronicle-v1"
    assert set(mappings) == {PREFIX + name for name in DESIGN}
    for name, (statistic, entity, quality, exposure) in DESIGN.items():
        mapping = mappings[PREFIX + name]
        run_entity = mapping.execution_entity or next(iter(mapping.selector.entities))
        assert mapping.source_expression == statistic, name
        assert run_entity == entity, name
        assert mapping.mapping_quality.value == quality, name
        assert mapping.calibration_exposure.value == exposure, name
        assert mapping.operation == "weighted_sum", name
        assert mapping.execution.value == "direct", name
        assert len(mapping.selector.sources) == len(mapping.selector.measures) == 1, name
    assert mappings[PREFIX + "ssi-recipients"].selector.excluded_fact_keys == frozenset(
        {SSI_UNDER_18, SSI_ALL_AGES}
    )
    assert not any(
        mapping.selector.excluded_fact_keys
        for mapping in registry.mappings
        if mapping.mapping_id != PREFIX + "ssi-recipients"
    )
    # No mapping is exact after the 2026-11-30 audit.
    assert {mapping.mapping_quality for mapping in registry.mappings} == {
        MappingQuality.APPROXIMATE
    }
    # The CMS mappings cover only the reviewed December 2025 period; no other
    # mapping restricts its period.
    for mapping in registry.mappings:
        expected = (
            frozenset({"month:2025-12"})
            if mapping.mapping_id in CMS_MAPPINGS
            else frozenset()
        )
        assert mapping.selector.periods == expected, mapping.mapping_id


# ---------------------------------------------------------------------------
# Classification of synthetic facts


@pytest.mark.parametrize("name", sorted(SYNTHETIC))
def test_each_mapping_classifies_its_fact(classified, name: str) -> None:
    fact, status, mapping = SYNTHETIC[name]
    cell = classified["cells"][fact.fact_key]
    statistic, entity, quality, exposure = DESIGN[mapping]

    assert cell.status is status
    assert cell.reason_code is None
    assert cell.mapping_id == PREFIX + mapping
    assert cell.mapping_quality.value == quality
    assert cell.calibration_exposure.value == exposure
    assert cell.entity == entity
    assert cell.query is not None
    assert cell.query.value_expression == statistic
    assert {"dimension": "__geography__", "value": fact.geography_id} in cell.query.constraints
    if name in UNADJUSTED_TARGETS:
        aligned = classified["aligned"][fact.fact_key]
        assert cell.period_treatment is PeriodTreatment.ALIGNED_FACT
        assert cell.alignment_quality is AlignmentQuality.APPROXIMATE
        assert aligned.alignment_model == "unadjusted_period_comparison"
        assert aligned.target_period.canonical == UNADJUSTED_TARGETS[name]
        assert aligned.aligned_value == fact.value
    else:
        assert cell.period_treatment is PeriodTreatment.NATIVE
        assert fact.fact_key not in classified["aligned"]


def test_no_cell_is_scored_and_every_snap_anchor_is_shown(classified) -> None:
    facts = classified["facts"]
    aligned = classified["aligned"]
    cells = classified["cells"].values()
    geographies = {US_GEOID, *STATE_GEOIDS}

    # Before the audit the 52 SNAP benefit anchors and the four national BEA
    # cells were scored. All are approximate now, so none is.
    assert [cell.fact_key for cell in cells if cell.score_eligible] == []
    for key in ("ss", "uc", "vet", "wages-us"):
        cell = classified["cells"][key]
        assert cell.mapping_id in FORMERLY_SCORED
        assert cell.query is not None
        assert cell.status is CapabilityStatus.APPROXIMATE
    # Both SNAP measures: every month of the nation and 51 states executes
    # against its calendar-2025 benchmark, and the January fact is each
    # group's anchor, shown but not scored.
    for mapping_id, measure in (
        (SNAP_BENEFITS, FNS_BENEFITS_MEASURE),
        (SNAP_PERSONS, FNS_PERSONS_MEASURE),
    ):
        rows = [cell for cell in cells if cell.mapping_id == mapping_id]
        assert len(rows) == 52 * 12, mapping_id
        for cell in rows:
            assert facts[cell.fact_key].measure == measure
            assert cell.mapping_quality is MappingQuality.APPROXIMATE
            assert cell.status is CapabilityStatus.PROJECTED
            assert cell.query is not None
            assert cell.fact_key in aligned
            assert cell.score_eligible is False
        anchors = [
            facts[cell.fact_key]
            for cell in rows
            if aligned[cell.fact_key].metadata["independent_group_score"]
        ]
        assert {fact.period.value for fact in anchors} == {"2025-01"}, mapping_id
        assert sorted(fact.geography_id for fact in anchors) == sorted(geographies)
    # The other eleven months execute against the same benchmark, unscored.
    repeats = [
        cell
        for cell in cells
        if cell.mapping_id in SNAP and facts[cell.fact_key].period.value != "2025-01"
    ]
    assert len(repeats) == 2 * 52 * 11
    assert all(cell.query is not None and not cell.score_eligible for cell in repeats)


def test_cms_mappings_execute_only_december_2025(registry) -> None:
    """A calendar-2025 CMS fact is not executed as a native comparison.

    The planner treats calendar 2025 as the survey's native period, so without
    the selector's period restriction a calendar-2025 CMS enrollment fact would
    execute against coverage at the 2026 interview with no period gap shown.
    Restricted to month:2025-12, it matches no mapping (mapping_not_found, the
    integration's refusal for a period it has not reviewed).
    """

    overview = load_integration_overview(INTEGRATION / "overview.yaml")
    measures = (
        "cms_medicaid.total_medicaid_enrollment",
        "cms_medicaid.total_medicaid_chip_enrollment",
        "cms_medicaid.total_chip_enrollment",
    )
    calendar = [
        replace(_cms(f"cms-cy-{index}", measure), period=TypedPeriod.parse("calendar_year:2025"))
        for index, measure in enumerate(measures)
    ]
    december = [_cms(f"cms-dec-{index}", measure) for index, measure in enumerate(measures)]
    facts = (*calendar, *december)
    plan, _ = cps_asec_source_plan(overview, registry, facts)
    cells = {
        cell.fact_key: cell
        for cell in build_full_capability_matrix(facts, [plan], snapshot_id="synthetic")
    }

    for fact in calendar:
        cell = cells[fact.fact_key]
        assert cell.query is None, fact.measure
        assert cell.mapping_id is None
        assert cell.status is CapabilityStatus.UNSUPPORTED_CONCEPT
        assert cell.reason_code == "mapping_not_found"
        assert cell.score_eligible is False
        assert cell.period_treatment is not PeriodTreatment.NATIVE
    # December 2025 still executes through its unadjusted alignment.
    for fact in december:
        cell = cells[fact.fact_key]
        assert cell.query is not None
        assert cell.mapping_id in CMS_MAPPINGS
        assert cell.period_treatment is PeriodTreatment.ALIGNED_FACT
        assert cell.score_eligible is False


@pytest.mark.parametrize(
    ("bounds", "code"),
    [
        ((_age(">=", 82),), 80),
        ((_age(">=", 80), _age("<", 83)), 80),
        ((_age(">=", 90),), 85),
    ],
)
def test_plan_refuses_an_age_bound_that_splits_a_top_code(registry, bounds, code) -> None:
    """chronicle review and the full run build this plan, so both refuse it."""

    overview = load_integration_overview(INTEGRATION / "overview.yaml")
    split = _fact(
        "pep-split",
        "census_pep",
        "census_pep.resident_population",
        "calendar_year:2025",
        constraints=({"domain": "resident_population"}, *bounds),
        provenance_class="census",
    )
    whole = SYNTHETIC["pep-80-84"][0]

    # Whole codes plan; the split one is refused before anything executes.
    cps_asec_source_plan(overview, registry, (whole,))
    with pytest.raises(ValueError, match=rf"pep-split: .*splits top-coded A_AGE code {code}"):
        cps_asec_source_plan(overview, registry, (whole, split))


def test_excluded_ssi_rows_are_refused(classified) -> None:
    for key in (SSI_UNDER_18, SSI_ALL_AGES):
        cell = classified["cells"][key]
        assert cell.query is None
        assert cell.mapping_id is None
        assert cell.score_eligible is False
        assert cell.status is CapabilityStatus.UNSUPPORTED_CONCEPT
        assert cell.reason_code == "mapping_not_found"


# ---------------------------------------------------------------------------
# The committed coverage report applies the same rule


def test_committed_coverage_report_follows_the_scoring_rule(registry) -> None:
    payload = json.loads((INTEGRATION / "coverage_report.json").read_text())
    rows = {row["mapping_id"]: row for row in payload["mappings"]}
    columns = payload["fact_rows"]["columns"]
    fact_rows = [dict(zip(columns, row)) for row in payload["fact_rows"]["rows"]]
    # The coordinator regenerates this report with the verifier after the
    # 2026-11-30 audit: every mapping is approximate, so nothing is scored.

    assert set(rows) == {mapping.mapping_id for mapping in registry.mappings}
    for mapping in registry.mappings:
        row = rows[mapping.mapping_id]
        assert row["statistic"] == mapping.source_expression
        assert row["mapping_quality"] == mapping.mapping_quality.value == "approximate"
        assert row["calibration_exposure"] == mapping.calibration_exposure.value
        assert row["score_eligible_cells"] == 0
        assert not any(item["score_eligible"] for item in row["headline"])
    assert payload["summary"]["score_eligible_cells"] == 0
    for mapping_id in FORMERLY_SCORED:
        # The national BEA cells are still executed and shown.
        assert [row["mapping_id"] for row in fact_rows].count(mapping_id) == 1
    for row in fact_rows:
        assert row["score_eligible"] is False
        if row["mapping_id"] in SNAP:
            # Only anchors are listed; each carries its eleven repeat months.
            assert row["period"] == "month:2025-01"
            assert len(row["repeat_months"]) == 11
    assert sum(row["mapping_id"] == SNAP_BENEFITS for row in fact_rows) == 52
    assert sum(row["mapping_id"] == SNAP_PERSONS for row in fact_rows) == 52
    ssi = [row for row in fact_rows if row["mapping_id"] == PREFIX + "ssi-recipients"]
    assert sorted(row["age"] for row in ssi) == ["age < 65 and age >= 18", "age >= 65"]
    excluded = [
        row
        for row in payload["uncovered_by_source_and_reason"]
        if row["reason"] == "excluded_fact_key"
    ]
    assert excluded == [
        {
            "source": "ssa",
            "status": "unsupported_concept",
            "reason": "excluded_fact_key",
            "meaning": excluded[0]["meaning"],
            "facts": 2,
        }
    ]
