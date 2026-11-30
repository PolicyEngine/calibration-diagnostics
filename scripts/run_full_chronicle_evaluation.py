"""Classify and execute the full pinned Chronicle snapshot for approved adapters."""

from __future__ import annotations

import argparse
import gc
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from evaluation_harness.adapters.acs_pums import ACSPUMSRunner, execute_acs_pums
from evaluation_harness.adapters.cps_asec import (
    RELEASES as CPS_ASEC_RELEASES,
    CPSASECRunner,
    execute_cps_asec,
)
from evaluation_harness.adapters.precomputed_checkpoint import (
    MAPPING_RELEASE as PRECOMPUTED_MAPPING_RELEASE,
    PrecomputedCheckpoint,
    load_precomputed_checkpoint,
    materialize_precomputed_checkpoint_results,
    precomputed_checkpoint_capability_specs,
)
from evaluation_harness.adapters.microcosm import (
    MICROCOSM_RELEASE,
    MicrocosmRelease,
    MicrocosmPolicyEngineRunner,
    resolve_release_calibration_diagnostics,
    verify_release_calibration_diagnostics,
    verify_release_dataset,
)
from evaluation_harness.adapters.taxcalc_cps import TaxCalcCPSRunner
from evaluation_harness.contracts import CalibrationExposure, SourceType
from evaluation_harness.cps_asec_alignments import (
    cps_asec_source_plan,
    require_cps_asec_snap_anchors,
)
from evaluation_harness.execution import build_run_groups, execute_groups
from evaluation_harness.full_run import (
    SourcePlan,
    build_full_capability_matrix,
    build_run_summary,
    build_scored_results,
    exclude_facts_with_geography_ids,
    load_snapshot_facts,
    scope_facts_to_jurisdictions,
)
from evaluation_harness.frontend_bundle import publish_frontend_bundle
from evaluation_harness.integration import load_integration_overview
from evaluation_harness.mappings import MappingRegistry
from evaluation_harness.microcosm_aging import (
    MicrocosmAgingPolicy,
    transform_chronicle_facts_to_microcosm_year,
    transform_chronicle_facts_to_microcosm_years,
)
from evaluation_harness.microcosm_age_topcodes import (
    build_cps_asec_age_topcode_comparisons,
)
from evaluation_harness.microcosm_bea_wages import (
    transform_chronicle_bea_wage_facts,
)
from evaluation_harness.microcosm_old_cd import load_old_cd_assignments
from evaluation_harness.microcosm_release import (
    BELGIUM_MICROCOSM_REPOSITORY,
    ResolvedMicrocosmRelease,
    resolve_microcosm_release,
)
from evaluation_harness.microcosm_release_targets import (
    compile_release_target_alignments,
    materialize_release_target_results,
    release_target_capability_specs,
)
from evaluation_harness.publisher import publish_run
from evaluation_harness.planner import EvaluationSourceManifest
from evaluation_harness.yale_reconstruction_checkpoint import (
    ESTIMATE_BASIS as YALE_ESTIMATE_BASIS,
    load_yale_reconstruction_checkpoint,
    materialize_yale_reconstruction_results,
    yale_checkpoint_capability_specs,
)


ROOT = Path(__file__).resolve().parents[1]
MICROCOSM_INTEGRATION = ROOT / "integrations" / "microcosm_policyengine_us"
CPS_INTEGRATION = ROOT / "integrations" / "taxcalc_cps"
ACS_PUMS_INTEGRATION = ROOT / "integrations" / "census_acs_pums"
CPS_ASEC_INTEGRATION = ROOT / "integrations" / "census_cps_asec_2026"
YALE_INTEGRATION = ROOT / "integrations" / "yale_reconstruction"
YALE_RECONSTRUCTION = (
    ROOT
    / "frontend"
    / "lib"
    / "microcosm"
    / "external-datasets"
    / "yale-national-2024.json"
)
EVALUATION_JURISDICTIONS = frozenset({"US"})
EVALUATION_EXCLUDED_GEOGRAPHY_IDS = frozenset(
    {
        # The pinned Microcosm population has no Guam or US Virgin Islands
        # households. Chronicle labels these SNAP rows with jurisdiction=US,
        # so geography IDs are the authoritative scope boundary.
        "0400000US66",
        "0400000US78",
    }
)

BE_SOURCE_IDS = (
    "microcosm_be_v04_axiom",
    "microcosm_be_v04_euromod",
    "euromod_be2025_jrc_silc",
)
SOURCE_PLAN_REGISTRY = {
    "US": (
        "populace_us_policyengine_us_2024",
        "taxcalc_public_cps_2024",
        "yale_reconstruction_2024",
        "census_acs_pums_2024",
    ),
    "BE": BE_SOURCE_IDS,
}
# Sources a jurisdiction's run adds only when their local inputs are given.
# Raw CPS ASEC needs --cps-asec-aggregates and a snapshot with the FNS monthly
# SNAP facts for its income year.
OPTIONAL_SOURCE_PLAN_REGISTRY = {
    "US": ("census_cps_asec_2026",),
}


@dataclass(frozen=True)
class AuthenticatedMicrocosmInputs:
    dataset_path: Path
    calibration_diagnostics_path: Path
    dataset_sha256: str
    calibration_diagnostics_sha256: str


def authenticate_microcosm_inputs(
    dataset_path: Path,
    calibration_diagnostics_path: Path | None,
    *,
    release: MicrocosmRelease = MICROCOSM_RELEASE,
) -> AuthenticatedMicrocosmInputs:
    """Authenticate local inputs before they can inherit a release identity."""

    dataset = verify_release_dataset(dataset_path, release)
    diagnostics = (
        verify_release_calibration_diagnostics(
            calibration_diagnostics_path,
            release,
        )
        if calibration_diagnostics_path is not None
        else resolve_release_calibration_diagnostics(release, dataset.parent)
    )
    diagnostics_sha256 = release.calibration_diagnostics_sha256
    if diagnostics_sha256 is None:  # guarded by the verifier, retained for typing
        raise ValueError("Microcosm release does not pin calibration diagnostics")
    return AuthenticatedMicrocosmInputs(
        dataset_path=dataset,
        calibration_diagnostics_path=diagnostics,
        dataset_sha256=release.dataset_sha256,
        calibration_diagnostics_sha256=diagnostics_sha256,
    )


