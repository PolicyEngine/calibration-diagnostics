"""Verify the raw CPS ASEC adapter against reviewed Chronicle facts.

Three modes (docs/integrations/census-cps-asec.md, "Verification"):

* Default (``--aggregates <2026 parquet>``): check the ten verification facts
  against their fixture manifest, compile the calendar-2025 FNS SNAP
  alignments from the 624-fact monthly fixture (its manifest.json must record
  its hash and fact count, as must that of any other ``--fns-facts`` file),
  classify the ten verification facts (all must be executable), execute the
  52 January benefit anchors (the nation and the 51 states and DC; each scored
  only if its mapping is exact, which after the 2026-11-30 definitional audit
  none is), and check the
  national estimate, benchmark, share, standard error, the dollars reported
  without allocation and their share, the territory difference, the nine
  fixture states' estimates and the state sums. Its result is the
  ``release_2026`` block of ``verification_results.json``.
* ``--release 2025`` (``--aggregates <2025 parquet>``): the survey side only.
  Chronicle has no fiscal-2024 monthly SNAP facts, so the FNS calendar-2024
  total is cited, not recomputed. Its result is the ``release_2025`` block.
* ``--all-facts <dir>``: classify every US fact, except Guam's and the US
  Virgin Islands', in a directory of normalized FactContract JSONL files (the
  repository's fact format), require every
  January SNAP benefit and persons anchor, execute every executable cell
  against the aggregate, fail if any cell raises, reconcile the US Summary
  against one Guam and one US Virgin Islands benefit fact for each month (in
  the national benchmark's slice: usd, government, state level, no
  dimensions, the SNAP universe), and build ``coverage_report.json`` and
  ``coverage_report.md``.

Every check must pass before anything is written, and the script writes only
when asked: ``--write`` replaces the committed files, and ``--results``,
``--coverage-json`` or ``--coverage-md`` name other paths. Otherwise it prints
the checks or the coverage summary.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any, Iterable, Mapping

from evaluation_harness.adapters.cps_asec import (
    ALL_AGES,
    ENTITY_ONES,
    GEOGRAPHY_METHOD,
    MOE90_Z,
    STATE_GEOIDS,
    US_GEOID,
    CPSASECRelease,
    CPSASECRunner,
    estimate_with_sdr,
    execute_cps_asec,
    release_for,
    select_age_codes,
)
from evaluation_harness.contracts import (
    AggregateQuery,
    FactContract,
    MappingQuality,
    TypedPeriod,
)
from evaluation_harness.cps_asec_alignments import (
    FNS_ALIGNMENT_MODEL,
    FNS_BENEFITS_MEASURE,
    FNS_MONTHLY_MEASURES,
    FNS_SOURCE,
    FNS_UNIVERSE_CONSTRAINTS,
    UNADJUSTED_ALIGNMENT_MODEL,
    cps_asec_source_plan,
    require_cps_asec_snap_anchors,
)
from evaluation_harness.execution import RunGroup, build_run_groups
from evaluation_harness.full_run import (
    build_full_capability_matrix,
    build_scored_results,
    exclude_facts_with_geography_ids,
    scope_facts_to_jurisdictions,
)
from evaluation_harness.integration import (
    MATERIAL_FACT_FIELDS,
    _load_facts,
    _material_value,
    load_integration_overview,
)
from evaluation_harness.mappings import MappingRegistry
from evaluation_harness.planner import CapabilityPlanner


ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "integrations" / "census_cps_asec_2026"
FNS_FIXTURE = INTEGRATION / "fns_monthly_fixture" / "facts.jsonl"
SNAPSHOT_FIXTURE_MANIFEST = INTEGRATION / "chronicle_snapshot_fixture" / "snapshot_manifest.json"
RESULTS_PATH = INTEGRATION / "verification_results.json"
COVERAGE_JSON_PATH = INTEGRATION / "coverage_report.json"
COVERAGE_MD_PATH = INTEGRATION / "coverage_report.md"

RESULTS_SCHEMA = "evaluation_harness.cps_asec_verification_results.v1"
COVERAGE_SCHEMA = "evaluation_harness.cps_asec_coverage_report.v1"
SCRIPT = "scripts/verify_cps_asec_adapter.py"

# The US full run drops these territory geographies before classification
# (scripts/run_full_chronicle_evaluation.py, EVALUATION_EXCLUDED_GEOGRAPHY_IDS);
# the all-facts mode scopes facts the same way.
RUN_EXCLUDED_GEOGRAPHY_IDS = frozenset({"0400000US66", "0400000US78"})
# FNS's US Summary row includes these two; the national benchmark does not.
TERRITORY_GEOGRAPHY_IDS = frozenset({"0400000US66", "0400000US78"})
# A territory fact counts only if it is in the slice the national benchmark
# sums (evaluation_harness/cps_asec_alignments.py): the unit the compiler
# requires of every FNS benefit fact (it raises on any other, but never sees
# these facts, which the run drops before compiling), the entity the SNAP
# benefits mapping selects, and the level of the 51 state and DC facts the
# benchmark adds up. With FNS_SOURCE, the measure, no dimensions and
# FNS_UNIVERSE_CONSTRAINTS, these complete the compiler's total slice.
TERRITORY_FACT_UNIT = FNS_MONTHLY_MEASURES[FNS_BENEFITS_MEASURE].unit
TERRITORY_FACT_ENTITY = "government"
TERRITORY_FACT_LEVEL = "state"
ALL_FACTS_JURISDICTION = "US"

# The standard error is deterministic given the aggregate, so it is pinned to
# the dollar: a wrong factor (4/159), a dropped replicate or deviations taken
# about the replicate mean instead of X_0 all move it by far more.
SE_ABSOLUTE_TOLERANCE = Decimal("1")
PERCENT_STEP = Decimal("0.1")
HFDVAL_NOT_ALLOCATED = "HFDVAL_NOT_ALLOCATED"
# Coverage-report reason for a fact a mapping excludes by key. The planner
# cannot tell it from an unmapped fact (both are mapping_not_found).
EXCLUDED_FACT_KEY = "excluded_fact_key"


class VerificationFailure(RuntimeError):
    """A verified number or invariant did not hold."""


@dataclass(frozen=True)
class SnapExpectation:
    """The numbers the default mode must reproduce for one release."""

    national_estimate: Decimal
    national_benchmark: Decimal
    share_percent: Decimal
    national_standard_error: Decimal
    not_allocated_share_percent: Decimal
    # The national HFDVAL_NOT_ALLOCATED dollars, to the cent: the rounded
    # share alone lets an error of millions of dollars through.
    not_allocated_estimate: Decimal
    # US Summary minus the 51-state benchmark: Guam and the US Virgin Islands.
    territory_difference: Decimal
    # Calendar-2025 estimates, to the cent, for the nine state-level
    # verification facts, computed outside the adapter.
    state_estimates: Mapping[str, Decimal]
    state_estimates_source: str


@dataclass(frozen=True)
class SurveyExpectation:
    """The survey-side numbers for a release whose FNS total is cited."""

    national_estimate: Decimal
    national_standard_error: Decimal
    cited_fns_benchmark: Decimal
    cited_fns_benchmark_basis: str


EXPECTED_2026 = SnapExpectation(
    national_estimate=Decimal("42007171436.06"),
    national_benchmark=Decimal("93520727617"),
    share_percent=Decimal("44.9"),
    national_standard_error=Decimal("994081123.58"),
    not_allocated_share_percent=Decimal("32.2"),
    # The same method review recomputation as the state estimates below
    # (agg_2026.json, HFDVAL_NOT_ALLOCATED for 0100000US).
    not_allocated_estimate=Decimal("30112042983.44"),
    territory_difference=Decimal("202402626"),
    state_estimates={
        "0400000US06": Decimal("4143500957.59"),
        "0400000US36": Decimal("3109489722.14"),
        "0400000US48": Decimal("3019425081.97"),
        "0400000US42": Decimal("2167417461.67"),
        "0400000US37": Decimal("1625141466.37"),
        "0400000US22": Decimal("1137123793.23"),
        "0400000US35": Decimal("499615176.90"),
        "0400000US11": Decimal("110507561.11"),
        "0400000US56": Decimal("31614076.97"),
    },
    state_estimates_source=(
        "HFDVAL point / 100 for each state, read from cps_asec_2026.parquet "
        "(sha256 of the aggregate in inputs) by the method review's own "
        "parquet reader outside this repository (agg_recompute.py, sha256 "
        "2f059dfdef1debbb1551493aa724839dfee4ec72dd1b9cb8d84f523d2d4b490b; "
        "output agg_2026.json, sha256 "
        "460a49c212e0adce1a93430a5c8ffd8536346afacad76283db38a377ee7c7cc0), "
        "which does not use the adapter; California, New York, Texas, the "
        "District of Columbia and Wyoming were also recomputed from the "
        "microdata"
    ),
)
EXPECTED_2025 = SurveyExpectation(
    national_estimate=Decimal("44350988242.84"),
    national_standard_error=Decimal("879223717.66"),
    cited_fns_benchmark=Decimal("94845465736"),
    cited_fns_benchmark_basis=(
        "FNS calendar 2024 SNAP benefits, 50 states and DC: fiscal 2024 "
        "January-September plus fiscal 2025 October-December, read from "
        "snap-zip-fy69tocurrent-11.zip (sha256 3feaab40ff04c232351fb5cd4f74378cd071c061f87c5e71e4c2e0b1f601a611) "
        "outside Chronicle, which carries no fiscal-2024 monthly facts"
    ),
)

# Why each mapping has its quality (docs/integrations/census-cps-asec.md).
# After the 2026-11-30 definitional audit no mapping is exact, so no cell is
# scored: every comparison is executed and shown with its error.
MAPPING_NOTES: dict[str, str] = {
    "census-cps-asec-snap-benefits": (
        "Calendar-2025 benefits on both sides, but the survey credits a year's "
        "SNAP to the state of residence at the February-April 2026 interview, "
        "while FNS counts it in the state that issued it (inferred); nationally, "
        "SNAP that Guam or the US Virgin Islands issued to people living in a "
        "state by the interview is on the survey side only (inferred from the "
        "definitions; at most 0.22% of the benchmark)"
    ),
    "census-cps-asec-snap-persons": (
        "Average monthly participants in calendar 2025 on both sides; executed "
        "but never scored. The survey side is HFOODNO x HFOODMO / 12, which "
        "assumes each covered person was covered in every month the household "
        "received SNAP; HFOODNO is top-coded at nine, and the attribution "
        "difference noted for SNAP benefits applies here too"
    ),
    "census-cps-asec-bea-nipa-social-security": (
        "BEA includes survivor lump sums and 2025 Social Security Fairness Act "
        "back pay; the survey asks about back pay only for SSDI, but a respondent "
        "can give or correct a yearly total, so how much of that money it "
        "includes is not known. Census's glossary lists railroad retirement "
        "checks under Social Security, which BEA's line excludes"
    ),
    "census-cps-asec-bea-nipa-unemployment": (
        "The survey amount also includes employer supplemental and union strike "
        "benefits, in one combined amount; BEA counts government unemployment "
        "insurance only"
    ),
    "census-cps-asec-bea-nipa-veterans": (
        "BEA includes Veterans Choice and VA Community Care payments to "
        "providers, state and local payments, life insurance claims, and tuition "
        "and vehicle grants; the survey counts payments a person received from "
        "the VA, education assistance included, so how much of the tuition "
        "allowance it captures is not known"
    ),
    "census-cps-asec-bea-regional-wages-national": (
        "BEA wages include pay in kind, count severance, jury and reserve pay "
        "as wages, and add $172.6 billion (1.3%) estimated for wages and tips "
        "left off employment tax returns; the survey counts money wages, and its "
        "other-income question lists those three for cash income not already "
        "covered, so that pay may be reported either way"
    ),
    "census-cps-asec-bea-regional-wages-states": (
        "As for the national row, and BEA counts state of work while the survey "
        "reports state of residence"
    ),
    "census-cps-asec-bea-nipa-interest": (
        "NIPA includes imputed interest, some of it inside employee pension "
        "plans, and nonprofit institutions; the survey amount combines interest "
        "and dividends earned inside retirement accounts with other interest"
    ),
    "census-cps-asec-bea-nipa-dividends": (
        "NIPA includes dividends passed through from pension plans, S-corporation "
        "dividends and nonprofit institutions; the survey asks about stocks and "
        "mutual funds"
    ),
    "census-cps-asec-bea-nipa-nonfarm-proprietors": (
        "NIPA adjusts for inventory valuation, capital consumption and income not "
        "reported on tax returns, the last of which is 33% of BEA's 2025 figure"
    ),
    "census-cps-asec-bea-nipa-farm-proprietors": (
        "BEA builds the total largely from USDA net farm income less corporate "
        "farms, and counts food consumed on the farm and inventory change; the "
        "survey asks for net money income from farming. BEA's state accounts "
        "give $88.9 billion"
    ),
    "census-cps-asec-bea-regional-proprietors": (
        "Adjusted BEA concept; BEA treats the tax-filing address (nonfarm) and "
        "the place of production (farm) as place of residence"
    ),
    "census-cps-asec-pep-population": "Mainly civilian noninstitutional at March 2026 vs resident at July 1, 2025",
    "census-cps-asec-medicaid-total": (
        "December 2025 enrollment with comprehensive benefits, Medicaid-expansion "
        "CHIP excluded, vs the program a respondent names at the 2026 interview, "
        "or one Census imputes or assigns"
    ),
    "census-cps-asec-medicaid-chip-total": (
        "December 2025 enrollment with comprehensive benefits vs Medicaid, CHIP "
        "or other means-tested coverage at the 2026 interview"
    ),
    "census-cps-asec-chip-total": (
        "December 2025 enrollment, Medicaid-expansion CHIP included, vs the "
        "program a respondent names at the 2026 interview, or one Census imputes "
        "or assigns"
    ),
    "census-cps-asec-aca-marketplace": "Average monthly effectuated enrollment vs coverage at any time in 2025",
    "census-cps-asec-ssi-recipients": (
        "December federal payment recipients vs SSI income at any time in 2025; "
        "the survey includes state supplements and can record a child's SSI on "
        "the parent or guardian, while SSA's counts leave out people with only a "
        "federally administered state supplement and, for ages 18-64, recipients "
        "under 18"
    ),
    "census-cps-asec-tanf-families": (
        "Average monthly persons 15+ receiving any cash assistance among people "
        "whose edited survey records indicate TANF receipt, including allocations "
        "(cash-assistance months: other programs' months count for mixed-program "
        "recipients) vs ACF families; calendar vs fiscal 2025. The same estimate "
        "is 1.200 of ACF's adult recipients, so neither ratio is a reporting rate"
    ),
}


# Plain-language meaning of the planner's refusal reasons.
REASON_TEXT: dict[str, str] = {
    "mapping_not_found": "No reviewed mapping for this measure",
    "period_not_supported": "Not calendar 2025, and no alignment to it",
    "entity_not_supported": "Entity outside the survey's person and household records, with no mapping",
    "geography_not_supported": "Geography level this source does not carry (districts, counties)",
    "geography_vintage_not_supported": "Geography ID outside the 50 states and DC",
    "weight_not_available": "No weight for the mapping's entity",
    "slice_semantics_not_supported": "Dimensions or constraints the aggregate cannot express",
    EXCLUDED_FACT_KEY: (
        "Excluded by key in its mapping (not measurable as published); "
        "the planner reports mapping_not_found"
    ),
}


# ---------------------------------------------------------------------------
# Shared helpers


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _percent(numerator: Decimal, denominator: Decimal) -> Decimal:
    return (numerator / denominator * 100).quantize(PERCENT_STEP, rounding=ROUND_HALF_EVEN)


def _cents(value: Decimal) -> int:
    cents = value * 100
    if cents != cents.to_integral_value():
        raise VerificationFailure(f"estimate {value} is not a whole number of cents")
    return int(cents)


def _ratio(estimate: Decimal, benchmark: Decimal) -> str | None:
    if benchmark == 0:
        return None
    return str((estimate / benchmark).quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN))


class _Checks:
    """Collect named pass/fail checks; raise once with every failure."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def add(self, name: str, passed: bool, **values: Any) -> None:
        self.rows.append(
            {"check": name, "passed": bool(passed), **{k: _json(v) for k, v in values.items()}}
        )

    def raise_failures(self) -> None:
        failures = [row for row in self.rows if not row["passed"]]
        if failures:
            raise VerificationFailure(
                "CPS ASEC verification failed: "
                + "; ".join(json.dumps(row, sort_keys=True) for row in failures)
            )


