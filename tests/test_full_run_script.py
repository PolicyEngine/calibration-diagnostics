import hashlib
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

import scripts.run_full_chronicle_evaluation as full_run_script
from evaluation_harness.adapters.microcosm import MicrocosmRelease
from evaluation_harness.contracts import (
    AlignedFact,
    AlignmentQuality,
    FactContract,
    TypedPeriod,
)
from evaluation_harness.full_run import SourcePlan
from evaluation_harness.integration import _source_manifest
from evaluation_harness.mappings import MappingRegistry
from evaluation_harness.planner import AlignmentDeclaration
from scripts.run_full_chronicle_evaluation import (
    CPS_ASEC_INTEGRATION,
    authenticate_microcosm_inputs,
    cps_asec_release_for,
    require_cps_asec_snap_anchors,
)


def release_for(dataset: bytes, diagnostics: bytes) -> MicrocosmRelease:
    return MicrocosmRelease(
        release_id="fixture-release",
        dataset_filename="fixture.h5",
        dataset_sha256=hashlib.sha256(dataset).hexdigest(),
        model_version="1.0",
        calibration_diagnostics_filename="calibration_diagnostics.json",
        calibration_diagnostics_sha256=hashlib.sha256(diagnostics).hexdigest(),
    )


def test_full_run_authenticates_both_caller_supplied_microcosm_inputs(
    tmp_path: Path,
) -> None:
    dataset_payload = b"pinned dataset"
    diagnostics_payload = b'{"targets": []}'
    dataset = tmp_path / "candidate.h5"
    diagnostics = tmp_path / "candidate.json"
    dataset.write_bytes(dataset_payload)
    diagnostics.write_bytes(diagnostics_payload)

    authenticated = authenticate_microcosm_inputs(
        dataset,
        diagnostics,
        release=release_for(dataset_payload, diagnostics_payload),
    )

    assert authenticated.dataset_path == dataset
    assert authenticated.calibration_diagnostics_path == diagnostics
    assert authenticated.dataset_sha256 == hashlib.sha256(dataset_payload).hexdigest()
    assert authenticated.calibration_diagnostics_sha256 == hashlib.sha256(
        diagnostics_payload
    ).hexdigest()


def test_full_run_rejects_a_mismatched_caller_supplied_microcosm_input(
    tmp_path: Path,
) -> None:
    dataset = tmp_path / "candidate.h5"
    diagnostics = tmp_path / "candidate.json"
    dataset.write_bytes(b"wrong dataset")
    diagnostics.write_bytes(b'{"targets": []}')
    release = release_for(b"pinned dataset", diagnostics.read_bytes())

    with pytest.raises(ValueError, match="dataset checksum"):
        authenticate_microcosm_inputs(dataset, diagnostics, release=release)


def cps_asec_source():
    overview = yaml.safe_load((CPS_ASEC_INTEGRATION / "overview.yaml").read_text())
    return _source_manifest(overview["source"])


SNAP_BENEFITS = "usda_snap.monthly_benefits"
SNAP_PERSONS = "usda_snap.monthly_participating_persons"
SNAP_HOUSEHOLDS = "usda_snap.monthly_participating_households"
SNAP_SHAPES = {
    SNAP_BENEFITS: ("government", "usd"),
    SNAP_PERSONS: ("person", "count"),
    SNAP_HOUSEHOLDS: ("household", "count"),
}


def january_snap_fact(
    geography_id: str, measure: str = SNAP_BENEFITS, month: str = "2025-01"
) -> FactContract:
    entity, unit = SNAP_SHAPES[measure]
    suffix = "" if (measure, month) == (SNAP_BENEFITS, "2025-01") else f"-{measure}-{month}"
    return FactContract(
        fact_key=f"ledger.aggregate_fact.v2:snap-jan-{geography_id}{suffix}",
        source="usda_snap",
        jurisdiction="US",
        period=TypedPeriod.parse(f"month:{month}"),
        geography_level="country" if geography_id == "0100000US" else "state",
        geography_id=geography_id,
        entity=entity,
        measure=measure,
        unit=unit,
        value=Decimal("1000"),
        dimensions={},
        universe_constraints=(
            {"domain": "supplemental_nutrition_assistance_program"},
        ),
        provenance_class="administrative",
    )