def _source_counts(capabilities, source_id: str) -> dict[str, int]:
    return dict(
        sorted(
            Counter(
                row.status.value
                for row in capabilities
                if row.source_id == source_id
            ).items()
        )
    )


def cps_asec_release_for(source: EvaluationSourceManifest):
    """Return the one pinned CPS ASEC release that an integration declares."""

    matches = [
        release
        for release in CPS_ASEC_RELEASES.values()
        if release.source_id == source.source_id
    ]
    if len(matches) != 1:
        raise ValueError(
            f"expected one pinned CPS ASEC release for {source.source_id}, "
            f"found {len(matches)}"
        )
    release = matches[0]
    if release.dataset_version != source.dataset_version:
        raise ValueError(
            f"integration {source.source_id} declares {source.dataset_version}, "
            f"but the pinned release is {release.dataset_version}"
        )
    return release


def cps_asec_period_alignment_summary(
    plan: SourcePlan,
    aligned_facts,
    anchor_fact_keys,
    capabilities,
    compiler_diagnostics,
) -> dict:
    """The run summary's account of the Raw CPS ASEC period alignments."""

    return {
        "declaration_count": len(plan.alignments),
        # Every January alignment the compiler declares, SNAP households
        # included, whether or not a mapping scores its measure.
        "declared_anchor_count": sum(
            declaration.score_eligible for declaration in plan.alignments
        ),
        # The cells this run scores after mapping: FNS anchors of exactly
        # mapped measures plus the native-period exact cells. Zero since the
        # 2026-11-30 definitional audit, which left no CPS ASEC mapping exact.
        "score_eligible_cell_count": sum(
            row.score_eligible
            for row in capabilities
            if row.source_id == plan.source.source_id
        ),
        "aligned_fact_count": len(aligned_facts),
        "alignment_model_counts": dict(
            sorted(Counter(row.alignment_model for row in aligned_facts).items())
        ),
        # The score-eligible January SNAP anchors, those of an exactly mapped
        # measure: none while both SNAP mappings are approximate. The gate
        # still required every benefits and persons anchor, nation and states.
        "fns_snap_anchor_fact_keys": list(anchor_fact_keys),
        "compiler_diagnostics": compiler_diagnostics,
    }


