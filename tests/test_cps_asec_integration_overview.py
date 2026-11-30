"""The raw CPS ASEC 2026 overview, its ten-fact fixture and the FNS monthly fixture."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from evaluation_harness.adapters.cps_asec import RELEASES, STATE_GEOIDS, US_GEOID
from evaluation_harness.contracts import (
    AlignmentQuality,
    CalibrationExposure,
    CapabilityStatus,
    MappingQuality,
    PeriodTreatment,
    SourceType,
    TypedPeriod,
)
from evaluation_harness.cps_asec_alignments import FNS_BENEFITS_MEASURE, cps_asec_source_plan
from evaluation_harness.frontend_bundle import DEFAULT_SOURCE_LABELS
from evaluation_harness.integration import (
    MATERIAL_FACT_FIELDS,
    INTEGRATION_FIXTURE_SCHEMA,
    _load_facts,
    _material_value,
    load_integration_overview,
    validate_overview_against_snapshot,
)
from evaluation_harness.mappings import MappingRegistry
from evaluation_harness.planner import CapabilityPlanner


ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "integrations" / "census_cps_asec_2026"
SNAPSHOT_FIXTURE = INTEGRATION / "chronicle_snapshot_fixture"
FNS_FIXTURE = INTEGRATION / "fns_monthly_fixture"
PIN = "chronicle-7917ea815df710fb20db076b"
MONTHS = tuple(f"2025-{month:02d}" for month in range(1, 13))
ALIGNMENT_PREFIX = "census_cps_asec_2026:fns_monthly_calendar_year_2025:"
SHA256_HEX = set("0123456789abcdef")


@pytest.fixture(scope="module")
def overview():
    return load_integration_overview(INTEGRATION / "overview.yaml")


@pytest.fixture(scope="module")
def mappings() -> MappingRegistry:
    return MappingRegistry.from_yaml(INTEGRATION / "mappings.yaml")


@pytest.fixture(scope="module")
def monthly():
    return _load_facts(FNS_FIXTURE / "facts.jsonl")


@pytest.fixture(scope="module")
def compiled(overview, mappings, monthly):
    return cps_asec_source_plan(overview, mappings, monthly, require_fns_alignments=True)


def _planner(compiled, overview) -> CapabilityPlanner:
    plan, _ = compiled
    return CapabilityPlanner(
        plan.mappings,
        alignments=plan.alignments,
        calibration_exposures=plan.calibration_exposures,
        snapshot_id=overview.chronicle_snapshot_id,
    )


def _source(compiled):
    plan, _ = compiled
    return plan.source


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= SHA256_HEX


def _is_commit(value: object) -> bool:
    return isinstance(value, str) and len(value) == 40 and set(value) <= SHA256_HEX


# ---------------------------------------------------------------------------
# Overview


def test_overview_pins_the_2026_release_and_the_shared_snapshot(overview) -> None:
    release = RELEASES[2026]
    source = overview.source

    assert overview.integration_id == "census_cps_asec_2026"
    assert overview.chronicle_snapshot_id == PIN
    assert overview.alignment_policy == {
        "compiler": "cps_asec_period_alignments",
        "income_year": 2025,
    }
    assert source.source_id == release.source_id == "census_cps_asec_2026"
    assert source.source_type is SourceType.AGGREGATE_DATASET
    assert source.dataset_version == release.dataset_version
    assert source.model_version is None
    assert source.jurisdictions == frozenset({"US"})
    assert source.population_period == TypedPeriod(kind="calendar_year", value="2025")
    assert source.population_period.canonical == release.population_period
    assert source.policy_period is None
    assert source.native_fact_periods == frozenset({"calendar_year:2025"})
    assert source.advanced_fact_periods == frozenset()
    assert source.geographies == frozenset({"country", "state"})
    assert source.entities == frozenset({"person", "household"})
    assert source.weights == {"person": "MARSUPWT", "household": "HSUP_WGT"}
    assert source.available is True
    # The 50 states and DC exactly, so the planner refuses territory facts.
    assert source.geography_id_prefixes["country"] == (US_GEOID,)
    assert source.geography_id_prefixes["state"] == STATE_GEOIDS
    assert len(STATE_GEOIDS) == 51
    assert DEFAULT_SOURCE_LABELS[source.source_id] == "Raw CPS ASEC 2026 (2025 income)"


# ---------------------------------------------------------------------------
# Ten-fact verification fixture


def test_verification_fixture_matches_its_manifest(overview) -> None:
    facts_path = SNAPSHOT_FIXTURE / "facts.jsonl"
    manifest = json.loads((SNAPSHOT_FIXTURE / "snapshot_manifest.json").read_text())
    facts = overview.verification_facts

    assert manifest["schema_version"] == INTEGRATION_FIXTURE_SCHEMA
    assert manifest["snapshot_id"] == PIN
    assert manifest["fact_count"] == len(facts) == 10
    assert manifest["normalized_facts_sha256"] == hashlib.sha256(facts_path.read_bytes()).hexdigest()
    # For this integration the check proves less than for the other four: the
    # ten facts match the fixture's own manifest (count, hash, snapshot ID),
    # but they are not rows of the pinned snapshot. facts_origin, asserted
    # below, says they come from Chronicle PR #452.
    validate_overview_against_snapshot(overview, SNAPSHOT_FIXTURE)

    selection = manifest["selection"]
    assert selection["measure"] == FNS_BENEFITS_MEASURE
    assert selection["period"] == "month:2025-01"
    assert selection["geography_ids"][0] == US_GEOID
    assert {fact.geography_id for fact in facts} == set(selection["geography_ids"])
    assert set(selection["ranks"]) == set(selection["geography_ids"][1:])
    states = [fact for fact in facts if fact.geography_id != US_GEOID]
    assert len(states) == 9
    assert {fact.geography_id for fact in states} <= set(STATE_GEOIDS)
    assert "0400000US11" in selection["ranks"]  # the District of Columbia
    for fact in facts:
        assert fact.source == "usda_snap"
        assert fact.jurisdiction == "US"
        assert fact.measure == FNS_BENEFITS_MEASURE
        assert fact.period == TypedPeriod(kind="month", value="2025-01")
        assert fact.unit == "usd"
        assert fact.entity == "government"
        assert fact.value > 0
        assert fact.source_metadata["source_file"].endswith("!FY25.xlsx")
        assert fact.fact_key.startswith("ledger.aggregate_fact.v2:")

    origin = manifest["facts_origin"]
    assert origin["in_pinned_snapshot"] is False
    assert origin["chronicle_repo"] == "PolicyEngine/chronicle"
    assert origin["chronicle_pr"] == 452
    assert "chronicle_head" not in origin
    assert _is_commit(origin["chronicle_head_built"])
    # Rebuilt byte-identical at the later head recorded here.
    assert origin["facts_verified_identical_at"]
    assert all(_is_commit(head) for head in origin["facts_verified_identical_at"])
    assert "byte-identical" in origin["facts_verified_identical_evidence"]
    assert _is_commit(origin["chronicle_base"])
    assert _is_commit(origin["caldiag_base"])
    assert [item["package_id"] for item in origin["source_packages"]] == [
        "usda-snap-fy2025-monthly-state-caseloads"
    ]
    package = origin["source_packages"][0]
    assert package["months_used"] == ["2025-01"]
    assert package["bundle_consumer_fact_schema"] == "chronicle.consumer_fact.v5"
    assert _is_sha256(package["bundle_consumer_facts_sha256"])
    assert _is_sha256(origin["normalizer"]["sha256"])
    assert "_normalize_row" in origin["normalizer"]["description"]


def test_fixture_ranks_match_the_january_benefit_ranking(monthly) -> None:
    manifest = json.loads((SNAPSHOT_FIXTURE / "snapshot_manifest.json").read_text())
    january = sorted(
        (
            fact
            for fact in monthly
            if fact.period.value == "2025-01" and fact.geography_id != US_GEOID
        ),
        key=lambda fact: -fact.value,
    )
    ranks = {fact.geography_id: index + 1 for index, fact in enumerate(january)}

    assert len(ranks) == 51
    assert {geography: ranks[geography] for geography in manifest["selection"]["ranks"]} == (
        manifest["selection"]["ranks"]
    )
    # The largest program, the smallest and the District are all in the check.
    assert min(manifest["selection"]["ranks"].values()) == 1
    assert max(manifest["selection"]["ranks"].values()) == 51


def test_verification_facts_plan_as_unscored_calendar_year_anchors(
    overview, compiled
) -> None:
    planner = _planner(compiled, overview)
    source = _source(compiled)
    anchors = {
        declaration.fact_key
        for declaration in compiled.plan.alignments
        if declaration.score_eligible
    }

    # Each of the ten facts is its group's declared anchor and executes against
    # the calendar-2025 benchmark, but SNAP benefits are approximate after the
    # 2026-11-30 audit (interview state vs issuing state; nationally, Guam or
    # USVI SNAP of people in a state by the interview, inferred), so none is
    # scored.
    for fact in overview.verification_facts:
        cell = planner.classify(fact, source)
        assert cell.status is CapabilityStatus.PROJECTED
        assert cell.reason_code is None
        assert cell.mapping_id == "census-cps-asec-snap-benefits"
        assert cell.mapping_quality is MappingQuality.APPROXIMATE
        assert cell.period_treatment is PeriodTreatment.ALIGNED_FACT
        assert cell.alignment_quality is AlignmentQuality.VALIDATED
        assert cell.alignment_id == ALIGNMENT_PREFIX + fact.fact_key
        assert fact.fact_key in anchors
        assert cell.entity == "household"
        assert cell.weight_variable == "HSUP_WGT"
        assert cell.required_variables == ("HFDVAL",)
        assert cell.calibration_exposure is CalibrationExposure.EXTERNAL_VALIDATION
        assert cell.score_eligible is False
        assert cell.query is not None
        assert cell.query.operation == "weighted_sum"
        assert cell.query.value_expression == "HFDVAL"
        assert cell.query.weight == "HSUP_WGT"
        assert {"dimension": "__geography__", "value": fact.geography_id} in cell.query.constraints


def test_the_ten_facts_alone_fail_closed(overview, mappings) -> None:
    facts = overview.verification_facts
    plan, aligned = cps_asec_source_plan(overview, mappings, facts)
    planner = CapabilityPlanner(
        plan.mappings,
        alignments=plan.alignments,
        calibration_exposures=plan.calibration_exposures,
        snapshot_id=overview.chronicle_snapshot_id,
    )

    assert len(plan.alignments) == len(aligned) == 0
    for fact in facts:
        cell = planner.classify(fact, plan.source)
        assert cell.status is CapabilityStatus.UNSUPPORTED_PERIOD
        assert cell.reason_code == "period_not_supported"
        assert cell.query is None
        assert cell.score_eligible is False
    with pytest.raises(ValueError, match="no complete FNS monthly SNAP group"):
        cps_asec_source_plan(overview, mappings, facts, require_fns_alignments=True)


@pytest.mark.parametrize(
    "geography_id",
    [
        "0400000US72",  # Puerto Rico
        "0400000US66",  # Guam
        "0400000US78",  # US Virgin Islands
        "0400000US60",  # American Samoa
    ],
)
def test_territory_facts_are_refused(overview, compiled, geography_id: str) -> None:
    fact = replace(
        overview.verification_facts[0],
        fact_key=f"territory:{geography_id}",
        geography_level="state",
        geography_id=geography_id,
    )
    cell = _planner(compiled, overview).classify(fact, _source(compiled))

    assert cell.status is CapabilityStatus.UNSUPPORTED_GEOGRAPHY
    assert cell.reason_code == "geography_vintage_not_supported"
    assert cell.query is None


def test_district_facts_are_refused(overview, compiled) -> None:
    fact = replace(
        overview.verification_facts[0],
        fact_key="district:0601",
        geography_level="congressional_district",
        geography_id="5001900US0601",
    )
    cell = _planner(compiled, overview).classify(fact, _source(compiled))

    assert cell.status is CapabilityStatus.UNSUPPORTED_GEOGRAPHY
    assert cell.reason_code == "geography_not_supported"
    assert cell.query is None


# ---------------------------------------------------------------------------
# FNS monthly fixture


def test_fns_fixture_holds_twelve_months_for_the_nation_and_51_states(
    overview, monthly
) -> None:
    manifest = json.loads((FNS_FIXTURE / "manifest.json").read_text())
    facts_path = FNS_FIXTURE / "facts.jsonl"
    geographies = (US_GEOID, *STATE_GEOIDS)

    assert manifest["schema_version"] == INTEGRATION_FIXTURE_SCHEMA
    assert manifest["snapshot_id"] == PIN
    assert manifest["fact_count"] == len(monthly) == 624
    assert manifest["normalized_facts_sha256"] == hashlib.sha256(facts_path.read_bytes()).hexdigest()
    assert manifest["measure"] == FNS_BENEFITS_MEASURE
    assert manifest["months"] == list(MONTHS)
    assert manifest["geography_ids"] == list(geographies)
    assert len({fact.fact_key for fact in monthly}) == 624
    assert {(fact.period.value, fact.geography_id) for fact in monthly} == {
        (month, geography) for month in MONTHS for geography in geographies
    }
    for fact in monthly:
        assert fact.measure == FNS_BENEFITS_MEASURE
        assert fact.period.kind == "month"
        assert fact.unit == "usd"
        assert fact.value > 0
        # January-September 2025 are fiscal 2025; October-December, fiscal 2026.
        table = "FY25.xlsx" if int(fact.period.value[5:]) <= 9 else "FY26.xlsx"
        assert fact.source_metadata["source_file"].endswith("!" + table)

    packages = {
        item["package_id"]: item["months_used"]
        for item in manifest["facts_origin"]["source_packages"]
    }
    assert packages == {
        "usda-snap-fy2025-monthly-state-caseloads": list(MONTHS[:9]),
        "usda-snap-fy2026-monthly-state-caseloads": list(MONTHS[9:]),
    }

    # The ten verification facts are rows of this fixture.
    by_key = {fact.fact_key: fact for fact in monthly}
    for fact in overview.verification_facts:
        twin = by_key[fact.fact_key]
        assert all(
            _material_value(fact, field) == _material_value(twin, field)
            for field in MATERIAL_FACT_FIELDS
        )


def test_fns_fixture_compiles_the_calendar_2025_benchmarks(compiled, monthly) -> None:
    plan, aligned = compiled
    diagnostics = compiled.fns.to_dict()
    by_alignment = {item.alignment_id: item for item in aligned}
    anchors = {
        fact.geography_id: by_alignment[ALIGNMENT_PREFIX + fact.fact_key]
        for fact in monthly
        if fact.period.value == "2025-01"
    }

    assert len(plan.alignments) == len(aligned) == 624
    assert diagnostics["alignment_count"] == 624
    assert diagnostics["declared_anchor_count"] == 52
    # 52 anchors are declared, but SNAP benefits are approximate after the
    # 2026-11-30 audit, so no cell is score-eligible.
    assert compiled.score_eligible_cell_count == 0
    assert diagnostics["group_statuses"] == {"absent": 104, "aligned": 52}
    assert sum(item.score_eligible for item in plan.alignments) == 52

    # A state's benchmark is the sum of its twelve months.
    for geography in STATE_GEOIDS:
        months = [fact.value for fact in monthly if fact.geography_id == geography]
        assert anchors[geography].aligned_value == sum(months, Decimal(0))
        assert anchors[geography].target_period == TypedPeriod(kind="calendar_year", value="2025")

    # The national benchmark is the sum of the 51 state groups, not the US
    # Summary row, which also carries Guam and the US Virgin Islands.
    national = anchors[US_GEOID]
    us_summary = sum(
        (fact.value for fact in monthly if fact.geography_id == US_GEOID), Decimal(0)
    )
    assert national.aligned_value == Decimal("93520727617")
    assert national.aligned_value == sum(
        (anchors[geography].aligned_value for geography in STATE_GEOIDS), Decimal(0)
    )
    assert Decimal(national.metadata["us_summary_calendar_year_total"]) == us_summary
    assert us_summary == Decimal("93723130243")
    assert Decimal(national.metadata["territory_difference"]) == Decimal("202402626")
    assert us_summary - national.aligned_value == Decimal("202402626")