def anchor_surface(
    *,
    missing: str | None = None,
    unscored: str | None = None,
    unscored_measure: str | None = None,
):
    """January SNAP facts, declarations and benchmarks. ``unscored`` declares one
    geography's cell a non-anchor (not score-eligible), for both measures unless
    ``unscored_measure`` names one."""

    source = cps_asec_source()
    geographies = ("0100000US", *source.geography_id_prefixes["state"])
    facts = tuple(
        january_snap_fact(geography_id, measure)
        for measure in (SNAP_BENEFITS, SNAP_PERSONS)
        for geography_id in geographies
        if geography_id != missing
    )
    declarations = tuple(
        AlignmentDeclaration(
            alignment_id=f"{source.source_id}:test:{fact.fact_key}",
            source_id=source.source_id,
            measure=fact.measure,
            source_period=fact.period,
            target_period=TypedPeriod.parse("calendar_year:2025"),
            quality=AlignmentQuality.VALIDATED,
            fact_key=fact.fact_key,
            score_eligible=not (
                fact.geography_id == unscored
                and unscored_measure in (None, fact.measure)
            ),
        )
        for fact in facts
    )
    aligned_facts = tuple(
        AlignedFact(
            alignment_id=declaration.alignment_id,
            source_fact_key=declaration.fact_key,
            observed_period=declaration.source_period,
            observed_value=Decimal("1000"),
            target_period=declaration.target_period,
            aligned_value=Decimal("12000"),
            alignment_model="test_fns_monthly_calendar_year",
            alignment_version="test",
            factor_sources=(),
            method_quality=AlignmentQuality.VALIDATED,
            backtest_error=None,
        )
        for declaration in declarations
    )
    plan = SourcePlan(
        source=source,
        mappings=MappingRegistry.from_yaml(CPS_ASEC_INTEGRATION / "mappings.yaml"),
        alignments=declarations,
    )
    return facts, plan, aligned_facts


def test_cps_asec_run_accepts_every_january_snap_anchor() -> None:
    facts, plan, aligned_facts = anchor_surface()

    anchors = require_cps_asec_snap_anchors(
        facts, plan, aligned_facts, income_year=2025
    )

    # The nation and 51 states are required for SNAP benefits and for SNAP
    # persons. Both mappings are approximate after the 2026-11-30 audit, so
    # every anchor is accepted unscored and none is returned as score-eligible.
    assert anchors == ()


def test_cps_asec_run_fails_closed_without_a_state_anchor() -> None:
    facts, plan, aligned_facts = anchor_surface(missing="0400000US01")

    with pytest.raises(ValueError, match=r"0400000US01 \(0 scoreable of 0 facts\)"):
        require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=2025)


def test_cps_asec_run_fails_closed_on_a_snapshot_without_fns_months() -> None:
    _facts, plan, _aligned_facts = anchor_surface()

    with pytest.raises(ValueError, match="persons: 52 of 52 geographies have none"):
        require_cps_asec_snap_anchors((), plan, (), income_year=2025)


def test_cps_asec_run_rejects_an_unscored_or_unbenchmarked_anchor() -> None:
    facts, plan, aligned_facts = anchor_surface(unscored="0100000US")
    with pytest.raises(ValueError, match=r"0100000US \(0 scoreable of 1 facts\)"):
        require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=2025)

    facts, plan, aligned_facts = anchor_surface()
    with pytest.raises(
        ValueError,
        match=r"monthly_participating_persons: 1 of 52 geographies have none: "
        r"0400000US56 \(0 scoreable of 1 facts\)",
    ):
        require_cps_asec_snap_anchors(
            facts, plan, aligned_facts[:-1], income_year=2025
        )


def with_mapping(plan: SourcePlan, mapping_id: str, **changes) -> SourcePlan:
    """The plan with one CPS ASEC mapping rule changed."""

    rules = plan.mappings.mappings
    assert mapping_id in {rule.mapping_id for rule in rules}
    changed = tuple(
        replace(rule, **changes) if rule.mapping_id == mapping_id else rule
        for rule in rules
    )
    return replace(plan, mappings=replace(plan.mappings, mappings=changed))