def _run_us(
    snapshot: Path,
    microcosm_dataset: Path,
    acs_pums_aggregates: Path,
    output: Path,
    microcosm_calibration_diagnostics: Path | None = None,
    microcosm_old_cd_assignments: Path | None = None,
    *,
    cps_asec_aggregates: Path | None = None,
) -> dict:
    authenticated_microcosm = authenticate_microcosm_inputs(
        microcosm_dataset,
        microcosm_calibration_diagnostics,
    )
    microcosm_dataset = authenticated_microcosm.dataset_path
    diagnostics_path = authenticated_microcosm.calibration_diagnostics_path
    snapshot_facts, snapshot_manifest = load_snapshot_facts(snapshot)
    jurisdiction_facts = scope_facts_to_jurisdictions(
        snapshot_facts, EVALUATION_JURISDICTIONS
    )
    facts = exclude_facts_with_geography_ids(
        jurisdiction_facts, EVALUATION_EXCLUDED_GEOGRAPHY_IDS
    )
    snapshot_id = snapshot_manifest["snapshot_id"]
    print(
        f"Loaded {len(facts):,} US facts from immutable snapshot {snapshot_id}; "
        f"excluded {len(snapshot_facts) - len(jurisdiction_facts):,} non-US facts "
        f"and {len(jurisdiction_facts) - len(facts):,} explicitly out-of-scope "
        "territory facts.",
        flush=True,
    )

    microcosm_overview = load_integration_overview(
        MICROCOSM_INTEGRATION / "overview.yaml"
    )
    cps_overview = load_integration_overview(CPS_INTEGRATION / "overview.yaml")
    acs_pums_overview = load_integration_overview(
        ACS_PUMS_INTEGRATION / "overview.yaml"
    )
    yale_overview = load_integration_overview(YALE_INTEGRATION / "overview.yaml")
    cps_asec_overview = (
        load_integration_overview(CPS_ASEC_INTEGRATION / "overview.yaml")
        if cps_asec_aggregates is not None
        else None
    )
    for overview in (
        microcosm_overview,
        cps_overview,
        acs_pums_overview,
        yale_overview,
        *((cps_asec_overview,) if cps_asec_overview is not None else ()),
    ):
        if overview.chronicle_snapshot_id != snapshot_id:
            raise ValueError(
                f"integration {overview.integration_id} was reviewed against "
                f"{overview.chronicle_snapshot_id}, not {snapshot_id}"
            )

    cps_asec_plan: SourcePlan | None = None
    cps_asec_release = None
    cps_asec_alignment_diagnostics: dict | None = None
    cps_asec_aligned_facts: tuple = ()
    cps_asec_anchor_fact_keys: tuple[str, ...] = ()
    if cps_asec_overview is not None:
        if (
            cps_asec_overview.source.source_id
            not in OPTIONAL_SOURCE_PLAN_REGISTRY["US"]
        ):
            raise ValueError(
                f"{cps_asec_overview.source.source_id} is not a registered "
                "optional US source"
            )
        if not cps_asec_aggregates.is_file():
            raise FileNotFoundError(
                f"CPS ASEC aggregate file does not exist: {cps_asec_aggregates}"
            )
        cps_asec_release = cps_asec_release_for(cps_asec_overview.source)
        cps_asec_compiled = cps_asec_source_plan(
            cps_asec_overview,
            MappingRegistry.from_yaml(CPS_ASEC_INTEGRATION / "mappings.yaml"),
            facts,
        )
        cps_asec_plan, cps_asec_aligned_facts = cps_asec_compiled
        cps_asec_aligned_facts = tuple(cps_asec_aligned_facts)
        cps_asec_alignment_diagnostics = cps_asec_compiled.diagnostics
        cps_asec_anchor_fact_keys = require_cps_asec_snap_anchors(
            facts,
            cps_asec_plan,
            cps_asec_aligned_facts,
            income_year=int(cps_asec_overview.alignment_policy["income_year"]),
        )
        print(
            f"Compiled {len(cps_asec_plan.alignments):,} raw CPS ASEC period "
            "alignments; every January FNS SNAP benefits and persons anchor, "
            "nation and 51 states, is executable and benchmarked, and "
            f"{len(cps_asec_anchor_fact_keys)} of them are score-eligible.",
            flush=True,
        )

    aging_policy = MicrocosmAgingPolicy.from_facts(
        facts,
        release_diagnostics_path=diagnostics_path,
    )
    source_years = tuple(
        int(year) for year in microcosm_overview.alignment_policy["source_years"]
    )
    build_year = int(microcosm_overview.alignment_policy["build_year"])
    aging_results = transform_chronicle_facts_to_microcosm_years(
        facts,
        aging_policy,
        source_years=source_years,
        build_year=build_year,
    )
    release_target_alignments = compile_release_target_alignments(
        facts,
        diagnostics_path,
        source_id=microcosm_overview.source.source_id,
        release_id=MICROCOSM_RELEASE.release_id,
    )
    bea_wage_transformations = transform_chronicle_bea_wage_facts(
        facts,
        source_id=microcosm_overview.source.source_id,
    )
    taxcalc_bea_wage_transformations = transform_chronicle_bea_wage_facts(
        facts,
        source_id=cps_overview.source.source_id,
        national_calibration_exposure=(
            CalibrationExposure.EXTERNAL_VALIDATION
        ),
    )
    acs_pums_bea_wage_transformations = transform_chronicle_bea_wage_facts(
        facts,
        source_id=acs_pums_overview.source.source_id,
        national_calibration_exposure=(
            CalibrationExposure.EXTERNAL_VALIDATION
        ),
    )
    age_topcode_comparisons = build_cps_asec_age_topcode_comparisons(
        facts,
        source_id=microcosm_overview.source.source_id,
    )
    exact_release_fact_keys = {
        row.source_fact_key for row in release_target_alignments.aligned_facts
    }
    release_target_fact_keys = exact_release_fact_keys | set(
        release_target_alignments.native_target_fact_keys
    )
    calibration_exposures = {
        fact.fact_key: CalibrationExposure.EXTERNAL_VALIDATION for fact in facts
    }
    calibration_exposures.update(
        {
            fact_key: CalibrationExposure.DIRECT_CALIBRATION_TARGET
            for fact_key in release_target_fact_keys
        }
    )
    calibration_exposures.update(
        {
            declaration.fact_key: declaration.calibration_exposure
            for declaration in bea_wage_transformations.declarations
            if declaration.fact_key is not None
            and declaration.calibration_exposure is not None
        }
    )
    comparable_aging = tuple(
        row
        for row in aging_results
        if row.comparable and row.source_fact.fact_key not in exact_release_fact_keys
    )
    aligned_facts = tuple(
        [
            *release_target_alignments.aligned_facts,
            *(row.to_aligned_fact() for row in comparable_aging),
            *bea_wage_transformations.aligned_facts,
            *taxcalc_bea_wage_transformations.aligned_facts,
            *acs_pums_bea_wage_transformations.aligned_facts,
            *age_topcode_comparisons.aligned_facts,
        ]
    )
    yale_checkpoint = load_yale_reconstruction_checkpoint(
        YALE_RECONSTRUCTION,
        YALE_INTEGRATION / "checkpoint_mappings.json",
    )
    microcosm_plan = SourcePlan(
        source=microcosm_overview.source,
        mappings=MappingRegistry.from_yaml(MICROCOSM_INTEGRATION / "mappings.yaml"),
        alignments=tuple(
            [
                *release_target_alignments.declarations,
                *bea_wage_transformations.declarations,
                *age_topcode_comparisons.declarations,
                *(
                    row.to_alignment_declaration(microcosm_overview.source.source_id)
                    for row in comparable_aging
                ),
            ]
        ),
        calibration_exposures=calibration_exposures,
        precomputed_capabilities=release_target_capability_specs(
            release_target_alignments,
            source_id=microcosm_overview.source.source_id,
            population_period=microcosm_overview.source.population_period,
            policy_period=microcosm_overview.source.policy_period,
        ),
    )
    cps_plan = SourcePlan(
        source=cps_overview.source,
        mappings=MappingRegistry.from_yaml(CPS_INTEGRATION / "mappings.yaml"),
        alignments=taxcalc_bea_wage_transformations.declarations,
    )
    acs_pums_plan = SourcePlan(
        source=acs_pums_overview.source,
        mappings=MappingRegistry.from_yaml(
            ACS_PUMS_INTEGRATION / "mappings.yaml"
        ),
        alignments=acs_pums_bea_wage_transformations.declarations,
    )
    yale_plan = SourcePlan(
        source=yale_overview.source,
        mappings=MappingRegistry.from_yaml(YALE_INTEGRATION / "mappings.yaml"),
        precomputed_capabilities=yale_checkpoint_capability_specs(
            facts,
            yale_checkpoint,
            aligned_facts=aligned_facts,
            source=yale_overview.source,
        ),
    )
    plans = [microcosm_plan, cps_plan, yale_plan, acs_pums_plan]
    if cps_asec_plan is not None:
        plans.append(cps_asec_plan)
    capabilities = build_full_capability_matrix(
        facts,
        plans,
        snapshot_id=snapshot_id,
    )
    capabilities, release_target_results = materialize_release_target_results(
        capabilities,
        release_target_alignments,
        source_id=microcosm_plan.source.source_id,
        dataset_version=MICROCOSM_RELEASE.release_id,
        model_version=MICROCOSM_RELEASE.model_version,
        population_period=microcosm_plan.source.population_period,
        policy_period=microcosm_plan.source.policy_period,
    )
    capabilities, yale_results = materialize_yale_reconstruction_results(
        capabilities,
        facts,
        yale_checkpoint,
        aligned_facts=aligned_facts,
        source=yale_plan.source,
    )
    expected_capabilities = len(facts) * len(plans)
    if len(capabilities) != expected_capabilities:
        raise RuntimeError(
            f"classification produced {len(capabilities)} cells, "
            f"expected {expected_capabilities}"
        )
    print(
        "Classified every fact/source pair: "
        + json.dumps(
            {
                plan.source.source_id: _source_counts(
                    capabilities, plan.source.source_id
                )
                for plan in plans
            },
            sort_keys=True,
        ),
        flush=True,
    )

    microcosm_capabilities = tuple(
        row
        for row in capabilities
        if row.source_id == microcosm_plan.source.source_id
    )
    microcosm_groups = build_run_groups(microcosm_capabilities)
    print(
        f"Executing {sum(len(group.fact_keys) for group in microcosm_groups):,} "
        f"Microcosm/PolicyEngine capability cells in {len(microcosm_groups)} groups.",
        flush=True,
    )
    old_cd_path = microcosm_old_cd_assignments
    if old_cd_path is None:
        old_cd_path = microcosm_dataset.with_name(
            "old_congressional_district_assignments.csv"
        )
    old_cd_assignments = load_old_cd_assignments(old_cd_path)
    microcosm_runner = MicrocosmPolicyEngineRunner(
        dataset_path=microcosm_dataset,
        old_congressional_district_assignments=old_cd_assignments,
    )
    microcosm_results = tuple(
        [
            *release_target_results,
            *execute_groups(
                microcosm_groups,
                microcosm_capabilities,
                {microcosm_plan.source.source_id: microcosm_runner},
            ),
        ]
    )
    del microcosm_runner
    gc.collect()
    print(f"Completed {len(microcosm_results):,} Microcosm estimates.", flush=True)

    cps_capabilities = tuple(
        row for row in capabilities if row.source_id == cps_plan.source.source_id
    )
    cps_groups = build_run_groups(cps_capabilities)
    print(
        f"Executing {sum(len(group.fact_keys) for group in cps_groups):,} "
        f"Public CPS + Tax-Calculator capability cells in {len(cps_groups)} groups.",
        flush=True,
    )
    cps_runner = TaxCalcCPSRunner()
    cps_results = execute_groups(
        cps_groups,
        cps_capabilities,
        {cps_plan.source.source_id: cps_runner},
    )
    del cps_runner
    gc.collect()
    print(f"Completed {len(cps_results):,} CPS estimates.", flush=True)

    print(
        f"Loaded {len(yale_results):,} precomputed Yale reconstruction estimates.",
        flush=True,
    )

    acs_pums_capabilities = tuple(
        row
        for row in capabilities
        if row.source_id == acs_pums_plan.source.source_id
    )
    acs_pums_groups = build_run_groups(acs_pums_capabilities)
    print(
        f"Executing {sum(len(group.fact_keys) for group in acs_pums_groups):,} "
        f"raw ACS PUMS capability cells in {len(acs_pums_groups)} groups.",
        flush=True,
    )
    acs_pums_runner = ACSPUMSRunner(acs_pums_aggregates)
    acs_pums_input_manifest = acs_pums_runner.input_manifest
    acs_pums_results = execute_acs_pums(
        acs_pums_groups,
        acs_pums_capabilities,
        acs_pums_runner,
    )
    del acs_pums_runner
    gc.collect()
    print(f"Completed {len(acs_pums_results):,} raw ACS estimates.", flush=True)

    cps_asec_results: tuple = ()
    cps_asec_input_manifest: dict | None = None
    if cps_asec_plan is not None:
        cps_asec_capabilities = tuple(
            row
            for row in capabilities
            if row.source_id == cps_asec_plan.source.source_id
        )
        cps_asec_groups = build_run_groups(cps_asec_capabilities)
        print(
            f"Executing {sum(len(group.fact_keys) for group in cps_asec_groups):,} "
            f"raw CPS ASEC capability cells in {len(cps_asec_groups)} groups.",
            flush=True,
        )
        cps_asec_runner = CPSASECRunner(cps_asec_aggregates, cps_asec_release)
        cps_asec_input_manifest = cps_asec_runner.input_manifest
        cps_asec_results = execute_cps_asec(
            cps_asec_groups,
            cps_asec_capabilities,
            cps_asec_runner,
        )
        del cps_asec_runner
        gc.collect()
        print(
            f"Completed {len(cps_asec_results):,} raw CPS ASEC estimates.",
            flush=True,
        )
        # The Yale surface above uses only the Microcosm alignments; the CPS
        # ASEC alignments join the published set for scoring.
        aligned_facts = tuple([*aligned_facts, *cps_asec_aligned_facts])

    results = tuple(
        [
            *microcosm_results,
            *cps_results,
            *yale_results,
            *acs_pums_results,
            *cps_asec_results,
        ]
    )
    scores = build_scored_results(facts, capabilities, results, aligned_facts)
    summary = build_run_summary(facts, capabilities, results, scores)
    summary["evaluation_scope"] = {
        "jurisdictions": sorted(EVALUATION_JURISDICTIONS),
        "source_snapshot_fact_count": len(snapshot_facts),
        "included_fact_count": len(facts),
        "excluded_fact_count": len(snapshot_facts) - len(facts),
        "excluded_non_us_fact_count": len(snapshot_facts) - len(jurisdiction_facts),
        "excluded_geography_ids": sorted(EVALUATION_EXCLUDED_GEOGRAPHY_IDS),
        "excluded_geography_fact_count": len(jurisdiction_facts) - len(facts),
    }
    summary["microcosm_prior_years_to_2024_alignment"] = {
        "policy": "Exact Microcosm cbo_growth_factor_aging@1.2.0 semantics",
        "observed_years": list(source_years),
        "evaluation_year": build_year,
        "fact_count": len(aging_results),
        "comparable_count": (
            len(release_target_alignments.aligned_facts)
            + len(comparable_aging)
        ),
        "exact_release_target_count": len(
            release_target_alignments.aligned_facts
        ),
        "fallback_policy_count": len(comparable_aging),
        "fallback_policy_status_counts": dict(
            sorted(Counter(row.status.value for row in aging_results).items())
        ),
        "fallback_factor_basis_counts": dict(
            sorted(
                Counter(
                    row.factor_basis
                    for row in comparable_aging
                    if row.factor_basis != "not_applicable"
                ).items()
            )
        ),
        "benchmark_basis": (
            "Direct build targets use their exact compiled release values. Other "
            "executable rows use the pinned aging policy. Both retain each "
            "prior-year observed value."
        ),
    }
    summary["microcosm_exact_release_targets"] = {
        "release_id": MICROCOSM_RELEASE.release_id,
        "dataset_sha256": authenticated_microcosm.dataset_sha256,
        "diagnostics_sha256": (
            authenticated_microcosm.calibration_diagnostics_sha256
        ),
        "compiled_target_count": release_target_alignments.target_count,
        "cross_period_fact_count": release_target_alignments.matched_fact_count,
        "native_period_fact_count": len(
            release_target_alignments.native_target_fact_keys
        ),
        "rejected_match_count": len(release_target_alignments.rejected_matches),
        "final_estimate_result_count": sum(
            row.estimate_basis == "microcosm_release_final_estimate"
            for row in microcosm_results
        ),
        "estimate_basis": "microcosm_release_final_estimate",
        "benchmark_basis": (
            "Cross-period Chronicle facts that were direct targets in the pinned "
            "Microcosm build use the exact compiled target values and recorded "
            "aging/uprating lineage from that release."
        ),
        "estimate_interpretation": (
            "Direct targets use the exact post-calibration final_estimate stored "
            "in the pinned release diagnostics. Chronicle holdouts are still "
            "executed from the HDF5 population and PolicyEngine-US model."
        ),
    }
    summary["microcosm_bea_wage_benchmarks"] = {
        "transformation": "BEA state wages residence-adjusted and scaled to NIPA",
        "archived_policyengine_us_data_pr": 1034,
        "archived_policyengine_us_data_commit": (
            "af806026d0885e15275593f5ea42aa74937ff9af"
        ),
        "state_fact_count": bea_wage_transformations.state_count,
        "national_fact_count": 1,
        "transformed_fact_count": len(
            bea_wage_transformations.aligned_facts
        ),
        "input_fact_count": len(bea_wage_transformations.input_fact_keys),
        "national_wage_total": str(bea_wage_transformations.national_total),
        "national_scaling_factor": str(
            bea_wage_transformations.scale_factor
        ),
        "state_calibration_exposure": "external_validation",
        "national_calibration_exposure": "direct_calibration_target",
        "benchmark_basis": (
            "Chronicle place-of-work wages transformed to residence basis using "
            "Chronicle supplements, social-insurance contributions, and residence "
            "adjustments; state values are then scaled to the archived 2024 BEA "
            "NIPA national wage target."
        ),
    }
    summary["microcosm_cps_asec_age_topcodes"] = {
        "source_variable": "A_AGE",
        "age_80_code_represents": "80-84",
        "age_80_84_input_fact_count": 5,
        "age_80_84_independent_score_count": 1,
        "age_80_84_benchmark": str(
            age_topcode_comparisons.age_80_84_benchmark
        ),
        "age_85_code_represents": "85+",
        "age_85_plus_fact_key": (
            age_topcode_comparisons.age_85_plus_fact_key
        ),
        "benchmark_basis": (
            "CPS ASEC public-use code 80 is compared once with the sum of "
            "Chronicle single-year ages 80 through 84. Code 85 is compared "
            "with Chronicle's existing age-85-plus fact."
        ),
    }
    summary["microcosm_old_congressional_district_geography"] = {
        "assignment_file": str(old_cd_path),
        "assigned_block_count": len(old_cd_assignments),
        "chronicle_geography_prefix": "5001700US",
        "method": (
            "Exact household-block assignment to 117th-Congress districts using "
            "official Census 2020 Block Assignment Files."
        ),
        "calibration_interpretation": (
            "The pinned release did not activate congressional-district facts as "
            "hard targets; these results are out-of-sample validation."
        ),
    }
    aging_2023 = transform_chronicle_facts_to_microcosm_year(
        facts,
        aging_policy,
        source_year=2023,
        build_year=build_year,
    )
    exact_release_2023 = tuple(
        row
        for row in release_target_alignments.aligned_facts
        if row.observed_period.value.split("-", 1)[0] == "2023"
    )
    comparable_2023 = tuple(
        row
        for row in aging_2023
        if row.comparable and row.source_fact.fact_key not in exact_release_fact_keys
    )
    summary["microcosm_2023_to_2024_alignment"] = {
        "policy": "Exact Microcosm cbo_growth_factor_aging@1.2.0 semantics",
        "observed_year": 2023,
        "evaluation_year": build_year,
        "fact_count": len(aging_2023),
        "comparable_count": len(exact_release_2023) + len(comparable_2023),
        "exact_release_target_count": len(exact_release_2023),
        "fallback_policy_count": len(comparable_2023),
        "fallback_policy_status_counts": dict(
            sorted(Counter(row.status.value for row in aging_2023).items())
        ),
        "fallback_factor_basis_counts": dict(
            sorted(
                Counter(
                    row.factor_basis
                    for row in comparable_2023
                    if row.factor_basis != "not_applicable"
                ).items()
            )
        ),
        "benchmark_basis": (
            "Direct build targets use their exact compiled release values. Other "
            "executable rows use the pinned aging policy, while retaining the "
            "observed 2023 value."
        ),
    }
    summary["acs_pums_2024_inputs"] = {
        **acs_pums_input_manifest,
        "interpretation": (
            "Native 2024 public-use ACS PUMS. Published ACS and Population "
            "Estimates comparisons are related to the survey weighting "
            "surface; population projections and BEA wages are external "
            "validation."
        ),
        "uncertainty": (
            "Every estimate carries SDR standard error and 90 percent margin "
            "of error from all 80 PUMS replicate weights."
        ),
        "bea_wage_benchmarks": {
            "transformation": (
                "BEA state wages residence-adjusted and scaled to NIPA"
            ),
            "state_fact_count": (
                acs_pums_bea_wage_transformations.state_count
            ),
            "national_regional_fact_count": 1,
            "national_nipa_fact_count": 1,
            "calibration_exposure": "external_validation",
            "national_wage_total": str(
                acs_pums_bea_wage_transformations.national_total
            ),
            "national_scaling_factor": str(
                acs_pums_bea_wage_transformations.scale_factor
            ),
        },
    }
    if cps_asec_plan is not None:
        summary["cps_asec_2026_inputs"] = {
            **cps_asec_input_manifest,
            "interpretation": (
                "Native public-use CPS ASEC 2026 (income year 2025). A mapping "
                "is scored only when it is exact: the same quantity for the "
                "same period, with the survey universe as the only "
                "difference. After the 2026-11-30 definitional audit no "
                "mapping is exact, so no cell is scored; every mapped cell is "
                "executed and published with its error. SNAP benefits differ "
                "in attribution (the survey credits the interview state, FNS "
                "the issuing state, inferred, and the national benchmark leaves out "
                "SNAP that Guam or the US Virgin Islands issued to people "
                "living in a state by the interview, inferred and at most "
                "0.22%); SNAP persons assume "
                "every covered person was covered in every month the "
                "household received SNAP; BEA Social Security includes lump "
                "sums, BEA veterans' benefits include VA Community Care "
                "payments to providers and state and local payments, "
                "unemployment compensation on the survey side includes "
                "supplemental and strike benefits, and BEA wages include pay "
                "in kind. The other mappings' reasons are in mappings.yaml "
                "and the coverage report. The exactness rule above is this "
                "source's own: the other US integrations have no approximate "
                "mapping, and the Microcosm and Tax-Calculator gap docs state "
                "their own rules for what is scored. "
                "TANF_PERSON_MONTHS is "
                "average monthly persons 15 and older receiving any cash "
                "public assistance, among people whose edited survey records "
                "indicate TANF receipt, including allocations, counted in "
                "cash-assistance months (the definition "
                "serialized under `statistics` still says adult TANF payees), "
                "against ACF families in fiscal 2025. For SNAP, the January "
                "fact of each calendar-2025 group is its anchor and the other "
                "eleven months repeat its comparison. Population estimates "
                "are related to the survey weighting controls; the other "
                "comparisons are external validation. The survey universe (no "
                "one in an institution or who died before the interview; "
                "income questions for people 15 and older) is documented, not "
                "adjusted."
            ),
            "uncertainty": (
                "Every estimate carries a successive difference replicate "
                "standard error from all 160 ASEC replicate weights "
                "(variance 4/160 times the sum of squared deviations from the "
                "pwwgt0 estimate) and a 90 percent margin of error of 1.645 "
                "standard errors. Point estimates use HSUP_WGT for households "
                "and MARSUPWT for persons."
            ),
            "period_alignments": cps_asec_period_alignment_summary(
                cps_asec_plan,
                cps_asec_aligned_facts,
                cps_asec_anchor_fact_keys,
                capabilities,
                cps_asec_alignment_diagnostics,
            ),
        }
    summary["yale_reconstruction_checkpoint"] = {
        "official_yale_output": False,
        "reconstruction_sha256": yale_checkpoint.reconstruction_sha256,
        "reconstruction_row_count": yale_checkpoint.reconstruction_row_count,
        "evaluated_mapping_count": len(yale_checkpoint.entries),
        "native_2024_fact_count": sum(
            entry.observed_period.value == "2024"
            for entry in yale_checkpoint.entries
        ),
        "aligned_2023_fact_count": sum(
            entry.observed_period.value == "2023"
            for entry in yale_checkpoint.entries
        ),
        "aligned_2022_fact_count": sum(
            entry.observed_period.value == "2022"
            for entry in yale_checkpoint.entries
        ),
        "held_out_2022_row_count": yale_checkpoint.held_out_2022_row_count,
        "unmatched_row_count": yale_checkpoint.unmatched_row_count,
        "estimate_basis": YALE_ESTIMATE_BASIS,
        "dataset_version": yale_plan.source.dataset_version,
        "model_version": yale_plan.source.model_version,
        "interpretation": (
            "Precomputed output from the repository's pinned reconstruction of "
            "Yale Tax-Data and Tax-Simulator. This is not official Yale output."
        ),
        "period_policy": (
            "Native 2024 Chronicle facts are compared directly. Eligible 2022 and "
            "2023 facts use the same exact Microcosm-to-2024 alignments already "
            "published in this run."
        ),
    }
    manifest = publish_run(
        output,
        capabilities,
        results,
        aligned_facts,
        scores=scores,
        summary=summary,
    )
    frontend_manifest = publish_frontend_bundle(
        snapshot,
        output,
        output / "frontend",
    )
    print(
        f"Published immutable run {manifest['run_id']} to {output}.",
        flush=True,
    )
    print(
        "Published Cross-dataset frontend bundle "
        f"({frontend_manifest['page_count']} fact partitions) to "
        f"{output / 'frontend'}.",
        flush=True,
    )
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)
    return manifest