def _json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    return value


def _aggregate_inputs(aggregate_path: Path) -> dict[str, Any]:
    """Hash the aggregate and its manifest; require the manifest's output hash."""

    manifest_path = aggregate_path.with_suffix(".manifest.json")
    if not aggregate_path.is_file() or not manifest_path.is_file():
        raise FileNotFoundError(f"CPS ASEC aggregate or manifest missing: {aggregate_path}")
    manifest = json.loads(manifest_path.read_text())
    actual = _sha256(aggregate_path)
    if manifest.get("output_sha256") != actual:
        raise VerificationFailure(
            f"aggregate sha256 {actual} does not match its manifest "
            f"{manifest.get('output_sha256')}"
        )
    return {
        "aggregate_file": aggregate_path.name,
        "aggregate_sha256": actual,
        "manifest_file": manifest_path.name,
        "manifest_sha256": _sha256(manifest_path),
        "manifest_output_sha256": manifest.get("output_sha256"),
        "manifest_schema_version": manifest.get("schema_version"),
        "row_count": manifest.get("row_count"),
        "release": manifest.get("release"),
        "source_id": manifest.get("source_id"),
        "dataset_version": manifest.get("dataset_version"),
        "inputs": manifest.get("inputs"),
    }


def _repo_path(path: Path) -> str:
    """A path relative to the repository, or its file name if it lies outside."""

    resolved = path.resolve()
    return str(resolved.relative_to(ROOT)) if resolved.is_relative_to(ROOT) else path.name