def with_approximate_snap_persons(plan: SourcePlan) -> SourcePlan:
    """Pin the accepted persons quality, so no persons cell is score-eligible
    whatever the registry file says."""

    from evaluation_harness.contracts import MappingQuality

    return with_mapping(
        plan,
        "census-cps-asec-snap-persons",
        mapping_quality=MappingQuality.APPROXIMATE,
    )


def test_cps_asec_run_requires_score_eligibility_only_where_the_mapping_is_exact() -> None:
    from evaluation_harness.contracts import MappingQuality

    facts, plan, aligned_facts = anchor_surface()
    benefits = "census-cps-asec-snap-benefits"
    persons = "census-cps-asec-snap-persons"
    national = january_snap_fact("0100000US").fact_key
    national_persons = january_snap_fact("0100000US", SNAP_PERSONS).fact_key
    # The national benefits anchor stays executable, declared and benchmarked,
    # but its key is excluded from scoring.
    unscored = with_mapping(plan, benefits, unscored_fact_keys=frozenset({national}))

    # Approximate, as the registry has it: no score eligibility is asked.
    assert require_cps_asec_snap_anchors(
        facts, unscored, aligned_facts, income_year=2025
    ) == ()

    # Exact: the national benefits anchor must be score-eligible, and is not.
    # The approximate persons anchors pass.
    exact = with_mapping(unscored, benefits, mapping_quality=MappingQuality.EXACT)
    with pytest.raises(
        ValueError,
        match=r"monthly_participating_persons; usda_snap\.monthly_benefits: 1 of 52 "
        r"geographies have none: 0100000US \(0 scoreable of 1 facts\)\. The Chronicle",
    ):
        require_cps_asec_snap_anchors(facts, exact, aligned_facts, income_year=2025)

    # An exact persons mapping is held to the same rule.
    persons_exact = with_mapping(
        plan,
        persons,
        mapping_quality=MappingQuality.EXACT,
        unscored_fact_keys=frozenset({national_persons}),
    )
    with pytest.raises(
        ValueError,
        match=r"monthly_participating_persons; "
        r"usda_snap\.monthly_participating_persons: 1 of 52 geographies have none: "
        r"0100000US \(0 scoreable of 1 facts\)\. The Chronicle",
    ):
        require_cps_asec_snap_anchors(
            facts, persons_exact, aligned_facts, income_year=2025
        )

    # Both exact with nothing excluded: all 104 anchors are score-eligible and
    # returned, benefits first.
    both = with_mapping(
        with_mapping(plan, benefits, mapping_quality=MappingQuality.EXACT),
        persons,
        mapping_quality=MappingQuality.EXACT,
    )
    anchors = require_cps_asec_snap_anchors(facts, both, aligned_facts, income_year=2025)
    assert len(anchors) == 104
    assert anchors[0] == national
    assert set(anchors) == {fact.fact_key for fact in facts}


def test_cps_asec_run_requires_each_persons_anchor_to_be_declared() -> None:
    # Only the national persons cell loses its anchor declaration. It stays
    # executable and benchmarked, and no persons cell is score-eligible, so
    # only the declaration tells the gate it is not its group's anchor. The
    # benefits anchors all pass.
    facts, plan, aligned_facts = anchor_surface(
        unscored="0100000US", unscored_measure=SNAP_PERSONS
    )
    plan = with_approximate_snap_persons(plan)

    with pytest.raises(
        ValueError,
        match=r"monthly_participating_persons; "
        r"usda_snap\.monthly_participating_persons: 1 of 52 geographies have none: "
        r"0100000US \(0 scoreable of 1 facts\)\. The Chronicle",
    ):
        require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=2025)


def test_cps_asec_run_requires_the_explicit_state_list() -> None:
    facts, plan, aligned_facts = anchor_surface()
    source = replace(
        plan.source,
        geography_id_prefixes={"country": ("0100000US",), "state": ("0400000US",)},
    )

    with pytest.raises(ValueError, match="must list the 51 state geography IDs"):
        require_cps_asec_snap_anchors(
            facts, replace(plan, source=source), aligned_facts, income_year=2025
        )