def _be_source_manifest(
    checkpoint: PrecomputedCheckpoint,
    facts,
) -> EvaluationSourceManifest:
    """Build a non-executing source manifest around a reviewed checkpoint."""

    fact_values = tuple(facts)
    return EvaluationSourceManifest(
        source_id=checkpoint.source_id,
        source_type=SourceType.MODEL_DATASET_PAIR,
        dataset_version=checkpoint.dataset,
        model_version=checkpoint.engine,
        jurisdictions=frozenset({checkpoint.jurisdiction}),
        population_period=checkpoint.population_period,
        policy_period=None,
        native_fact_periods=frozenset(
            fact.period.canonical for fact in fact_values
        ),
        advanced_fact_periods=frozenset(),
        geographies=frozenset(fact.geography_level for fact in fact_values),
        entities=frozenset(fact.entity for fact in fact_values),
        weights={},
        geography_methods={
            geography: "precomputed_chronicle_record_alignment"
            for geography in {fact.geography_level for fact in fact_values}
        },
        available=True,
    )


def _load_be_checkpoints(
    checkpoint_paths,
    facts,
    release: ResolvedMicrocosmRelease,
) -> tuple[PrecomputedCheckpoint, ...]:
    paths = tuple(Path(path) for path in checkpoint_paths)
    if len(paths) != len(BE_SOURCE_IDS):
        raise ValueError(
            "Belgium evaluation requires exactly three --precomputed-checkpoint "
            "artifacts"
        )
    loaded_by_source: dict[str, PrecomputedCheckpoint] = {}
    for path in paths:
        checkpoint = load_precomputed_checkpoint(
            path,
            facts,
            calibration_target_record_ids=(
                release.calibration_target_record_ids
            ),
        )
        if checkpoint.source_id in loaded_by_source:
            raise ValueError(
                "Belgium evaluation has duplicate checkpoint source_id: "
                f"{checkpoint.source_id}"
            )
        loaded_by_source[checkpoint.source_id] = checkpoint

    missing = sorted(set(BE_SOURCE_IDS) - set(loaded_by_source))
    unexpected = sorted(set(loaded_by_source) - set(BE_SOURCE_IDS))
    if missing or unexpected:
        raise ValueError(
            "Belgium checkpoint source IDs do not match the source-plan registry; "
            f"missing={missing}, unexpected={unexpected}"
        )
    checkpoints = tuple(loaded_by_source[source_id] for source_id in BE_SOURCE_IDS)

    reference_surface: dict[str, tuple[str, ...] | None] | None = None
    for checkpoint in checkpoints:
        if checkpoint.jurisdiction != "BE":
            raise ValueError(
                f"Belgium checkpoint {checkpoint.source_id} declares "
                f"{checkpoint.jurisdiction}"
            )
        surface = {
            **{
                entry.row_key: entry.chronicle_record_ids
                for entry in checkpoint.entries
            },
            **{row_key: None for row_key in checkpoint.unresolved_rows},
        }
        if len(surface) != checkpoint.row_count:
            raise ValueError(
                f"Belgium checkpoint {checkpoint.source_id} row audit does not "
                "reconcile"
            )
        if reference_surface is None:
            reference_surface = surface
        elif surface != reference_surface:
            raise ValueError(
                "Belgium checkpoints do not describe the same Chronicle row surface"
            )

    release_commit = release.build_manifest.get("chronicle", {}).get("commit")
    if release_commit:
        for checkpoint in checkpoints:
            checkpoint_commit = checkpoint.inputs.get("chronicle_commit")
            if checkpoint_commit and checkpoint_commit != release_commit:
                raise ValueError(
                    f"checkpoint {checkpoint.source_id} Chronicle commit "
                    f"{checkpoint_commit} differs from release {release_commit}"
                )
    return checkpoints