def check_fns_fixture_manifest(facts_path: Path, fact_count: int) -> dict[str, Any]:
    """Require the FNS facts' hash and fact count from the manifest beside them.

    Every FNS facts input needs a ``manifest.json`` in its directory, the
    committed fixture and any other ``--fns-facts`` file (test or scratch)
    alike. Without one nothing ties the monthly values to a reviewed record:
    offsetting changes to two other states' months keep every total the
    default mode checks.
    """

    manifest_path = facts_path.with_name("manifest.json")
    if not manifest_path.is_file():
        raise VerificationFailure(
            f"the FNS facts manifest {manifest_path} is missing: every FNS facts "
            "file needs a manifest.json beside it that records its sha256 and "
            "fact count"
        )
    manifest = json.loads(manifest_path.read_text())
    actual = _sha256(facts_path)
    if manifest.get("normalized_facts_sha256") != actual or manifest.get("fact_count") != fact_count:
        raise VerificationFailure(
            f"FNS fixture {facts_path.name} (sha256 {actual}, {fact_count} facts) does not "
            f"match its manifest (sha256 {manifest.get('normalized_facts_sha256')}, "
            f"{manifest.get('fact_count')} facts)"
        )
    return manifest


def check_verification_fixture_manifest(
    integration_dir: Path,
    verification_facts: tuple[FactContract, ...],
    *,
    snapshot_id: str,
) -> dict[str, Any]:
    """Require the ten-fact fixture to match its manifest before using its provenance.

    The manifest must exist, record the sha256 of ``facts.jsonl`` and the
    number of verification facts, and that file must hold the facts the
    overview loaded. The default mode's result states that the facts are not
    in the integration's pinned snapshot, so the manifest must say so too:
    its ``snapshot_id`` must be that pin and ``facts_origin.in_pinned_snapshot``
    exactly ``False``. The rest of ``facts_origin`` (commits, bundle hashes,
    the normalizer) is not checked here, so the result does not copy it; it
    names the manifest by its sha256 instead.
    """

    fixture = integration_dir / "chronicle_snapshot_fixture"
    manifest_path = fixture / "snapshot_manifest.json"
    facts_path = fixture / "facts.jsonl"
    if not manifest_path.is_file() or not facts_path.is_file():
        raise VerificationFailure(f"the verification fixture or its manifest is missing in {fixture}")
    manifest = json.loads(manifest_path.read_text())
    actual = _sha256(facts_path)
    if (
        manifest.get("normalized_facts_sha256") != actual
        or manifest.get("fact_count") != len(verification_facts)
    ):
        raise VerificationFailure(
            f"verification fixture {facts_path.name} (sha256 {actual}, "
            f"{len(verification_facts)} verification facts) does not match its manifest "
            f"(sha256 {manifest.get('normalized_facts_sha256')}, "
            f"{manifest.get('fact_count')} facts)"
        )
    if _load_facts(facts_path) != tuple(verification_facts):
        raise VerificationFailure(
            f"the overview's verification facts are not the facts in {facts_path}"
        )
    if manifest.get("snapshot_id") != snapshot_id:
        raise VerificationFailure(
            f"verification fixture manifest names snapshot {manifest.get('snapshot_id')!r}, "
            f"not the integration's pin {snapshot_id!r}"
        )
    origin = manifest.get("facts_origin")
    # Exactly False: a missing key, None, 0 or "false" asserts nothing.
    if not isinstance(origin, Mapping) or origin.get("in_pinned_snapshot") is not False:
        claimed = origin.get("in_pinned_snapshot") if isinstance(origin, Mapping) else origin
        raise VerificationFailure(
            "verification fixture manifest must record facts_origin.in_pinned_snapshot: "
            f"false (the facts are not rows of {snapshot_id}); it records {claimed!r}"
        )
    return manifest


def _is_exact(cell) -> bool:
    return cell.mapping_quality == MappingQuality.EXACT


def _household_group(release: CPSASECRelease, statistics: Iterable[str]) -> RunGroup:
    return RunGroup(
        source_id=release.source_id,
        population_period=release.population_period,
        policy_period=None,
        geography_method=GEOGRAPHY_METHOD,
        entity="household",
        fact_keys=(),
        required_variables=tuple(sorted({"__geography__", "HSUP_WGT", *statistics})),
    )


def _household_query(statistic: str, geography_id: str) -> AggregateQuery:
    return AggregateQuery(
        operation="weighted_sum",
        value_expression=statistic,
        weight="HSUP_WGT",
        constraints=({"dimension": "__geography__", "value": geography_id},),
    )


def _command(*arguments: str) -> str:
    return " ".join(("uv run python", SCRIPT, *arguments))


# ---------------------------------------------------------------------------
# Default mode: FNS calendar-year anchors