def test_cps_asec_run_uses_the_release_its_integration_pins(monkeypatch) -> None:
    source = cps_asec_source()
    pinned = SimpleNamespace(
        source_id=source.source_id, dataset_version=source.dataset_version
    )
    builder_only = SimpleNamespace(
        source_id="census_cps_asec_2025", dataset_version="other"
    )
    monkeypatch.setattr(
        full_run_script, "CPS_ASEC_RELEASES", {2025: builder_only, 2026: pinned}
    )
    assert cps_asec_release_for(source) is pinned

    monkeypatch.setattr(
        full_run_script,
        "CPS_ASEC_RELEASES",
        {2026: replace_namespace(pinned, dataset_version="unreviewed")},
    )
    with pytest.raises(ValueError, match="but the pinned release is unreviewed"):
        cps_asec_release_for(source)


def replace_namespace(value: SimpleNamespace, **changes) -> SimpleNamespace:
    return SimpleNamespace(**{**vars(value), **changes})


def test_cps_asec_aggregates_flag_reaches_the_run(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        full_run_script, "run", lambda *args, **kwargs: calls.append((args, kwargs))
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_full_chronicle_evaluation.py",
            "--snapshot",
            "/data/snapshot",
            "--cps-asec-aggregates",
            "/data/cps-asec.parquet",
            "--output",
            "/data/run",
        ],
    )

    full_run_script.main()

    assert calls[0][1]["cps_asec_aggregates"] == Path("/data/cps-asec.parquet")


def test_cps_asec_aggregates_default_to_off(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        full_run_script, "run", lambda *args, **kwargs: calls.append((args, kwargs))
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_full_chronicle_evaluation.py", "--snapshot", "/s", "--output", "/o"],
    )

    full_run_script.main()

    assert calls[0][1]["cps_asec_aggregates"] is None


def test_cps_asec_aggregates_apply_only_to_the_us_registry(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="applies only to the US registry"):
        full_run_script.run(
            tmp_path / "snapshot",
            None,
            None,
            tmp_path / "run",
            jurisdictions=("BE",),
            cps_asec_aggregates=tmp_path / "cps-asec.parquet",
        )


def three_measure_snap_facts(*, drop: tuple[str, str, str] | None = None):
    """Twelve 2025 months of SNAP benefits, persons and households, nation and states."""

    source = cps_asec_source()
    states = source.geography_id_prefixes["state"]
    facts = []
    for measure in (SNAP_BENEFITS, SNAP_PERSONS, SNAP_HOUSEHOLDS):
        for month in (f"2025-{number:02d}" for number in range(1, 13)):
            for geography_id in ("0100000US", *states):
                if drop == (measure, geography_id, month):
                    continue
                value = Decimal(1000) * (len(states) if geography_id == "0100000US" else 1)
                facts.append(
                    replace(january_snap_fact(geography_id, measure, month), value=value)
                )
    return tuple(facts)


def cps_asec_overview():
    from evaluation_harness.integration import load_integration_overview

    return load_integration_overview(CPS_ASEC_INTEGRATION / "overview.yaml")


def test_cps_asec_run_fails_closed_without_one_snap_persons_month() -> None:
    from evaluation_harness.cps_asec_alignments import cps_asec_source_plan

    overview = cps_asec_overview()
    mappings = MappingRegistry.from_yaml(CPS_ASEC_INTEGRATION / "mappings.yaml")
    facts = three_measure_snap_facts(drop=(SNAP_PERSONS, "0400000US48", "2025-07"))
    # The plan still compiles: other groups are complete.
    plan, aligned_facts = cps_asec_source_plan(
        overview, mappings, facts, require_fns_alignments=True
    )

    # Texas loses its persons group, and the nation its 51-state persons sum.
    with pytest.raises(
        ValueError,
        match=r"monthly_participating_persons: 2 of 52 geographies have none: "
        r"0100000US \(0 scoreable of 1 facts\), 0400000US48 \(0 scoreable of 1 facts\)",
    ):
        require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=2025)


