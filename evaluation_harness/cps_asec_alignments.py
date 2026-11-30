"""Period alignments for the Raw CPS ASEC source.

The CPS ASEC asks about income received in the calendar year before the
February-April interview, so a release with income year 2025 is compared with
benchmarks for calendar year 2025. Chronicle publishes the comparable
administrative series at other periods:

* USDA FNS SNAP facts are monthly. Twelve months of one geography form one
  calendar-year benchmark: benefits are summed and participant counts are
  averaged. Every month keeps its own aligned fact (so every Chronicle cell has
  a benchmark), but only the January fact is the group's anchor, scored when
  its measure's mapping is exact; the other eleven months are unscored repeats
  of the same comparison. After the 2026-11-30 definitional audit both SNAP
  mappings are approximate, so the anchors are executed and shown, not scored.
* CMS Medicaid/CHIP enrollment (December), SSA SSI recipients (December) and
  ACF TANF caseloads (fiscal year) are compared without any adjustment. Those
  alignments are approximate and never score eligible; their benchmark basis
  names the gap.

A national SNAP benchmark is computed from the 50 states and DC, not from the
FNS US Summary rows, because the US Summary includes Guam and the US Virgin
Islands, which the CPS ASEC does not represent. The US Summary value and the
territory difference are kept in the aligned-fact metadata.

Incomplete or absent monthly groups are skipped and reported, never raised:
``chronicle review`` also builds a plan for the snapshot that a review starts
from, which may carry only some months of the income year. A caller that needs
the SNAP comparison asks for it explicitly: ``require_fns_alignments=True``
fails when no group is complete, and ``require_cps_asec_snap_anchors`` (called
by the full run, the verifier's all-facts mode and the review of a candidate
snapshot) fails unless every January SNAP anchor is present.

``cps_asec_source_plan`` also refuses, when the plan is built, any executable
query whose age constraints the executor's ``select_age_codes`` rejects (a
bound that splits the 80-84 or 85+ top code), so ``chronicle review`` cannot
approve a snapshot whose run would raise for that reason.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import TYPE_CHECKING, Any, Iterable, Iterator

from .adapters.cps_asec import select_age_codes
from .contracts import (
    AlignedFact,
    AlignmentQuality,
    CapabilityResult,
    FactContract,
    MappingQuality,
    TypedPeriod,
)
from .full_run import SourcePlan
from .mappings import MappingRegistry
from .planner import AlignmentDeclaration, CapabilityPlanner

if TYPE_CHECKING:
    from .integration import IntegrationOverview


CPS_ASEC_ALIGNMENT_COMPILER = "cps_asec_period_alignments"
CPS_ASEC_ALIGNMENT_VERSION = "cps-asec-period-alignments.v1"

FNS_SOURCE = "usda_snap"
FNS_BENEFITS_MEASURE = "usda_snap.monthly_benefits"
FNS_PERSONS_MEASURE = "usda_snap.monthly_participating_persons"
FNS_HOUSEHOLDS_MEASURE = "usda_snap.monthly_participating_households"
FNS_ALIGNMENT_MODEL = "fns_monthly_calendar_year"
FNS_UNIVERSE_CONSTRAINTS: tuple[dict[str, str], ...] = (
    {"domain": "supplemental_nutrition_assistance_program"},
)


@dataclass(frozen=True)
class _FnsMeasureRule:
    aggregation: str
    unit: str


# Benefits are flows (sum the months); participants are monthly counts (average them).
FNS_MONTHLY_MEASURES: dict[str, _FnsMeasureRule] = {
    FNS_BENEFITS_MEASURE: _FnsMeasureRule(aggregation="sum", unit="usd"),
    FNS_PERSONS_MEASURE: _FnsMeasureRule(aggregation="mean", unit="count"),
    FNS_HOUSEHOLDS_MEASURE: _FnsMeasureRule(aggregation="mean", unit="count"),
}

NATIONAL_GEOGRAPHY_ID = "0100000US"
STATE_GEOGRAPHY_PREFIX = "0400000US"
# The 50 states and DC: the CPS ASEC GESTFIPS universe. Territories (for
# example Guam 66 and the US Virgin Islands 78) are outside it.
FIFTY_STATES_DC_FIPS: tuple[str, ...] = (
    "01", "02", "04", "05", "06", "08", "09", "10", "11", "12", "13",
    "15", "16", "17", "18", "19", "20", "21", "22", "23", "24", "25",
    "26", "27", "28", "29", "30", "31", "32", "33", "34", "35", "36",
    "37", "38", "39", "40", "41", "42", "44", "45", "46", "47", "48",
    "49", "50", "51", "53", "54", "55", "56",
)
FIFTY_STATES_DC_GEOGRAPHY_IDS: tuple[str, ...] = tuple(
    STATE_GEOGRAPHY_PREFIX + fips for fips in FIFTY_STATES_DC_FIPS
)

UNADJUSTED_ALIGNMENT_MODEL = "unadjusted_period_comparison"

CMS_MEDICAID_MEASURES = frozenset(
    {
        "cms_medicaid.total_medicaid_enrollment",
        "cms_medicaid.total_medicaid_chip_enrollment",
        "cms_medicaid.total_chip_enrollment",
        "cms_medicaid.total_adult_medicaid_enrollment",
        "cms_medicaid.medicaid_chip_child_enrollment",
    }
)
SSA_SSI_RECIPIENT_MEASURES = frozenset({"ssa.ssi_federal_payment_recipient_count"})
ACF_TANF_CASELOAD_MEASURES = frozenset(
    {
        "hhs_acf_tanf.average_monthly_tanf_total_families",
        "hhs_acf_tanf.average_monthly_tanf_one_parent_families",
        "hhs_acf_tanf.average_monthly_tanf_two_parent_families",
        "hhs_acf_tanf.average_monthly_tanf_no_parent_families",
        "hhs_acf_tanf.average_monthly_tanf_total_recipients",
        "hhs_acf_tanf.average_monthly_tanf_adult_recipients",
        "hhs_acf_tanf.average_monthly_tanf_child_recipients",
    }
)

# Decimal places kept when a twelve-month mean does not terminate (a total
# that is not a multiple of 3 divided by 12). The exact total is kept in the
# metadata, so the rational benchmark is always recoverable.
MEAN_DECIMAL_PLACES = 12

_EXACT_CONTEXT = Context(
    prec=60,
    rounding=ROUND_HALF_EVEN,
    traps=[InvalidOperation, DivisionByZero, Overflow, Inexact],
)
_DIVISION_CONTEXT = Context(
    prec=60,
    rounding=ROUND_HALF_EVEN,
    traps=[InvalidOperation, DivisionByZero, Overflow],
)


def _exact_sum(values: Iterable[Decimal]) -> Decimal:
    """Sum Decimals, raising instead of rounding."""

    with localcontext(_EXACT_CONTEXT):
        total = Decimal(0)
        for value in values:
            total += value
        return total


def _mean_of_twelve(total: Decimal) -> Decimal:
    with localcontext(_DIVISION_CONTEXT) as context:
        context.clear_flags()
        mean = total / 12
        if context.flags[Inexact]:
            mean = mean.quantize(Decimal(1).scaleb(-MEAN_DECIMAL_PLACES))
        return mean


def _months(year: int) -> tuple[str, ...]:
    return tuple(f"{year:04d}-{month:02d}" for month in range(1, 13))


# --------------------------------------------------------------------------
# FNS monthly SNAP facts -> calendar year
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class FnsGroupDiagnostic:
    """What happened to one (measure, geography) group of monthly facts.

    ``status`` is one of:

    * ``aligned``: all twelve months present; aligned facts were compiled.
    * ``incomplete``: some, not all, of the twelve months are present.
    * ``absent``: none of the twelve months are present.
    * ``state_groups_incomplete``: national months are complete, but not all
      51 state and DC groups are, so no national benchmark can be formed.
    * ``outside_fifty_states_dc``: a geography the CPS ASEC does not
      represent (a territory or another level); never aligned.
    """

    measure: str
    geography_id: str
    status: str
    months_present: tuple[str, ...]
    months_missing: tuple[str, ...]
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "measure": self.measure,
            "geography_id": self.geography_id,
            "status": self.status,
            "months_present": list(self.months_present),
            "months_missing": list(self.months_missing),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class FnsCalendarYearAlignments:
    """Compiled FNS alignments and the per-group diagnostics.

    Unpacks as ``(declarations, aligned_facts)``, the shape design section 5
    gives every alignment compiler; diagnostics are on ``diagnostics``.
    """

    year: int
    declarations: tuple[AlignmentDeclaration, ...]
    aligned_facts: tuple[AlignedFact, ...]
    diagnostics: tuple[FnsGroupDiagnostic, ...]
    excluded_fact_keys: tuple[str, ...] = ()

    def __iter__(self) -> Iterator[Any]:
        yield self.declarations
        yield self.aligned_facts

    @property
    def aligned_groups(self) -> tuple[FnsGroupDiagnostic, ...]:
        return tuple(row for row in self.diagnostics if row.status == "aligned")

    @property
    def skipped_groups(self) -> tuple[FnsGroupDiagnostic, ...]:
        return tuple(row for row in self.diagnostics if row.status != "aligned")

    def to_dict(self) -> dict[str, Any]:
        statuses: dict[str, int] = {}
        for row in self.diagnostics:
            statuses[row.status] = statuses.get(row.status, 0) + 1
        # Declared anchors: every group's January alignment, households included.
        # Only the measures a mapping scores become score-eligible cells (see
        # CpsAsecSourcePlan.score_eligible_cell_count).
        return {
            "year": self.year,
            "alignment_count": len(self.aligned_facts),
            "declared_anchor_count": sum(
                declaration.score_eligible for declaration in self.declarations
            ),
            "group_statuses": dict(sorted(statuses.items())),
            "skipped_groups": [row.to_dict() for row in self.skipped_groups],
            "excluded_fact_keys": list(self.excluded_fact_keys),
        }


@dataclass(frozen=True)
class _MonthlyGroup:
    measure: str
    geography_id: str
    by_month: dict[str, FactContract]


def _is_fns_monthly_candidate(fact: FactContract, year: int) -> bool:
    return (
        fact.source == FNS_SOURCE
        and fact.measure in FNS_MONTHLY_MEASURES
        and fact.period.kind == "month"
        and fact.period.value.startswith(f"{year:04d}-")
    )


def _is_total_slice(fact: FactContract) -> bool:
    return not fact.dimensions and tuple(fact.universe_constraints) == (
        FNS_UNIVERSE_CONSTRAINTS
    )


def _collect_fns_groups(
    facts: Iterable[FactContract], year: int
) -> tuple[dict[tuple[str, str], _MonthlyGroup], tuple[str, ...]]:
    groups: dict[tuple[str, str], _MonthlyGroup] = {}
    excluded: list[str] = []
    for fact in facts:
        if not _is_fns_monthly_candidate(fact, year):
            continue
        if not _is_total_slice(fact):
            excluded.append(fact.fact_key)
            continue
        rule = FNS_MONTHLY_MEASURES[fact.measure]
        if fact.unit != rule.unit:
            raise ValueError(
                f"FNS fact {fact.fact_key} ({fact.measure}) has unit "
                f"{fact.unit!r}; the calendar-year alignment requires "
                f"{rule.unit!r}"
            )
        if not fact.value.is_finite():
            raise ValueError(
                f"FNS fact {fact.fact_key} has a non-finite value {fact.value}"
            )
        key = (fact.measure, fact.geography_id)
        group = groups.setdefault(
            key,
            _MonthlyGroup(
                measure=fact.measure,
                geography_id=fact.geography_id,
                by_month={},
            ),
        )
        month = fact.period.value
        existing = group.by_month.get(month)
        if existing is not None:
            raise ValueError(
                f"FNS {fact.measure} has two facts for {fact.geography_id} "
                f"{month}: {existing.fact_key} and {fact.fact_key}"
            )
        if group.by_month:
            first = next(iter(group.by_month.values()))
            if (
                first.entity != fact.entity
                or first.geography_level != fact.geography_level
            ):
                raise ValueError(
                    f"FNS {fact.measure} facts for {fact.geography_id} mix "
                    f"entities or geography levels: {first.fact_key} and "
                    f"{fact.fact_key}"
                )
        group.by_month[month] = fact
    return groups, tuple(sorted(excluded))


def _aggregate(total: Decimal, aggregation: str) -> Decimal:
    if aggregation == "sum":
        return total
    if aggregation == "mean":
        return _mean_of_twelve(total)
    raise ValueError(f"unknown FNS aggregation {aggregation!r}")


def _fns_alignment_id(source_id: str, year: int, fact_key: str) -> str:
    return f"{source_id}:{FNS_ALIGNMENT_MODEL}_{year}:{fact_key}"


def _group_alignments(
    group: _MonthlyGroup,
    *,
    source_id: str,
    year: int,
    aligned_value: Decimal,
    benchmark_basis: str,
    factor_sources: tuple[str, ...],
    extra_metadata: dict[str, Any],
) -> tuple[list[AlignmentDeclaration], list[AlignedFact]]:
    months = _months(year)
    members = [group.by_month[month] for month in months]
    anchor = members[0]
    anchor_id = _fns_alignment_id(source_id, year, anchor.fact_key)
    target = TypedPeriod(kind="calendar_year", value=f"{year:04d}")
    rule = FNS_MONTHLY_MEASURES[group.measure]
    declarations: list[AlignmentDeclaration] = []
    aligned: list[AlignedFact] = []
    for fact in members:
        is_anchor = fact is anchor
        alignment_id = _fns_alignment_id(source_id, year, fact.fact_key)
        aligned.append(
            AlignedFact(
                alignment_id=alignment_id,
                source_fact_key=fact.fact_key,
                observed_period=fact.period,
                observed_value=fact.value,
                target_period=target,
                aligned_value=aligned_value,
                alignment_model=FNS_ALIGNMENT_MODEL,
                alignment_version=CPS_ASEC_ALIGNMENT_VERSION,
                factor_sources=factor_sources,
                method_quality=AlignmentQuality.VALIDATED,
                backtest_error=None,
                metadata={
                    "alignment_kind": "calendar_year_aggregation",
                    "benchmark_basis": benchmark_basis,
                    "aggregation": rule.aggregation,
                    "calendar_year": year,
                    "measure": group.measure,
                    "geography_id": group.geography_id,
                    "input_fact_keys": [member.fact_key for member in members],
                    "independent_group_score": is_anchor,
                    "group_anchor_alignment_id": anchor_id,
                    **extra_metadata,
                },
            )
        )
        declarations.append(
            AlignmentDeclaration(
                alignment_id=alignment_id,
                source_id=source_id,
                measure=fact.measure,
                source_period=fact.period,
                target_period=target,
                quality=AlignmentQuality.VALIDATED,
                fact_key=fact.fact_key,
                score_eligible=is_anchor,
                semantic=False,
            )
        )
    return declarations, aligned


def _diagnostic(
    measure: str,
    geography_id: str,
    status: str,
    group: _MonthlyGroup | None,
    year: int,
    detail: str | None = None,
) -> FnsGroupDiagnostic:
    months = _months(year)
    present = tuple(
        month for month in months if group is not None and month in group.by_month
    )
    return FnsGroupDiagnostic(
        measure=measure,
        geography_id=geography_id,
        status=status,
        months_present=present,
        months_missing=tuple(month for month in months if month not in present),
        detail=detail,
    )


def compile_fns_monthly_calendar_year(
    facts: Iterable[FactContract],
    *,
    source_id: str,
    year: int,
) -> FnsCalendarYearAlignments:
    """Align FNS monthly SNAP facts to one calendar-year benchmark per group.

    Groups are (measure, geography_id) over the total SNAP slice (no
    dimensions, the SNAP universe only). A state or DC group with all twelve
    months of ``year`` is aligned to the sum (benefits) or mean (participant
    counts) of its months. The national group is aligned to the same
    arithmetic over all 51 state and DC groups and requires each of them to
    be complete. Incomplete and absent groups are skipped and reported.
    Duplicate months, a unit other than the measure's, mixed entities or
    levels in one group, and non-finite values raise.
    """

    if not source_id:
        raise ValueError("FNS calendar-year alignment requires a source_id")
    if isinstance(year, bool) or not isinstance(year, int):
        raise ValueError(f"FNS calendar-year alignment year is invalid: {year!r}")
    groups, excluded = _collect_fns_groups(facts, year)
    months = _months(year)
    state_ids = frozenset(FIFTY_STATES_DC_GEOGRAPHY_IDS)

    declarations: list[AlignmentDeclaration] = []
    aligned: list[AlignedFact] = []
    diagnostics: list[FnsGroupDiagnostic] = []
    for measure in sorted(FNS_MONTHLY_MEASURES):
        rule = FNS_MONTHLY_MEASURES[measure]
        state_totals: dict[str, Decimal] = {}
        state_anchor_ids: list[str] = []
        for geography_id in FIFTY_STATES_DC_GEOGRAPHY_IDS:
            group = groups.get((measure, geography_id))
            if group is None:
                diagnostics.append(
                    _diagnostic(measure, geography_id, "absent", None, year)
                )
                continue
            if len(group.by_month) != len(months):
                diagnostics.append(
                    _diagnostic(measure, geography_id, "incomplete", group, year)
                )
                continue
            members = [group.by_month[month] for month in months]
            total = _exact_sum(member.value for member in members)
            state_totals[geography_id] = total
            group_declarations, group_aligned = _group_alignments(
                group,
                source_id=source_id,
                year=year,
                aligned_value=_aggregate(total, rule.aggregation),
                benchmark_basis=(
                    f"fns_state_months_calendar_year_{rule.aggregation}"
                ),
                factor_sources=tuple(member.fact_key for member in members),
                extra_metadata={"calendar_year_total": str(total)},
            )
            state_anchor_ids.append(group_aligned[0].alignment_id)
            declarations.extend(group_declarations)
            aligned.extend(group_aligned)
            diagnostics.append(
                _diagnostic(measure, geography_id, "aligned", group, year)
            )

        national = groups.get((measure, NATIONAL_GEOGRAPHY_ID))
        if national is None:
            diagnostics.append(
                _diagnostic(measure, NATIONAL_GEOGRAPHY_ID, "absent", None, year)
            )
        elif len(national.by_month) != len(months):
            diagnostics.append(
                _diagnostic(
                    measure, NATIONAL_GEOGRAPHY_ID, "incomplete", national, year
                )
            )
        elif len(state_totals) != len(FIFTY_STATES_DC_GEOGRAPHY_IDS):
            missing = sorted(state_ids - state_totals.keys())
            diagnostics.append(
                _diagnostic(
                    measure,
                    NATIONAL_GEOGRAPHY_ID,
                    "state_groups_incomplete",
                    national,
                    year,
                    detail=(
                        f"{len(state_totals)} of 51 state and DC groups are "
                        "complete; not complete: " + ", ".join(missing)
                    ),
                )
            )
        else:
            states_total = _exact_sum(
                state_totals[geography_id]
                for geography_id in FIFTY_STATES_DC_GEOGRAPHY_IDS
            )
            us_summary_total = _exact_sum(
                national.by_month[month].value for month in months
            )
            with localcontext(_EXACT_CONTEXT):
                territory_total = us_summary_total - states_total
            group_declarations, group_aligned = _group_alignments(
                national,
                source_id=source_id,
                year=year,
                aligned_value=_aggregate(states_total, rule.aggregation),
                benchmark_basis=(
                    f"fns_50_states_dc_months_calendar_year_{rule.aggregation}"
                ),
                factor_sources=tuple(state_anchor_ids),
                extra_metadata={
                    "calendar_year_total": str(states_total),
                    "benchmark_state_group_anchor_alignment_ids": list(
                        state_anchor_ids
                    ),
                    "us_summary_calendar_year_value": str(
                        _aggregate(us_summary_total, rule.aggregation)
                    ),
                    "us_summary_calendar_year_total": str(us_summary_total),
                    "territory_difference": str(
                        _aggregate(territory_total, rule.aggregation)
                    ),
                },
            )
            declarations.extend(group_declarations)
            aligned.extend(group_aligned)
            diagnostics.append(
                _diagnostic(
                    measure, NATIONAL_GEOGRAPHY_ID, "aligned", national, year
                )
            )

        for (group_measure, geography_id), group in sorted(groups.items()):
            if group_measure != measure:
                continue
            if geography_id == NATIONAL_GEOGRAPHY_ID or geography_id in state_ids:
                continue
            diagnostics.append(
                _diagnostic(
                    measure,
                    geography_id,
                    "outside_fifty_states_dc",
                    group,
                    year,
                    detail="the CPS ASEC represents only the 50 states and DC",
                )
            )

    _require_unique_alignments(declarations, aligned)
    return FnsCalendarYearAlignments(
        year=year,
        declarations=tuple(declarations),
        aligned_facts=tuple(aligned),
        diagnostics=tuple(diagnostics),
        excluded_fact_keys=excluded,
    )


# --------------------------------------------------------------------------
# December and fiscal-year facts compared without adjustment
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class UnadjustedPeriodRule:
    """Compare facts of one source period to a different target period as-is."""

    rule_id: str
    source: str
    measures: frozenset[str]
    source_period: TypedPeriod
    target_period: TypedPeriod
    benchmark_basis: str

    def __post_init__(self) -> None:
        if not self.rule_id or not self.source or not self.benchmark_basis:
            raise ValueError("unadjusted period rule identifiers must not be blank")
        if not self.measures:
            raise ValueError(f"unadjusted period rule {self.rule_id} has no measures")
        if self.source_period == self.target_period:
            raise ValueError(
                f"unadjusted period rule {self.rule_id} must change the period"
            )

    def matches(self, fact: FactContract) -> bool:
        return (
            fact.source == self.source
            and fact.measure in self.measures
            and fact.period == self.source_period
        )


@dataclass(frozen=True)
class UnadjustedRuleDiagnostic:
    rule_id: str
    benchmark_basis: str
    aligned_fact_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "benchmark_basis": self.benchmark_basis,
            "aligned_fact_count": self.aligned_fact_count,
        }


@dataclass(frozen=True)
class UnadjustedPeriodAlignments:
    """Unpacks as ``(declarations, aligned_facts)``; see ``diagnostics``."""

    declarations: tuple[AlignmentDeclaration, ...]
    aligned_facts: tuple[AlignedFact, ...]
    diagnostics: tuple[UnadjustedRuleDiagnostic, ...]

    def __iter__(self) -> Iterator[Any]:
        yield self.declarations
        yield self.aligned_facts

    def to_dict(self) -> dict[str, Any]:
        return {
            "alignment_count": len(self.aligned_facts),
            "rules": [row.to_dict() for row in self.diagnostics],
        }


def unadjusted_period_rules(income_year: int) -> tuple[UnadjustedPeriodRule, ...]:
    """The reviewed unadjusted comparisons for one ASEC income year.

    For income year 2025 (the 2026 ASEC, interviewed February-April 2026):
    CMS December 2025 enrollment against current coverage at that interview;
    SSA December 2025 SSI recipients against any SSI receipt in
    2025; ACF FY2025 average monthly caseloads against calendar 2025.
    """

    if isinstance(income_year, bool) or not isinstance(income_year, int):
        raise ValueError(f"income year is invalid: {income_year!r}")
    year = f"{income_year:04d}"
    calendar_year = TypedPeriod(kind="calendar_year", value=year)
    december = TypedPeriod(kind="month", value=f"{year}-12")
    return (
        UnadjustedPeriodRule(
            rule_id="cms_medicaid_december_enrollment",
            source="cms_medicaid",
            measures=CMS_MEDICAID_MEASURES,
            source_period=december,
            target_period=TypedPeriod(
                kind="month", value=f"{income_year + 1:04d}-03"
            ),
            benchmark_basis=(
                f"cms_december_{year}_enrollment_vs_asec_interview_coverage_"
                "unadjusted"
            ),
        ),
        UnadjustedPeriodRule(
            rule_id="ssa_ssi_december_recipients",
            source="ssa",
            measures=SSA_SSI_RECIPIENT_MEASURES,
            source_period=december,
            target_period=calendar_year,
            benchmark_basis=(
                f"ssa_december_{year}_recipients_vs_asec_any_receipt_in_{year}_"
                "unadjusted"
            ),
        ),
        UnadjustedPeriodRule(
            rule_id="acf_tanf_fiscal_year_caseload",
            source="hhs_acf_tanf",
            measures=ACF_TANF_CASELOAD_MEASURES,
            source_period=TypedPeriod(kind="fiscal_year", value=year),
            target_period=calendar_year,
            benchmark_basis=(
                f"acf_fy{year}_average_monthly_vs_calendar_{year}_unadjusted"
            ),
        ),
    )


def compile_unadjusted_period_alignments(
    facts: Iterable[FactContract],
    *,
    source_id: str,
    rules: Iterable[UnadjustedPeriodRule],
) -> UnadjustedPeriodAlignments:
    """Align each matching fact to its rule's target period, value unchanged.

    The alignments are approximate and never score eligible. A fact matched
    by two rules, two rules covering the same (source, measure, period), and
    a non-finite value raise.
    """

    if not source_id:
        raise ValueError("unadjusted period alignment requires a source_id")
    rule_values = tuple(rules)
    rule_ids = [rule.rule_id for rule in rule_values]
    if len(rule_ids) != len(set(rule_ids)):
        raise ValueError("unadjusted period rules contain duplicate rule IDs")
    covered: dict[tuple[str, str, TypedPeriod], str] = {}
    for rule in rule_values:
        for measure in rule.measures:
            key = (rule.source, measure, rule.source_period)
            if key in covered:
                raise ValueError(
                    f"unadjusted period rules {covered[key]} and {rule.rule_id} "
                    f"both cover {rule.source} {measure} "
                    f"{rule.source_period.canonical}"
                )
            covered[key] = rule.rule_id

    counts = {rule.rule_id: 0 for rule in rule_values}
    declarations: list[AlignmentDeclaration] = []
    aligned: list[AlignedFact] = []
    for fact in facts:
        matches = [rule for rule in rule_values if rule.matches(fact)]
        if not matches:
            continue
        if len(matches) > 1:
            raise ValueError(
                f"fact {fact.fact_key} matches unadjusted period rules "
                f"{[rule.rule_id for rule in matches]}"
            )
        rule = matches[0]
        if not fact.value.is_finite():
            raise ValueError(
                f"fact {fact.fact_key} has a non-finite value {fact.value}"
            )
        alignment_id = f"{source_id}:unadjusted:{rule.rule_id}:{fact.fact_key}"
        aligned.append(
            AlignedFact(
                alignment_id=alignment_id,
                source_fact_key=fact.fact_key,
                observed_period=fact.period,
                observed_value=fact.value,
                target_period=rule.target_period,
                aligned_value=fact.value,
                alignment_model=UNADJUSTED_ALIGNMENT_MODEL,
                alignment_version=CPS_ASEC_ALIGNMENT_VERSION,
                factor_sources=(fact.fact_key,),
                method_quality=AlignmentQuality.APPROXIMATE,
                backtest_error=None,
                metadata={
                    "alignment_kind": "unadjusted_period_comparison",
                    "benchmark_basis": rule.benchmark_basis,
                    "rule_id": rule.rule_id,
                    "adjustment": "none",
                    "independent_group_score": False,
                },
            )
        )
        declarations.append(
            AlignmentDeclaration(
                alignment_id=alignment_id,
                source_id=source_id,
                measure=fact.measure,
                source_period=fact.period,
                target_period=rule.target_period,
                quality=AlignmentQuality.APPROXIMATE,
                fact_key=fact.fact_key,
                score_eligible=False,
                semantic=False,
            )
        )
        counts[rule.rule_id] += 1

    _require_unique_alignments(declarations, aligned)
    return UnadjustedPeriodAlignments(
        declarations=tuple(declarations),
        aligned_facts=tuple(aligned),
        diagnostics=tuple(
            UnadjustedRuleDiagnostic(
                rule_id=rule.rule_id,
                benchmark_basis=rule.benchmark_basis,
                aligned_fact_count=counts[rule.rule_id],
            )
            for rule in rule_values
        ),
    )


# --------------------------------------------------------------------------
# One plan builder for the run and for ``chronicle review``
# --------------------------------------------------------------------------


def _require_unique_alignments(
    declarations: Iterable[AlignmentDeclaration],
    aligned: Iterable[AlignedFact],
) -> None:
    declaration_values = tuple(declarations)
    aligned_values = tuple(aligned)
    ids = [declaration.alignment_id for declaration in declaration_values]
    if len(ids) != len(set(ids)):
        raise ValueError("CPS ASEC alignments contain duplicate alignment IDs")
    fact_keys = [declaration.fact_key for declaration in declaration_values]
    if len(fact_keys) != len(set(fact_keys)):
        raise ValueError("CPS ASEC alignments declare one fact more than once")
    if ids != [row.alignment_id for row in aligned_values]:
        raise ValueError("CPS ASEC declarations and aligned facts disagree")


@dataclass(frozen=True)
class CpsAsecSourcePlan:
    """The CPS ASEC SourcePlan, its aligned facts, and the diagnostics.

    Unpacks as ``(plan, aligned_facts)`` (design section 5a).
    """

    plan: SourcePlan
    aligned_facts: tuple[AlignedFact, ...]
    fns: FnsCalendarYearAlignments
    unadjusted: UnadjustedPeriodAlignments
    income_year: int
    # Facts the plan classifies as score eligible after mapping (FNS anchors of
    # exactly mapped measures plus native-period exact cells).
    score_eligible_cell_count: int = 0

    def __iter__(self) -> Iterator[Any]:
        yield self.plan
        yield self.aligned_facts

    @property
    def diagnostics(self) -> dict[str, Any]:
        return {
            "compiler": CPS_ASEC_ALIGNMENT_COMPILER,
            "alignment_version": CPS_ASEC_ALIGNMENT_VERSION,
            "income_year": self.income_year,
            "score_eligible_cell_count": self.score_eligible_cell_count,
            "fns_monthly_calendar_year": self.fns.to_dict(),
            "unadjusted_period_comparisons": self.unadjusted.to_dict(),
        }

    def require_fns_alignments(self) -> None:
        """Fail closed when no FNS monthly group is complete for the year."""

        if not self.fns.aligned_groups:
            statuses = self.fns.to_dict()["group_statuses"]
            raise ValueError(
                "no complete FNS monthly SNAP group for calendar year "
                f"{self.income_year}; group statuses: {statuses}. The "
                "Chronicle snapshot lacks the monthly FNS facts the CPS ASEC "
                "comparison needs"
            )


def _income_year(overview: "IntegrationOverview") -> int:
    policy = dict(overview.alignment_policy)
    if policy.get("compiler") != CPS_ASEC_ALIGNMENT_COMPILER:
        raise ValueError(
            f"integration {overview.integration_id} alignment compiler is "
            f"{policy.get('compiler')!r}, not {CPS_ASEC_ALIGNMENT_COMPILER!r}"
        )
    unknown = sorted(set(policy) - {"compiler", "income_year"})
    if unknown:
        raise ValueError(
            f"integration {overview.integration_id} alignment policy has "
            f"unknown keys: {unknown}"
        )
    income_year = policy.get("income_year")
    if isinstance(income_year, bool) or not isinstance(income_year, int):
        raise ValueError(
            f"integration {overview.integration_id} alignment income_year is "
            f"invalid: {income_year!r}"
        )
    expected = TypedPeriod(kind="calendar_year", value=f"{income_year:04d}")
    if overview.source.population_period != expected:
        raise ValueError(
            f"integration {overview.integration_id} population period "
            f"{overview.source.population_period.canonical} does not match "
            f"alignment income year {income_year}"
        )
    return income_year


def cps_asec_source_plan(
    overview: "IntegrationOverview",
    mappings: MappingRegistry,
    facts: Iterable[FactContract],
    *,
    require_fns_alignments: bool = False,
) -> CpsAsecSourcePlan:
    """Build the CPS ASEC SourcePlan used by both the run and the review.

    The overview's ``alignment_policy`` must be
    ``{compiler: cps_asec_period_alignments, income_year: <year>}`` and the
    source population period ``calendar_year:<year>``. A caller passes
    ``require_fns_alignments=True`` to fail closed on a snapshot without the
    monthly FNS facts; ``chronicle review`` leaves it off because the review
    baseline snapshot may predate them, and checks its candidate snapshot with
    ``require_cps_asec_snap_anchors``, as the full run does.
    """

    income_year = _income_year(overview)
    fact_values = tuple(facts)
    source_id = overview.source.source_id
    fns = compile_fns_monthly_calendar_year(
        fact_values, source_id=source_id, year=income_year
    )
    unadjusted = compile_unadjusted_period_alignments(
        fact_values,
        source_id=source_id,
        rules=unadjusted_period_rules(income_year),
    )
    declarations = (*fns.declarations, *unadjusted.declarations)
    aligned_facts = (*fns.aligned_facts, *unadjusted.aligned_facts)
    _require_unique_alignments(declarations, aligned_facts)
    plan = SourcePlan(overview.source, mappings, declarations)
    planner = CapabilityPlanner(
        plan.mappings,
        alignments=plan.alignments,
        calibration_exposures=plan.calibration_exposures,
    )
    cells = tuple(planner.classify(fact, plan.source) for fact in fact_values)
    require_executable_age_slices(cells)
    result = CpsAsecSourcePlan(
        plan=plan,
        aligned_facts=aligned_facts,
        fns=fns,
        unadjusted=unadjusted,
        income_year=income_year,
        score_eligible_cell_count=sum(cell.score_eligible for cell in cells),
    )
    if require_fns_alignments:
        result.require_fns_alignments()
    return result


def require_executable_age_slices(cells: Iterable[CapabilityResult]) -> None:
    """Refuse, at plan time, an executable query the executor would reject.

    Every executable cell's age constraints go through the adapter's
    ``select_age_codes``, the check ``estimate_with_sdr`` runs, so a bound that
    splits A_AGE code 80 (ages 80-84) or 85 (85 and over), or that selects no
    code, fails here for ``chronicle review`` and the full run alike instead
    of when the run executes the query.
    """

    refused: list[str] = []
    for cell in cells:
        if cell.query is None:
            continue
        bounds = [
            constraint
            for constraint in cell.query.constraints
            if isinstance(constraint, Mapping) and constraint.get("variable") == "age"
        ]
        if not bounds:
            continue
        try:
            select_age_codes(bounds)
        except ValueError as error:
            refused.append(f"{cell.fact_key}: {error}")
    if refused:
        raise ValueError(
            f"Raw CPS ASEC plan has {len(refused)} executable queries whose age "
            "constraints the executor refuses: " + "; ".join(refused[:20])
        )


# The FNS measures a Raw CPS ASEC mapping executes. Households are aligned only
# so that their uncovered reason is the concept (no mapping), not the period.
FNS_MAPPED_MEASURES: tuple[str, ...] = (FNS_BENEFITS_MEASURE, FNS_PERSONS_MEASURE)


def require_cps_asec_snap_anchors(
    facts: Iterable[FactContract],
    plan: SourcePlan,
    aligned_facts: Iterable[AlignedFact],
    *,
    income_year: int,
    measures: tuple[str, ...] = FNS_MAPPED_MEASURES,
) -> tuple[str, ...]:
    """Fail closed unless every January FNS anchor of each mapped measure is present.

    For SNAP benefits and SNAP persons, the comparison needs the January fact
    of the income year for the nation and each of the 51 states and DC: each
    must be executable, be its group's declared anchor and carry its
    calendar-year benchmark. An anchor whose mapping is exact must also be
    score-eligible; one whose mapping is approximate is executed and shown, so
    it need not be (after the 2026-11-30 audit both SNAP mappings are
    approximate). A snapshot that lacks any of the twelve monthly facts of
    either measure for a geography cannot provide the anchor. The full run, the
    verifier's all-facts mode and the review of a candidate snapshot call this
    gate. Returns the score-eligible anchors, which are those of exactly mapped
    measures (none while both SNAP mappings are approximate).
    """

    states = tuple(plan.source.geography_id_prefixes.get("state", ()))
    if len(set(states)) != len(FIFTY_STATES_DC_GEOGRAPHY_IDS) or len(states) != len(
        set(states)
    ):
        raise ValueError(
            f"integration {plan.source.source_id} must list the "
            f"{len(FIFTY_STATES_DC_GEOGRAPHY_IDS)} state geography IDs explicitly, "
            f"found {len(states)}"
        )
    expected = (NATIONAL_GEOGRAPHY_ID, *states)
    anchor_period = TypedPeriod(kind="month", value=f"{income_year:04d}-01")
    fact_values = tuple(facts)
    planner = CapabilityPlanner(
        plan.mappings,
        alignments=plan.alignments,
        calibration_exposures=plan.calibration_exposures,
    )
    benchmarked = {row.source_fact_key for row in aligned_facts}
    # FNS declares exactly one score-eligible alignment per group: its anchor.
    anchor_alignment_ids = {
        declaration.alignment_id
        for declaration in plan.alignments
        if declaration.score_eligible
    }
    anchors: list[str] = []
    gaps: list[str] = []
    for measure in measures:
        candidates: dict[str, list[FactContract]] = {}
        for fact in fact_values:
            if (
                fact.measure == measure
                and fact.period == anchor_period
                and fact.geography_id in expected
            ):
                candidates.setdefault(fact.geography_id, []).append(fact)
        missing: list[str] = []
        for geography_id in expected:
            facts_here = candidates.get(geography_id, [])
            # Score eligibility is required only where the mapping is exact.
            scoreable = [
                cell
                for cell in (planner.classify(fact, plan.source) for fact in facts_here)
                if cell.query is not None
                and cell.alignment_id in anchor_alignment_ids
                and cell.fact_key in benchmarked
                and (
                    cell.score_eligible
                    or cell.mapping_quality is not MappingQuality.EXACT
                )
            ]
            if len(scoreable) == 1:
                if scoreable[0].score_eligible:
                    anchors.append(scoreable[0].fact_key)
            else:
                missing.append(
                    f"{geography_id} ({len(scoreable)} scoreable of "
                    f"{len(facts_here)} facts)"
                )
        if missing:
            gaps.append(
                f"{measure}: {len(missing)} of {len(expected)} geographies have "
                f"none: {', '.join(missing)}"
            )
    if gaps:
        raise ValueError(
            f"Raw CPS ASEC needs one scoreable {anchor_period.canonical} anchor "
            "(executable, its group's anchor and benchmarked, and score-eligible "
            "where its mapping is exact) for the nation and each of "
            f"the {len(FIFTY_STATES_DC_GEOGRAPHY_IDS)} states for each of "
            f"{', '.join(measures)}; {'; '.join(gaps)}. The Chronicle snapshot "
            "must carry all twelve FNS monthly SNAP months of "
            f"{income_year} for each of these measures "
            "(docs/integrations/census-cps-asec.md)."
        )
    return tuple(anchors)