def verify_release_2026(
    aggregate_path: Path,
    *,
    release: CPSASECRelease | int = 2026,
    fns_facts_path: Path = FNS_FIXTURE,
    integration_dir: Path = INTEGRATION,
    expected: SnapExpectation = EXPECTED_2026,
) -> dict[str, Any]:
    release = release_for(release)
    inputs = _aggregate_inputs(aggregate_path)
    overview = load_integration_overview(integration_dir / "overview.yaml")
    fixture_manifest_path = integration_dir / "chronicle_snapshot_fixture" / "snapshot_manifest.json"
    check_verification_fixture_manifest(
        integration_dir, overview.verification_facts, snapshot_id=overview.chronicle_snapshot_id
    )
    mappings = MappingRegistry.from_yaml(integration_dir / "mappings.yaml")
    if overview.source.source_id != release.source_id:
        raise VerificationFailure(
            f"integration {overview.source.source_id} is not release {release.source_id}"
        )
    income_year = int(overview.alignment_policy["income_year"])
    monthly = _load_facts(fns_facts_path)
    check_fns_fixture_manifest(fns_facts_path, len(monthly))
    by_key = {fact.fact_key: fact for fact in monthly}

    # The ten verification facts must be rows of the monthly fixture.
    for fact in overview.verification_facts:
        twin = by_key.get(fact.fact_key)
        if twin is None:
            raise VerificationFailure(f"verification fact {fact.fact_key} is not in the FNS fixture")
        differing = [
            field
            for field in MATERIAL_FACT_FIELDS
            if _material_value(fact, field) != _material_value(twin, field)
        ]
        if differing:
            raise VerificationFailure(
                f"verification fact {fact.fact_key} differs from the FNS fixture in {differing}"
            )

    compiled = cps_asec_source_plan(overview, mappings, monthly, require_fns_alignments=True)
    plan, aligned_facts = compiled
    planner = CapabilityPlanner(
        plan.mappings,
        alignments=plan.alignments,
        calibration_exposures=plan.calibration_exposures,
        snapshot_id=overview.chronicle_snapshot_id,
    )
    # Executable, every one. Each is scored only if its mapping is exact
    # (checked for all 52 anchors below); after the 2026-11-30 definitional
    # audit the SNAP benefits mapping is approximate, so none is.
    fixture_cells = [planner.classify(fact, plan.source) for fact in overview.verification_facts]
    unavailable = [cell for cell in fixture_cells if cell.query is None]
    if unavailable:
        raise VerificationFailure(
            "verification facts must all be executable: "
            + ", ".join(f"{cell.fact_key} ({cell.status.value}, {cell.reason_code})" for cell in unavailable)
        )

    anchor_period = TypedPeriod(kind="month", value=f"{income_year:04d}-01")
    cells = [planner.classify(fact, plan.source) for fact in monthly]
    anchors = [
        cell
        for cell, fact in zip(cells, monthly)
        if fact.period == anchor_period and fact.measure == FNS_BENEFITS_MEASURE
    ]
    repeats = [
        cell
        for cell, fact in zip(cells, monthly)
        if fact.period != anchor_period and fact.measure == FNS_BENEFITS_MEASURE
    ]
    expected_geographies = (US_GEOID, *STATE_GEOIDS)
    anchor_geographies = sorted(by_key[cell.fact_key].geography_id for cell in anchors)
    fixture_keys = {fact.fact_key for fact in overview.verification_facts}
    anchor_keys = {cell.fact_key for cell in anchors}

    checks = _Checks()
    checks.add(
        "fixture_facts_executable",
        len(fixture_cells) == 10 and not unavailable,
        count=len(fixture_cells),
    )
    # Score eligibility used to force this: repeat months are never scored.
    # With no exact mapping it no longer does, so a verification fact swapped
    # for another month of its group would execute and pass every number
    # check. Each must be a January benefit row, and January alone must be each
    # group's declared anchor: the compiler, not the period, decides which month
    # is the anchor.
    checks.add(
        "fixture_facts_are_january_anchors",
        len(fixture_keys) == 10 and fixture_keys <= anchor_keys,
        count=len(fixture_keys & anchor_keys),
        not_anchors=sorted(fixture_keys - anchor_keys),
    )
    declared_anchor_ids = {
        declaration.alignment_id
        for declaration in plan.alignments
        if declaration.score_eligible
    }
    undeclared = sorted(
        cell.fact_key for cell in anchors if cell.alignment_id not in declared_anchor_ids
    )
    other_months = sorted(
        cell.fact_key for cell in repeats if cell.alignment_id in declared_anchor_ids
    )
    checks.add(
        "january_facts_are_declared_anchors",
        not undeclared and not other_months,
        count=len(anchors) - len(undeclared),
        not_declared=undeclared,
        other_months_declared=other_months,
    )
    checks.add(
        "anchors_cover_nation_and_51_states",
        anchor_geographies == sorted(expected_geographies),
        count=len(anchors),
    )
    # A missing month leaves its group, and the national group, without an
    # alignment, so the anchor is not executable.
    checks.add(
        "anchors_executable",
        all(cell.query is not None for cell in anchors),
        count=sum(cell.query is not None for cell in anchors),
    )
    checks.add(
        "anchors_scored_only_where_the_mapping_is_exact",
        all(cell.score_eligible == _is_exact(cell) for cell in anchors),
        score_eligible=sum(cell.score_eligible for cell in anchors),
        exact=sum(_is_exact(cell) for cell in anchors),
    )
    checks.add(
        "other_months_executable_and_unscored",
        all(cell.query is not None and not cell.score_eligible for cell in repeats),
        count=len(repeats),
    )
    checks.raise_failures()

    runner = CPSASECRunner(aggregate_path, release)
    results = execute_cps_asec(build_run_groups(anchors), anchors, runner)
    scores = build_scored_results(monthly, anchors, results, aligned_facts)
    result_by_key = {result.fact_key: result for result in results}
    score_by_key = {score.fact_key: score for score in scores}

    rows: list[dict[str, Any]] = []
    for cell in sorted(anchors, key=lambda item: by_key[item.fact_key].geography_id):
        fact = by_key[cell.fact_key]
        result = result_by_key[cell.fact_key]
        score = score_by_key[cell.fact_key]
        rows.append(
            {
                "fact_key": cell.fact_key,
                "geography_id": fact.geography_id,
                "observed_period": fact.period.canonical,
                "observed_value": fact.value,
                "benchmark_period": score.benchmark_period.canonical,
                "benchmark_value": score.benchmark_value,
                "benchmark_basis": score.benchmark_basis,
                "estimate": result.estimate,
                "ratio": result.estimate / score.benchmark_value,
                "share_percent": _percent(result.estimate, score.benchmark_value),
                "standard_error": result.standard_error,
                "margin_of_error_90": result.margin_of_error_90,
                "alignment_id": cell.alignment_id,
                "score_eligible": score.score_eligible,
                "in_verification_fixture": cell.fact_key in fixture_keys,
            }
        )
    national = next(row for row in rows if row["geography_id"] == US_GEOID)
    states = [row for row in rows if row["geography_id"] != US_GEOID]
    national_alignment = next(
        item for item in aligned_facts if item.alignment_id == national["alignment_id"]
    )
    territory_difference = Decimal(str(national_alignment.metadata.get("territory_difference")))
    fixture_states = {
        fact.geography_id for fact in overview.verification_facts if fact.geography_id != US_GEOID
    }
    state_estimates = {
        row["geography_id"]: row["estimate"] for row in states if row["geography_id"] in fixture_states
    }
    state_mismatches = {
        geography_id: {"actual": state_estimates.get(geography_id), "expected": value}
        for geography_id, value in expected.state_estimates.items()
        if state_estimates.get(geography_id) != value
    }

    group = _household_group(release, ("HFDVAL", HFDVAL_NOT_ALLOCATED))
    prepared = runner.prepare(group)
    not_allocated = estimate_with_sdr(_household_query(HFDVAL_NOT_ALLOCATED, US_GEOID), prepared)
    not_allocated_share = _percent(not_allocated.estimate, national["benchmark_value"])

    national_share = _percent(national["estimate"], national["benchmark_value"])
    state_cents = sum(_cents(row["estimate"]) for row in states)
    state_benchmarks = sum((row["benchmark_value"] for row in states), Decimal(0))
    se_difference = abs(national["standard_error"] - expected.national_standard_error)
    checks.add(
        "national_estimate_to_the_cent",
        national["estimate"] == expected.national_estimate,
        actual=national["estimate"],
        expected=expected.national_estimate,
    )
    checks.add(
        "national_benchmark_exact",
        national["benchmark_value"] == expected.national_benchmark,
        actual=national["benchmark_value"],
        expected=expected.national_benchmark,
    )
    checks.add(
        "national_share_to_a_tenth_of_a_point",
        national_share == expected.share_percent,
        actual=national_share,
        expected=expected.share_percent,
    )
    checks.add(
        "state_estimates_sum_to_national_in_cents",
        state_cents == _cents(national["estimate"]) and len(states) == 51,
        state_sum_cents=state_cents,
        national_cents=_cents(national["estimate"]),
        states=len(states),
    )
    checks.add(
        "fixture_state_estimates_to_the_cent",
        set(expected.state_estimates) == fixture_states and not state_mismatches,
        states=len(fixture_states),
        mismatches=state_mismatches,
    )
    # The national benchmark is the 51-state sum by construction; what can be
    # checked is that US Summary minus it is the territories' total.
    checks.add(
        "territory_difference_is_guam_and_virgin_islands",
        territory_difference == expected.territory_difference,
        actual=territory_difference,
        expected=expected.territory_difference,
    )
    checks.add(
        "every_snap_anchor_has_positive_se_and_moe90",
        all(
            row["standard_error"] is not None
            and row["standard_error"] > 0
            and row["margin_of_error_90"] == row["standard_error"] * MOE90_Z
            and row["margin_of_error_90"] > 0
            for row in rows
        ),
        anchors=len(rows),
        moe90_z=MOE90_Z,
    )
    checks.add(
        "national_se_within_a_dollar",
        se_difference <= SE_ABSOLUTE_TOLERANCE,
        actual=national["standard_error"],
        expected=expected.national_standard_error,
        absolute_difference=se_difference,
        tolerance=SE_ABSOLUTE_TOLERANCE,
    )
    checks.add(
        "not_allocated_estimate_to_the_cent",
        not_allocated.estimate == expected.not_allocated_estimate,
        actual=not_allocated.estimate,
        expected=expected.not_allocated_estimate,
    )
    checks.add(
        "not_allocated_share_to_a_tenth_of_a_point",
        not_allocated_share == expected.not_allocated_share_percent,
        actual=not_allocated_share,
        expected=expected.not_allocated_share_percent,
    )
    checks.raise_failures()

    statistics = json.loads(aggregate_path.with_suffix(".manifest.json").read_text())[
        "statistics"
    ][HFDVAL_NOT_ALLOCATED]
    return {
        "release": release.survey_year,
        "source_id": release.source_id,
        "dataset_version": release.dataset_version,
        "population_period": release.population_period,
        # The integration's pin; the verification facts are not in that
        # snapshot (facts_origin names the manifest that says where they
        # came from).
        "integration_chronicle_snapshot_id": overview.chronicle_snapshot_id,
        # Only what check_verification_fixture_manifest checked; the manifest
        # (named by its hash) holds the rest of where the facts came from.
        "facts_origin": {
            "in_pinned_snapshot": False,
            "manifest": _repo_path(fixture_manifest_path),
            "manifest_sha256": _sha256(fixture_manifest_path),
        },
        "command": _command("--aggregates", f"<aggregates>/{aggregate_path.name}", "--write"),
        "inputs": {
            **inputs,
            "fns_monthly_fixture": _repo_path(fns_facts_path),
            "fns_monthly_fixture_sha256": _sha256(fns_facts_path),
            "fns_monthly_manifest_sha256": _sha256(fns_facts_path.with_name("manifest.json")),
            "fns_monthly_fact_count": len(monthly),
            "verification_fact_count": len(overview.verification_facts),
        },
        "alignment_diagnostics": {
            "alignment_count": len(plan.alignments),
            "score_eligible_alignments": sum(item.score_eligible for item in plan.alignments),
            "fns_group_statuses": compiled.fns.to_dict()["group_statuses"],
        },
        "national": {
            "fact_key": national["fact_key"],
            "estimate": national["estimate"],
            "benchmark_value": national["benchmark_value"],
            "benchmark_basis": national["benchmark_basis"],
            "share_percent": national_share,
            "ratio": national["ratio"],
            "standard_error": national["standard_error"],
            "margin_of_error_90": national["margin_of_error_90"],
            "us_summary_calendar_year_total": national_alignment.metadata.get(
                "us_summary_calendar_year_total"
            ),
            "territory_difference": national_alignment.metadata.get("territory_difference"),
        },
        "expected_state_estimates": {
            "source": expected.state_estimates_source,
            "values": dict(expected.state_estimates),
        },
        "not_allocated": {
            "statistic": HFDVAL_NOT_ALLOCATED,
            "definition": statistics.get("definition"),
            "estimate": not_allocated.estimate,
            "standard_error": not_allocated.standard_error,
            "share_of_benchmark_percent": not_allocated_share,
            "share_of_estimate_percent": _percent(not_allocated.estimate, national["estimate"]),
        },
        "state_sums": {
            "state_count": len(states),
            "estimate_cents": state_cents,
            "national_estimate_cents": _cents(national["estimate"]),
            "benchmark": state_benchmarks,
            "national_benchmark": national["benchmark_value"],
        },
        "checks": checks.rows,
        "all_passed": all(row["passed"] for row in checks.rows),
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# --release 2025: survey side only


def verify_survey_side(
    aggregate_path: Path,
    *,
    release: CPSASECRelease | int = 2025,
    expected: SurveyExpectation = EXPECTED_2025,
) -> dict[str, Any]:
    release = release_for(release)
    inputs = _aggregate_inputs(aggregate_path)
    runner = CPSASECRunner(aggregate_path, release)
    prepared = runner.prepare(_household_group(release, ("HFDVAL",)))
    rows = []
    for geography_id in (US_GEOID, *STATE_GEOIDS):
        estimate = estimate_with_sdr(_household_query("HFDVAL", geography_id), prepared)
        rows.append(
            {
                "geography_id": geography_id,
                "estimate": estimate.estimate,
                "standard_error": estimate.standard_error,
                "margin_of_error_90": estimate.margin_of_error_90,
            }
        )
    national = rows[0]
    states = rows[1:]
    state_cents = sum(_cents(row["estimate"]) for row in states)
    se_difference = abs(national["standard_error"] - expected.national_standard_error)
    share = _percent(national["estimate"], expected.cited_fns_benchmark)
    checks = _Checks()
    checks.add(
        "national_estimate_to_the_cent",
        national["estimate"] == expected.national_estimate,
        actual=national["estimate"],
        expected=expected.national_estimate,
    )
    checks.add(
        "national_se_within_a_dollar",
        se_difference <= SE_ABSOLUTE_TOLERANCE,
        actual=national["standard_error"],
        expected=expected.national_standard_error,
        absolute_difference=se_difference,
        tolerance=SE_ABSOLUTE_TOLERANCE,
    )
    checks.add(
        "state_estimates_sum_to_national_in_cents",
        state_cents == _cents(national["estimate"]) and len(states) == 51,
        state_sum_cents=state_cents,
        national_cents=_cents(national["estimate"]),
        states=len(states),
    )
    checks.add(
        "every_geography_has_positive_se_and_moe90",
        all(
            row["standard_error"] > 0
            and row["margin_of_error_90"] == row["standard_error"] * MOE90_Z
            for row in rows
        ),
        geographies=len(rows),
    )
    checks.raise_failures()
    return {
        "release": release.survey_year,
        "source_id": release.source_id,
        "dataset_version": release.dataset_version,
        "population_period": release.population_period,
        "command": _command(
            "--aggregates",
            f"<aggregates>/{aggregate_path.name}",
            "--release",
            str(release.survey_year),
            "--write",
        ),
        "inputs": inputs,
        "national": {
            "estimate": national["estimate"],
            "standard_error": national["standard_error"],
            "margin_of_error_90": national["margin_of_error_90"],
        },
        "cited_fns_benchmark": {
            "value": expected.cited_fns_benchmark,
            "basis": expected.cited_fns_benchmark_basis,
            "in_chronicle": False,
            "share_percent": share,
            "ratio": national["estimate"] / expected.cited_fns_benchmark,
        },
        "state_sums": {
            "state_count": len(states),
            "estimate_cents": state_cents,
            "national_estimate_cents": _cents(national["estimate"]),
        },
        "checks": checks.rows,
        "all_passed": all(row["passed"] for row in checks.rows),
        "rows": rows,
    }


def write_results_block(path: Path, key: str, block: Mapping[str, Any]) -> dict[str, Any]:
    """Replace one release block of verification_results.json, keeping the other."""

    payload: dict[str, Any] = {}
    if path.exists():
        payload = json.loads(path.read_text())
        if payload.get("schema_version") != RESULTS_SCHEMA:
            raise ValueError(f"{path} is not a {RESULTS_SCHEMA} file")
    payload["schema_version"] = RESULTS_SCHEMA
    payload["integration_id"] = "census_cps_asec_2026"
    payload[key] = _json(dict(block))
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return payload


# ---------------------------------------------------------------------------
# --all-facts: classify and execute every Chronicle fact


def load_fact_directory(directory: Path) -> tuple[tuple[FactContract, ...], list[dict[str, Any]]]:
    """Read every ``*.jsonl`` of normalized facts; fact keys must be unique."""

    files = sorted(directory.glob("*.jsonl"))
    if not files:
        raise FileNotFoundError(f"no *.jsonl fact files in {directory}")
    facts: list[FactContract] = []
    seen: dict[str, str] = {}
    inputs = []
    for path in files:
        loaded = _load_facts(path)
        for fact in loaded:
            if fact.fact_key in seen:
                raise ValueError(
                    f"fact key {fact.fact_key} is in both {seen[fact.fact_key]} and {path.name}"
                )
            seen[fact.fact_key] = path.name
        facts.extend(loaded)
        inputs.append({"file": path.name, "fact_count": len(loaded), "sha256": _sha256(path)})
    return tuple(facts), inputs


def _age_bounds(fact: FactContract) -> list[dict[str, Any]]:
    return [
        constraint
        for constraint in fact.universe_constraints
        if isinstance(constraint, Mapping) and constraint.get("variable") == "age"
    ]


def _age_label(fact: FactContract) -> str | None:
    bounds = _age_bounds(fact)
    if not bounds:
        return None
    return " and ".join(f"age {bound.get('operator')} {bound.get('value')}" for bound in bounds)


def _pairs(pairs: Iterable[tuple[str, str]]) -> str:
    return ", ".join(" ".join(pair) for pair in pairs) or "none"


def _cell_reason(cell, alignment) -> str:
    """Why an executable cell is scored or not."""

    if cell.reason_code:
        return cell.reason_code
    parts = []
    if cell.score_eligible:
        parts.append("scored: exact mapping")
        parts.append(
            "calendar-year alignment anchor" if alignment is not None else "native period"
        )
        return ", ".join(parts)
    if cell.mapping_quality.value == "approximate":
        parts.append("approximate mapping")
    if alignment is not None:
        if alignment.alignment_model == "unadjusted_period_comparison":
            parts.append("unadjusted period comparison")
        elif not alignment.metadata.get("independent_group_score"):
            parts.append("repeat month of a calendar-year group")
    return "unscored: " + ("; ".join(parts) or "not score eligible")


def _cell_failures(executable, runner: CPSASECRunner) -> list[str]:
    """Execute cell by cell so a failure report names every failing cell."""

    failures = []
    by_key = {cell.fact_key: cell for cell in executable}
    for group in build_run_groups(executable):
        prepared = runner.prepare(group)
        for fact_key in group.fact_keys:
            try:
                estimate_with_sdr(by_key[fact_key].query, prepared)
            except ValueError as error:
                failures.append(f"{fact_key}: {error}")
    return failures


def build_coverage_report(
    facts_dir: Path,
    aggregate_path: Path,
    *,
    release: CPSASECRelease | int = 2026,
    integration_dir: Path = INTEGRATION,
    provenance: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    release = release_for(release)
    inputs = _aggregate_inputs(aggregate_path)
    overview = load_integration_overview(integration_dir / "overview.yaml")
    mappings = MappingRegistry.from_yaml(integration_dir / "mappings.yaml")
    loaded, fact_inputs = load_fact_directory(facts_dir)
    jurisdiction = scope_facts_to_jurisdictions(loaded, {ALL_FACTS_JURISDICTION})
    facts = exclude_facts_with_geography_ids(jurisdiction, RUN_EXCLUDED_GEOGRAPHY_IDS)
    fact_by_key = {fact.fact_key: fact for fact in facts}

    # The plan refuses, among other things, an executable age slice that splits
    # a top-coded A_AGE code; report that as a failed check.
    try:
        compiled = cps_asec_source_plan(overview, mappings, facts, require_fns_alignments=True)
    except ValueError as error:
        raise VerificationFailure(f"the CPS ASEC source plan refused the facts: {error}") from error
    plan, aligned_facts = compiled
    # The same gate as the full run: every January SNAP benefit and persons
    # anchor must be executable, be its group's anchor and carry its
    # benchmark, or the report would undercount silently.
    try:
        require_cps_asec_snap_anchors(facts, plan, aligned_facts, income_year=compiled.income_year)
    except ValueError as error:
        raise VerificationFailure(str(error)) from error
    anchor_period = TypedPeriod(kind="month", value=f"{compiled.income_year:04d}-01")
    snapshot_label = "unpinned-all-facts-" + hashlib.sha256(
        json.dumps(fact_inputs, sort_keys=True).encode()
    ).hexdigest()[:16]
    capabilities = build_full_capability_matrix(facts, [plan], snapshot_id=snapshot_label)
    executable = tuple(cell for cell in capabilities if cell.query is not None)
    runner = CPSASECRunner(aggregate_path, release)
    try:
        results = execute_cps_asec(build_run_groups(executable), executable, runner)
    except ValueError as error:
        failures = _cell_failures(executable, runner) or [str(error)]
        raise VerificationFailure(
            f"{len(failures)} executable CPS ASEC cells raised: " + "; ".join(failures[:20])
        ) from error
    if len(results) != len(executable):
        raise VerificationFailure("not every executable cell produced a result")
    scores = build_scored_results(facts, executable, results, aligned_facts)
    result_by_key = {result.fact_key: result for result in results}
    score_by_key = {score.fact_key: score for score in scores}
    alignment_by_id = {item.alignment_id: item for item in aligned_facts}

    # FNS's US Summary row less the 51-state benchmark must be the Guam and
    # US Virgin Islands monthly benefits, read from the facts the run excludes:
    # the total-benefit slice the national benchmark uses (its unit, entity
    # and level too, so a count or a household row cannot stand in for a
    # dollar total), exactly one fact per territory and month of the income
    # year.
    national_alignment = next(
        (
            item
            for item in compiled.fns.aligned_facts
            if fact_by_key[item.source_fact_key].measure == FNS_BENEFITS_MEASURE
            and fact_by_key[item.source_fact_key].geography_id == US_GEOID
            and item.metadata.get("independent_group_score")
        ),
        None,
    )
    territory_facts = [
        fact
        for fact in jurisdiction
        if fact.geography_id in TERRITORY_GEOGRAPHY_IDS
        and fact.source == FNS_SOURCE
        and fact.measure == FNS_BENEFITS_MEASURE
        and fact.unit == TERRITORY_FACT_UNIT
        and fact.entity == TERRITORY_FACT_ENTITY
        and fact.geography_level == TERRITORY_FACT_LEVEL
        and fact.period.kind == "month"
        and fact.period.value.startswith(f"{compiled.income_year:04d}-")
        and not fact.dimensions
        and tuple(fact.universe_constraints) == FNS_UNIVERSE_CONSTRAINTS
    ]
    expected_months = {
        (geography_id, f"{compiled.income_year:04d}-{month:02d}")
        for geography_id in TERRITORY_GEOGRAPHY_IDS
        for month in range(1, 13)
    }
    found_months = Counter((fact.geography_id, fact.period.value) for fact in territory_facts)
    missing_months = sorted(expected_months - set(found_months))
    duplicated_months = sorted(key for key, count in found_months.items() if count > 1)
    unexpected_months = sorted(set(found_months) - expected_months)
    if missing_months or duplicated_months or unexpected_months:
        raise VerificationFailure(
            "the territory check needs one FNS total benefit fact "
            f"({TERRITORY_FACT_UNIT}, {TERRITORY_FACT_ENTITY}, {TERRITORY_FACT_LEVEL} level, "
            "no dimensions, the SNAP universe) for each of Guam "
            f"and the US Virgin Islands in each month of {compiled.income_year} "
            f"({len(expected_months)} facts), found {len(territory_facts)}; "
            f"missing: {_pairs(missing_months)}; duplicated: {_pairs(duplicated_months)}; "
            f"unexpected: {_pairs(unexpected_months)}"
        )
    territory_total = sum((fact.value for fact in territory_facts), Decimal(0))
    territory_difference = (
        Decimal(str(national_alignment.metadata.get("territory_difference")))
        if national_alignment is not None
        else None
    )
    if territory_difference != territory_total:
        raise VerificationFailure(
            f"US Summary minus the 51-state SNAP benchmark is {territory_difference}, but "
            f"the {len(territory_facts)} Guam and US Virgin Islands monthly benefit facts "
            f"of {compiled.income_year} sum to {territory_total}"
        )

    age_cells = 0
    for cell in executable:
        bounds = _age_bounds(fact_by_key[cell.fact_key])
        if bounds:
            select_age_codes(bounds)  # raises on a split top code
            age_cells += 1

    # Unscored repeat months of one FNS group carry the anchor's estimate and
    # benchmark; they are listed by key under their anchor, not repeated.
    repeat_of: dict[str, str] = {}
    for cell in executable:
        alignment = alignment_by_id.get(cell.alignment_id or "")
        if alignment is None or alignment.alignment_model != "fns_monthly_calendar_year":
            continue
        anchor_id = alignment.metadata.get("group_anchor_alignment_id")
        if anchor_id and anchor_id != alignment.alignment_id:
            repeat_of[cell.fact_key] = alignment_by_id[anchor_id].source_fact_key

    columns = [
        "fact_key", "mapping_id", "source", "measure", "period", "geography_id", "age",
        "status", "score_eligible", "estimate", "benchmark", "benchmark_period",
        "benchmark_basis", "ratio", "standard_error", "margin_of_error_90",
        "reason", "repeat_months",
    ]
    repeats_by_anchor: dict[str, list[str]] = defaultdict(list)
    for fact_key, anchor_key in repeat_of.items():
        repeats_by_anchor[anchor_key].append(fact_key)
    fact_rows: list[list[Any]] = []
    for cell in sorted(executable, key=lambda item: (item.mapping_id or "", fact_by_key[item.fact_key].geography_id, fact_by_key[item.fact_key].period.canonical, item.fact_key)):
        if cell.fact_key in repeat_of:
            continue
        fact = fact_by_key[cell.fact_key]
        result = result_by_key[cell.fact_key]
        score = score_by_key[cell.fact_key]
        fact_rows.append(
            [
                cell.fact_key,
                cell.mapping_id,
                fact.source,
                fact.measure,
                fact.period.canonical,
                fact.geography_id,
                _age_label(fact),
                cell.status.value,
                cell.score_eligible,
                str(result.estimate),
                str(score.benchmark_value),
                score.benchmark_period.canonical,
                score.benchmark_basis,
                _ratio(result.estimate, score.benchmark_value),
                str(result.standard_error.quantize(Decimal("0.01"))),
                str(result.margin_of_error_90.quantize(Decimal("0.01"))),
                _cell_reason(cell, alignment_by_id.get(cell.alignment_id or "")),
                sorted(repeats_by_anchor.get(cell.fact_key, [])),
            ]
        )

    by_mapping: dict[str, list] = defaultdict(list)
    for cell in capabilities:
        if cell.mapping_id:
            by_mapping[cell.mapping_id].append(cell)
    mapping_rows = []
    for mapping in mappings.mappings:
        cells = by_mapping.get(mapping.mapping_id, [])
        executable_cells = [cell for cell in cells if cell.query is not None]
        mapping_rows.append(
            {
                "mapping_id": mapping.mapping_id,
                "statistic": mapping.source_expression,
                "mapping_quality": mapping.mapping_quality.value,
                "calibration_exposure": mapping.calibration_exposure.value,
                "chronicle_sources": sorted(mapping.selector.sources),
                "units": sorted(mapping.selector.units),
                "chronicle_measures": sorted(mapping.selector.measures),
                "matched_cells": len(cells),
                "executable_cells": len(executable_cells),
                "score_eligible_cells": sum(cell.score_eligible for cell in cells),
                "periods": dict(
                    sorted(Counter(fact_by_key[cell.fact_key].period.canonical for cell in executable_cells).items())
                ),
                "statuses": dict(sorted(Counter(cell.status.value for cell in cells).items())),
                "reasons": dict(
                    sorted(Counter(cell.reason_code or "executable" for cell in cells).items())
                ),
                "headline": _headline(
                    mapping.mapping_id,
                    executable_cells,
                    fact_by_key,
                    result_by_key,
                    score_by_key,
                    runner,
                    alignment_by_id,
                ),
                "note": MAPPING_NOTES.get(mapping.mapping_id),
            }
        )

    uncovered = [cell for cell in capabilities if cell.query is None]
    excluded_keys = {
        key for mapping in mappings.mappings for key in mapping.selector.excluded_fact_keys
    }

    def uncovered_reason(cell) -> str | None:
        if cell.fact_key in excluded_keys:
            return EXCLUDED_FACT_KEY
        return cell.reason_code

    by_source_reason = Counter(
        (fact_by_key[cell.fact_key].source, cell.status.value, uncovered_reason(cell))
        for cell in uncovered
    )
    by_measure_reason = Counter(
        (
            fact_by_key[cell.fact_key].source,
            fact_by_key[cell.fact_key].measure,
            cell.status.value,
            uncovered_reason(cell),
        )
        for cell in uncovered
    )
    summary = {
        "input_fact_count": len(loaded),
        "non_us_fact_count": len(loaded) - len(jurisdiction),
        "excluded_territory_fact_count": len(jurisdiction) - len(facts),
        "classified_fact_count": len(facts),
        "executable_cells": len(executable),
        "score_eligible_cells": sum(cell.score_eligible for cell in capabilities),
        "uncovered_facts": len(uncovered),
        "age_bounded_executable_cells": age_cells,
        "by_status": dict(sorted(Counter(cell.status.value for cell in capabilities).items())),
        "executed_results": len(results),
        "results_with_positive_se": sum(
            result.standard_error is not None and result.standard_error > 0 for result in results
        ),
        "zero_estimate_cells": sorted(
            result.fact_key for result in results if result.estimate == 0
        ),
    }
    payload = {
        "schema_version": COVERAGE_SCHEMA,
        "source_id": release.source_id,
        "dataset_version": release.dataset_version,
        "chronicle_snapshot_id_of_integration": overview.chronicle_snapshot_id,
        "classification_snapshot_label": snapshot_label,
        "command": _command(
            "--aggregates", f"<aggregates>/{aggregate_path.name}", "--all-facts", "<normalized-facts-dir>"
        ),
        "scope": {
            "jurisdiction": ALL_FACTS_JURISDICTION,
            "excluded_geography_ids": sorted(RUN_EXCLUDED_GEOGRAPHY_IDS),
        },
        "inputs": {"aggregate": inputs, "fact_files": fact_inputs},
        "input_provenance": _json(dict(provenance or {})),
        "alignment_diagnostics": {
            "alignment_count": len(plan.alignments),
            # Every group's January alignment, SNAP households included.
            "declared_anchor_count": compiled.fns.to_dict()["declared_anchor_count"],
            # Cells scored after mapping; equals summary.score_eligible_cells.
            "score_eligible_cell_count": compiled.score_eligible_cell_count,
            # Executed January benefit anchors, scored or not (the gate above
            # requires one for the nation and each state).
            "snap_anchor_count": sum(
                fact_by_key[cell.fact_key].measure == FNS_BENEFITS_MEASURE
                and fact_by_key[cell.fact_key].period == anchor_period
                for cell in executable
            ),
            "fns_group_statuses": compiled.fns.to_dict()["group_statuses"],
            "territory_difference": {
                "us_summary_less_51_state_benchmark": str(territory_difference),
                "guam_and_virgin_islands_monthly_benefits": str(territory_total),
                "territory_fact_count": len(territory_facts),
            },
            "unadjusted": compiled.unadjusted.to_dict(),
        },
        "summary": summary,
        "mappings": mapping_rows,
        "uncovered_by_source_and_reason": [
            {
                "source": source,
                "status": status,
                "reason": reason,
                "meaning": REASON_TEXT.get(reason or "", reason),
                "facts": count,
            }
            for (source, status, reason), count in sorted(by_source_reason.items())
        ],
        "uncovered_by_measure_and_reason": [
            {"source": source, "measure": measure, "status": status, "reason": reason, "facts": count}
            for (source, measure, status, reason), count in sorted(by_measure_reason.items())
        ],
        "fact_rows": {
            "note": (
                "One row per executable cell, except the eleven unscored months of "
                "each FNS monthly group, which carry their anchor's estimate and "
                "benchmark and are listed by key in the anchor's repeat_months. "
                "Facts that are not covered are summarized by source, measure, "
                "status and reason, not listed one by one, to keep this file small."
            ),
            "columns": columns,
            "rows": fact_rows,
        },
    }
    return payload, render_coverage_markdown(payload)


def _is_unadjusted(cell, alignment_by_id) -> bool:
    alignment = alignment_by_id.get(cell.alignment_id or "")
    return alignment is not None and alignment.alignment_model == UNADJUSTED_ALIGNMENT_MODEL


def _headline(
    mapping_id, executable_cells, fact_by_key, result_by_key, score_by_key, runner, alignment_by_id
):
    """The national comparison for one mapping, or the 51-state sum."""

    def row(cell, label=None):
        fact = fact_by_key[cell.fact_key]
        result = result_by_key[cell.fact_key]
        score = score_by_key[cell.fact_key]
        return {
            "basis": "national cell",
            "label": label or _age_label(fact) or "all ages",
            "fact_key": cell.fact_key,
            "period": fact.period.canonical,
            "benchmark_period": score.benchmark_period.canonical,
            "estimate": str(result.estimate),
            "benchmark": str(score.benchmark_value),
            "ratio": _ratio(result.estimate, score.benchmark_value),
            "standard_error": str(result.standard_error.quantize(Decimal("0.01"))),
            "score_eligible": cell.score_eligible,
            "unadjusted_period_comparison": _is_unadjusted(cell, alignment_by_id),
        }

    def repeat_month(cell) -> bool:
        alignment = alignment_by_id.get(cell.alignment_id or "")
        return (
            alignment is not None
            and alignment.alignment_model == FNS_ALIGNMENT_MODEL
            and not alignment.metadata.get("independent_group_score")
        )

    # An FNS group's eleven repeat months carry its January comparison, so an
    # unscored group (SNAP persons) still shows only its January anchor.
    national = [
        cell
        for cell in executable_cells
        if fact_by_key[cell.fact_key].geography_id == US_GEOID and not repeat_month(cell)
    ]
    scored = [cell for cell in national if cell.score_eligible]
    if scored:
        return [row(cell) for cell in scored]
    if national:
        whole = [cell for cell in national if not _age_bounds(fact_by_key[cell.fact_key])]
        return [row(cell) for cell in (whole or national)]
    states = [
        cell
        for cell in executable_cells
        if fact_by_key[cell.fact_key].geography_id in STATE_GEOIDS
    ]
    periods = {fact_by_key[cell.fact_key].period.canonical for cell in states}
    if len(states) != len(STATE_GEOIDS) or len(periods) != 1 or any(
        _age_bounds(fact_by_key[cell.fact_key]) for cell in states
    ):
        return []
    template = states[0]
    query = dataclasses.replace(
        template.query,
        constraints=tuple(
            {"dimension": "__geography__", "value": US_GEOID}
            if isinstance(item, Mapping) and item.get("dimension") == "__geography__"
            else item
            for item in template.query.constraints
        ),
    )
    group = next(
        group for group in build_run_groups((template,)) if template.fact_key in group.fact_keys
    )
    prepared = runner.prepare(group)
    estimate = estimate_with_sdr(query, prepared)
    # Compare the integer point totals the estimates are divided from, not
    # the estimates: each is its point total over the statistic's
    # point_denominator (1,200 for TANF) rounded to Decimal's 28 digits, so
    # the rounded state quotients can sum to one last digit more or less than
    # the national quotient while the totals agree exactly. The execution
    # results carry only the quotient; the prepared aggregate the states were
    # read from carries the points.
    statistic = template.query.value_expression
    statistic = ENTITY_ONES[prepared.entity] if statistic == "__ones__" else statistic

    def point_total(geography_id: str) -> int:
        return int(prepared.points[prepared.row_index[(statistic, geography_id, ALL_AGES)]])

    state_points = sum(point_total(fact_by_key[cell.fact_key].geography_id) for cell in states)
    if state_points != point_total(US_GEOID):
        raise VerificationFailure(
            f"{mapping_id}: the 51 state point totals sum to {state_points}, not the "
            f"national {point_total(US_GEOID)}"
        )
    benchmark = sum((score_by_key[cell.fact_key].benchmark_value for cell in states), Decimal(0))
    return [
        {
            "basis": "sum of 51 state cells",
            "label": "all ages",
            "fact_key": None,
            "period": periods.pop(),
            "benchmark_period": score_by_key[template.fact_key].benchmark_period.canonical,
            "estimate": str(estimate.estimate),
            "benchmark": str(benchmark),
            "ratio": _ratio(estimate.estimate, benchmark),
            "standard_error": str(estimate.standard_error.quantize(Decimal("0.01"))),
            "score_eligible": False,
            "unadjusted_period_comparison": _is_unadjusted(template, alignment_by_id),
        }
    ]


def _money_or_count(value: str, unit_is_usd: bool) -> str:
    number = Decimal(value)
    if unit_is_usd:
        return f"${number / Decimal(10) ** 9:,.2f}B"
    if abs(number) >= 10**6:
        return f"{number / Decimal(10) ** 6:,.2f}M"
    return f"{number:,.0f}"


def render_coverage_markdown(payload: Mapping[str, Any]) -> str:
    summary = payload["summary"]
    lines = [
        "# Raw CPS ASEC 2026 coverage report",
        "",
        "Generated by `scripts/verify_cps_asec_adapter.py --all-facts` from "
        "`coverage_report.json`. Every executable cell was executed against the "
        f"aggregate `{payload['inputs']['aggregate']['aggregate_file']}` "
        f"(sha256 `{payload['inputs']['aggregate']['aggregate_sha256']}`); none raised.",
        "",
    ]
    notes = (payload.get("input_provenance") or {}).get("notes") or []
    if notes:
        lines += ["## Inputs", ""]
        lines += [f"- {note}" for note in notes]
        lines.append("")
    lines += [
        "## Counts",
        "",
        "| | Cells |",
        "|---|---:|",
        f"| Facts read | {summary['input_fact_count']:,} |",
        f"| Outside the US jurisdiction | {summary['non_us_fact_count']:,} |",
        f"| Guam and US Virgin Islands (excluded as in the run) | {summary['excluded_territory_fact_count']:,} |",
        f"| Facts classified | {summary['classified_fact_count']:,} |",
        f"| Executable | {summary['executable_cells']:,} |",
        f"| Score-eligible | {summary['score_eligible_cells']:,} |",
        f"| Not covered | {summary['uncovered_facts']:,} |",
        "",
        "Executable cells by status: "
        + ", ".join(
            f"{status} {count:,}"
            for status, count in summary["by_status"].items()
            if status in {"evaluable_direct", "evaluable_projected", "approximate_mapping"}
        )
        + f". {summary['age_bounded_executable_cells']:,} executable cells carry age bounds; none splits "
        "the top-coded `A_AGE` codes 80 (80-84) or 85 (85+). "
        f"{len(summary['zero_estimate_cells'])} cells estimate zero (no sample records).",
        "",
        "## Per variable",
        "",
        "Cells counts executable cells. The comparison is the national cell; "
        "where a mapping has only state facts, it is the sum of the 51 state "
        "benchmarks against the national estimate of the same statistic (51 "
        "states summed). The period is the benchmark period, except for an "
        "unadjusted comparison, which sets the published value for its own "
        "period, unadjusted, against the survey period compared. The ratio is "
        "estimate / benchmark; the standard error uses the 160 successive "
        "difference replicates. For SNAP the row is the January anchor, which "
        "carries the calendar-2025 benchmark.",
        "",
        "| Variable | Chronicle measure | Cells | Score-eligible | Comparison | Estimate | Benchmark | Ratio | SE | Quality and reason |",
        "|---|---|---:|---:|---|---:|---:|---:|---:|---|",
    ]
    for mapping in payload["mappings"]:
        usd = mapping["units"] == ["usd"]
        headline = mapping["headline"]
        columns = {"comparison": [], "estimate": [], "benchmark": [], "ratio": [], "se": []}
        for item in headline:
            label = ["nation" if item["basis"] == "national cell" else "51 states summed"]
            if item["label"] != "all ages":
                label.append(item["label"])
            if item.get("unadjusted_period_comparison"):
                # The published value for its own period, set unadjusted
                # against the survey period.
                label.append(
                    f"{item['period']} unadjusted, survey period compared "
                    f"{item['benchmark_period']}"
                )
            else:
                label.append(item["benchmark_period"])
            columns["comparison"].append(", ".join(label))
            columns["estimate"].append(_money_or_count(item["estimate"], usd))
            columns["benchmark"].append(_money_or_count(item["benchmark"], usd))
            columns["ratio"].append(item["ratio"] or "n/a")
            columns["se"].append(_money_or_count(item["standard_error"], usd))
        cells = {
            key: "<br>".join(values) if values else "none executable"
            for key, values in columns.items()
        }
        lines.append(
            f"| `{mapping['statistic']}` ({mapping['mapping_id'].removeprefix('census-cps-asec-')}) "
            f"| {', '.join(mapping['chronicle_measures'])} "
            f"| {mapping['executable_cells']:,} | {mapping['score_eligible_cells']:,} "
            f"| {cells['comparison']} | {cells['estimate']} | {cells['benchmark']} "
            f"| {cells['ratio']} | {cells['se']} "
            f"| {mapping['mapping_quality'].capitalize()}: {mapping['note'] or ''} |"
        )
    lines += [
        "",
        "## Not covered, by source and reason",
        "",
        "`coverage_report.json` breaks these down by measure "
        "(`uncovered_by_measure_and_reason`).",
        "",
        "| Source | Reason | Meaning | Facts |",
        "|---|---|---|---:|",
    ]
    for row in payload["uncovered_by_source_and_reason"]:
        lines.append(
            f"| {row['source']} | `{row['reason']}` | {row['meaning']} | {row['facts']:,} |"
        )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--aggregates", required=True, type=Path)
    parser.add_argument("--release", type=int, default=2026, choices=(2025, 2026))
    parser.add_argument(
        "--fns-facts",
        type=Path,
        default=FNS_FIXTURE,
        help=(
            "FNS monthly facts JSONL; a manifest.json beside it must record its "
            "normalized_facts_sha256 and fact_count"
        ),
    )
    parser.add_argument(
        "--all-facts",
        type=Path,
        help="directory of normalized FactContract *.jsonl files to classify and execute",
    )
    parser.add_argument(
        "--input-provenance",
        type=Path,
        help="optional JSON describing how the --all-facts inputs were assembled",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help=(
            "replace the committed verification_results.json block, or with "
            "--all-facts the committed coverage_report.json and .md"
        ),
    )
    parser.add_argument("--results", type=Path, help="write the results block to this file")
    parser.add_argument("--coverage-json", type=Path, help="write the coverage JSON here")
    parser.add_argument("--coverage-md", type=Path, help="write the coverage markdown here")
    arguments = parser.parse_args(argv)
    # Nothing is written unless asked, so the harness gate leaves tracked
    # files untouched.
    results_path = arguments.results or (RESULTS_PATH if arguments.write else None)
    coverage_json = arguments.coverage_json or (COVERAGE_JSON_PATH if arguments.write else None)
    coverage_md = arguments.coverage_md or (COVERAGE_MD_PATH if arguments.write else None)

    if arguments.all_facts is not None:
        if arguments.release != 2026:
            raise SystemExit("--all-facts runs against the 2026 release only")
        provenance = (
            json.loads(arguments.input_provenance.read_text())
            if arguments.input_provenance
            else None
        )
        payload, markdown = build_coverage_report(
            arguments.all_facts, arguments.aggregates, provenance=provenance
        )
        if coverage_json is not None:
            coverage_json.write_text(json.dumps(_json(payload), indent=1, sort_keys=True) + "\n")
        if coverage_md is not None:
            coverage_md.write_text(markdown)
        print(json.dumps(payload["summary"], indent=2, sort_keys=True))
        return
    if arguments.release == 2026:
        block = verify_release_2026(arguments.aggregates, fns_facts_path=arguments.fns_facts)
        key = "release_2026"
    else:
        block = verify_survey_side(arguments.aggregates)
        key = "release_2025"
    if results_path is not None:
        write_results_block(results_path, key, block)
    print(json.dumps(_json(block["checks"]), indent=2))


if __name__ == "__main__":
    main()