def test_cps_asec_summary_counts_declared_anchors_and_scored_cells() -> None:
    from evaluation_harness.cps_asec_alignments import cps_asec_source_plan
    from evaluation_harness.full_run import build_full_capability_matrix

    overview = cps_asec_overview()
    mappings = MappingRegistry.from_yaml(CPS_ASEC_INTEGRATION / "mappings.yaml")
    facts = three_measure_snap_facts()
    compiled = cps_asec_source_plan(overview, mappings, facts, require_fns_alignments=True)
    plan, aligned_facts = compiled
    anchors = require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=2025)
    capabilities = build_full_capability_matrix(facts, [plan], snapshot_id="test")

    summary = full_run_script.cps_asec_period_alignment_summary(
        plan, aligned_facts, anchors, capabilities, compiled.diagnostics
    )

    # 52 January anchors are declared for each of the three measures, but no
    # SNAP mapping is exact after the 2026-11-30 audit (benefits and persons
    # are approximate, households unmapped), so no cell is score-eligible.
    assert summary["declaration_count"] == 3 * 52 * 12
    assert summary["declared_anchor_count"] == 156
    assert summary["score_eligible_cell_count"] == 0
    assert summary["fns_snap_anchor_fact_keys"] == []
    assert summary["alignment_model_counts"] == {"fns_monthly_calendar_year": 1872}
    diagnostics = summary["compiler_diagnostics"]
    assert diagnostics["fns_monthly_calendar_year"]["declared_anchor_count"] == 156
    assert diagnostics["score_eligible_cell_count"] == 0
    assert "score_eligible_anchor_count" not in diagnostics["fns_monthly_calendar_year"]


@pytest.mark.parametrize(
    ("mapping_id", "measure"),
    [
        # The survey credits the interview state, FNS the issuing state.
        ("census-cps-asec-snap-benefits", SNAP_BENEFITS),
        # The construction assumes full-month coverage of every covered person.
        ("census-cps-asec-snap-persons", SNAP_PERSONS),
    ],
)
def test_cps_asec_snap_anchors_are_shown_unscored_but_still_gated(
    mapping_id: str, measure: str
) -> None:
    from evaluation_harness.contracts import CapabilityStatus, MappingQuality
    from evaluation_harness.cps_asec_alignments import cps_asec_source_plan
    from evaluation_harness.full_run import build_full_capability_matrix

    overview = cps_asec_overview()
    mappings = MappingRegistry.from_yaml(CPS_ASEC_INTEGRATION / "mappings.yaml")
    facts = three_measure_snap_facts()
    plan, aligned_facts = cps_asec_source_plan(
        overview, mappings, facts, require_fns_alignments=True
    )
    capabilities = build_full_capability_matrix(facts, [plan], snapshot_id="test")
    benchmarked = {row.source_fact_key for row in aligned_facts}
    rows = [row for row in capabilities if row.mapping_id == mapping_id]

    # The mapping is approximate: every month of the nation and 51 states is
    # executed against its calendar-2025 benchmark, and none is scored.
    assert len(rows) == 52 * 12
    for row in rows:
        assert row.mapping_quality is MappingQuality.APPROXIMATE
        assert row.status is CapabilityStatus.PROJECTED
        assert row.query is not None
        assert row.fact_key in benchmarked
        assert row.score_eligible is False
    # The complete snapshot passes the gate with no score-eligible anchor.
    assert require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=2025) == ()

    # Unscored, the anchors are still required: without Texas's July fact of
    # this measure, the Texas and national anchors are gone.
    incomplete = three_measure_snap_facts(drop=(measure, "0400000US48", "2025-07"))
    plan, aligned_facts = cps_asec_source_plan(overview, mappings, incomplete)
    with pytest.raises(
        ValueError,
        match=rf"{measure.split('.')[1]}: 2 of 52 geographies have none: "
        r"0100000US \(0 scoreable of 1 facts\), 0400000US48 \(0 scoreable of 1 facts\)",
    ):
        require_cps_asec_snap_anchors(incomplete, plan, aligned_facts, income_year=2025)