def run_be(
    snapshot: Path,
    checkpoint_paths,
    output: Path,
    *,
    microcosm_release_dir: Path | None = None,
    microcosm_release_repository: str = BELGIUM_MICROCOSM_REPOSITORY,
    microcosm_release_revision: str = "main",
) -> dict:
    """Run the Belgium registry using only reviewed precomputed checkpoints."""

    snapshot_facts, snapshot_manifest = load_snapshot_facts(snapshot)
    facts = scope_facts_to_jurisdictions(snapshot_facts, {"BE"})
    snapshot_id = snapshot_manifest["snapshot_id"]
    print(
        f"Loaded {len(facts):,} BE facts from immutable snapshot {snapshot_id}; "
        f"excluded {len(snapshot_facts) - len(facts):,} non-BE or unknown facts.",
        flush=True,
    )

    release = resolve_microcosm_release(
        microcosm_release_dir,
        repository=microcosm_release_repository,
        revision=microcosm_release_revision,
    )
    checkpoints = _load_be_checkpoints(checkpoint_paths, facts, release)
    source_manifests = {
        checkpoint.source_id: _be_source_manifest(checkpoint, facts)
        for checkpoint in checkpoints
    }
    plans = tuple(
        SourcePlan(
            source=source_manifests[checkpoint.source_id],
            mappings=MappingRegistry(
                mapping_release=PRECOMPUTED_MAPPING_RELEASE,
                mappings=(),
            ),
            alignments=checkpoint.declarations,
            precomputed_capabilities=(
                precomputed_checkpoint_capability_specs(
                    checkpoint,
                    source=source_manifests[checkpoint.source_id],
                )
            ),
        )
        for checkpoint in checkpoints
    )
    capabilities = build_full_capability_matrix(
        facts,
        plans,
        snapshot_id=snapshot_id,
    )
    results = []
    for checkpoint in checkpoints:
        capabilities, source_results = materialize_precomputed_checkpoint_results(
            capabilities,
            checkpoint,
            source=source_manifests[checkpoint.source_id],
        )
        results.extend(source_results)
    results = tuple(results)
    aligned_facts = tuple(
        alignment
        for checkpoint in checkpoints
        for alignment in checkpoint.aligned_facts
    )
    print(
        "Classified every BE fact/source pair: "
        + json.dumps(
            {
                source_id: _source_counts(capabilities, source_id)
                for source_id in BE_SOURCE_IDS
            },
            sort_keys=True,
        ),
        flush=True,
    )
    print(
        "Loaded precomputed Belgium estimates: "
        + json.dumps(
            dict(sorted(Counter(row.source_id for row in results).items())),
            sort_keys=True,
        ),
        flush=True,
    )

    scores = build_scored_results(facts, capabilities, results, aligned_facts)
    summary = build_run_summary(facts, capabilities, results, scores)
    summary["evaluation_scope"] = {
        "jurisdictions": ["BE"],
        "source_snapshot_fact_count": len(snapshot_facts),
        "included_fact_count": len(facts),
        "excluded_fact_count": len(snapshot_facts) - len(facts),
        "excluded_geography_ids": [],
        "excluded_geography_fact_count": 0,
    }
    summary["microcosm_be_release"] = {
        "release_id": release.release_id,
        "resolver_provenance": release.provenance,
        "artifact_paths": release.artifact_paths,
        "artifact_sha256": release.artifact_sha256,
        "calibration_target_count": len(
            release.calibration_diagnostics.get("targets", ())
        ),
        "calibration_target_record_id_count": len(
            release.calibration_target_record_ids
        ),
        "role": (
            "Defines calibration exposure only; checkpoint estimates remain "
            "the authoritative source values."
        ),
    }
    summary["precomputed_checkpoints"] = {
        checkpoint.source_id: {
            "label": checkpoint.label,
            "provenance": checkpoint.provenance,
            "checkpoint_sha256": checkpoint.checkpoint_sha256,
            "surface_row_count": checkpoint.row_count,
            "resolved_row_count": checkpoint.resolved_row_count,
            "supported_row_count": checkpoint.supported_row_count,
            "unsupported_row_count": sum(
                not entry.supported for entry in checkpoint.entries
            ),
            "estimate_basis_counts": dict(
                sorted(
                    Counter(
                        entry.estimate_basis for entry in checkpoint.entries
                    ).items()
                )
            ),
            "calibration_exposure_counts": dict(
                sorted(
                    Counter(
                        entry.calibration_exposure.value
                        for entry in checkpoint.entries
                    ).items()
                )
            ),
            "unresolved_record_ids": dict(
                sorted(checkpoint.unresolved_record_ids.items())
            ),
            "unresolved_rows": dict(sorted(checkpoint.unresolved_rows.items())),
        }
        for checkpoint in checkpoints
    }

    manifest = publish_run(
        output,
        capabilities,
        results,
        aligned_facts,
        scores=scores,
        summary=summary,
    )
    frontend_manifest = publish_frontend_bundle(
        snapshot,
        output,
        output / "frontend",
        source_labels={
            checkpoint.source_id: checkpoint.label
            for checkpoint in checkpoints
        },
    )
    print(
        f"Published immutable run {manifest['run_id']} to {output}.",
        flush=True,
    )
    print(
        "Published Cross-dataset frontend bundle "
        f"({frontend_manifest['page_count']} fact partitions) to "
        f"{output / 'frontend'}.",
        flush=True,
    )
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)
    return manifest


