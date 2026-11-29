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


def january_snap_benefit_fact(geography_id: str) -> FactContract:
    return FactContract(
        fact_key=f"ledger.aggregate_fact.v2:snap-jan-{geography_id}",
        source="usda_snap",
        jurisdiction="US",
        period=TypedPeriod.parse("month:2025-01"),
        geography_level="country" if geography_id == "0100000US" else "state",
        geography_id=geography_id,
        entity="government",
        measure="usda_snap.monthly_benefits",
        unit="usd",
        value=Decimal("1000"),
        dimensions={},
        universe_constraints=(
            {"domain": "supplemental_nutrition_assistance_program"},
        ),
        provenance_class="administrative",
    )


def anchor_surface(*, missing: str | None = None, unscored: str | None = None):
    source = cps_asec_source()
    geographies = ("0100000US", *source.geography_id_prefixes["state"])
    facts = tuple(
        january_snap_benefit_fact(geography_id)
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
            score_eligible=fact.geography_id != unscored,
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

    assert len(anchors) == 52
    assert anchors[0] == "ledger.aggregate_fact.v2:snap-jan-0100000US"


def test_cps_asec_run_fails_closed_without_a_state_anchor() -> None:
    facts, plan, aligned_facts = anchor_surface(missing="0400000US01")

    with pytest.raises(ValueError, match=r"0400000US01 \(0 scoreable of 0 facts\)"):
        require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=2025)


def test_cps_asec_run_fails_closed_on_a_snapshot_without_fns_months() -> None:
    _facts, plan, _aligned_facts = anchor_surface()

    with pytest.raises(ValueError, match="52 of 52 geographies have none"):
        require_cps_asec_snap_anchors((), plan, (), income_year=2025)


def test_cps_asec_run_rejects_an_unscored_or_unbenchmarked_anchor() -> None:
    facts, plan, aligned_facts = anchor_surface(unscored="0100000US")
    with pytest.raises(ValueError, match=r"0100000US \(0 scoreable of 1 facts\)"):
        require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=2025)

    facts, plan, aligned_facts = anchor_surface()
    with pytest.raises(ValueError, match=r"0400000US56 \(0 scoreable of 1 facts\)"):
        require_cps_asec_snap_anchors(
            facts, plan, aligned_facts[:-1], income_year=2025
        )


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