def run(
    snapshot: Path,
    microcosm_dataset: Path | None,
    acs_pums_aggregates: Path | None,
    output: Path,
    microcosm_calibration_diagnostics: Path | None = None,
    microcosm_old_cd_assignments: Path | None = None,
    *,
    jurisdictions=("US",),
    precomputed_checkpoints=(),
    microcosm_release_dir: Path | None = None,
    microcosm_release_repository: str = BELGIUM_MICROCOSM_REPOSITORY,
    microcosm_release_revision: str = "main",
    cps_asec_aggregates: Path | None = None,
) -> dict:
    """Dispatch one jurisdiction's registered source plan without cross-running."""

    selected = (
        frozenset({jurisdictions})
        if isinstance(jurisdictions, str)
        else frozenset(jurisdictions)
    )
    unknown = sorted(selected - set(SOURCE_PLAN_REGISTRY))
    if unknown:
        raise ValueError(f"unregistered evaluation jurisdictions: {unknown}")
    if len(selected) != 1:
        raise ValueError(
            "full Chronicle evaluation currently runs one jurisdiction at a time"
        )
    jurisdiction = next(iter(selected))
    if cps_asec_aggregates is not None and jurisdiction != "US":
        raise ValueError("--cps-asec-aggregates applies only to the US registry")
    if jurisdiction == "BE":
        return run_be(
            snapshot,
            precomputed_checkpoints,
            output,
            microcosm_release_dir=microcosm_release_dir,
            microcosm_release_repository=microcosm_release_repository,
            microcosm_release_revision=microcosm_release_revision,
        )
    if microcosm_dataset is None or acs_pums_aggregates is None:
        raise ValueError(
            "US evaluation requires --microcosm-dataset and --acs-pums-aggregates"
        )
    return _run_us(
        snapshot,
        microcosm_dataset,
        acs_pums_aggregates,
        output,
        microcosm_calibration_diagnostics,
        microcosm_old_cd_assignments,
        cps_asec_aggregates=cps_asec_aggregates,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument(
        "--jurisdictions",
        nargs="+",
        choices=sorted(SOURCE_PLAN_REGISTRY),
        default=["US"],
    )
    parser.add_argument("--microcosm-dataset", type=Path)
    parser.add_argument("--microcosm-calibration-diagnostics", type=Path)
    parser.add_argument("--microcosm-old-cd-assignments", type=Path)
    parser.add_argument("--acs-pums-aggregates", type=Path)
    parser.add_argument(
        "--cps-asec-aggregates",
        type=Path,
        help=(
            "Pinned Raw CPS ASEC 2026 aggregate parquet. Adds that source to "
            "the US run; the snapshot must carry the FNS monthly SNAP facts."
        ),
    )
    parser.add_argument(
        "--precomputed-checkpoint",
        action="append",
        type=Path,
        default=[],
    )
    parser.add_argument("--microcosm-release-dir", type=Path)
    parser.add_argument(
        "--microcosm-release-repository",
        default=BELGIUM_MICROCOSM_REPOSITORY,
    )
    parser.add_argument("--microcosm-release-revision", default="main")
    parser.add_argument("--output", required=True, type=Path)
    arguments = parser.parse_args()
    run(
        arguments.snapshot,
        arguments.microcosm_dataset,
        arguments.acs_pums_aggregates,
        arguments.output,
        arguments.microcosm_calibration_diagnostics,
        arguments.microcosm_old_cd_assignments,
        jurisdictions=arguments.jurisdictions,
        precomputed_checkpoints=arguments.precomputed_checkpoint,
        microcosm_release_dir=arguments.microcosm_release_dir,
        microcosm_release_repository=(
            arguments.microcosm_release_repository
        ),
        microcosm_release_revision=arguments.microcosm_release_revision,
        cps_asec_aggregates=arguments.cps_asec_aggregates,
    )


if __name__ == "__main__":
    main()
