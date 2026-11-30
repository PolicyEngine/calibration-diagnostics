"""Adapt reviewed aggregate checkpoints to the shared evaluation contracts.

The checkpoint stores logical evaluation rows keyed by Chronicle source-record
IDs rather than by snapshot-specific fact keys.  This adapter resolves that
stable lineage join, verifies the checkpoint benchmark against Chronicle, and
turns each logical row into exactly one capability/result cell.  A logical row
that sums several Chronicle facts uses its first record ID as the score anchor;
semantic alignments retain the summed benchmark for every constituent while
the remaining constituent cells stay unmaterialized.

Four optional fields let a checkpoint state where its numbers come from:

* ``presentation`` (top level) carries fixed display text for the source:
  ``input_basis``, ``system_year``, ``input_period``, ``silc_income_year``,
  ``credit`` and ``acknowledgement``, and ``kind``, which declares what the
  source's figures are (``published_totals``: EUROMOD totals reproduced from
  a published JRC country report, not produced by our own run).  A
  ``published_totals`` presentation must state the exact input-basis
  sentence, a credit naming the JRC and the national team under CC BY 4.0,
  the system year and the SILC income year(s), one value per run of system
  years when its report runs them on different EU-SILC inputs.
* ``estimate_source`` (per row) names the published report cell behind the
  estimate.  The printed value times its printed unit must equal the
  estimate exactly, and the cell's ``simulated`` flag must agree with the
  row's estimate basis.
* ``comparison`` (per row) tags the gap between the estimate and its
  benchmark from the report's own Source and Comments cells for the row, or
  from a sentence the report states about the row in its prose (with that
  sentence and its PDF page), and records whether those cells state that the
  report's comparator is survey-based or covers more than private
  households.
* ``benchmark_sources`` (top level) lists the Chronicle source roots the
  checkpoint may be compared with.  When present, every benchmark fact must
  come from one of them and be an administrative fact.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..contracts import (
    AlignedFact,
    AlignmentQuality,
    CalibrationExposure,
    CapabilityResult,
    CapabilityStatus,
    FactContract,
    MappingQuality,
    PeriodTreatment,
    PrecomputedCapabilitySpec,
    TypedPeriod,
    UNSUPPORTED_CAPABILITY_STATUSES,
)
from ..execution import EvaluationResult
from ..planner import AlignmentDeclaration, EvaluationSourceManifest


CHECKPOINT_SCHEMA = "microcosm_be.evaluation_source_checkpoint.v1"
MAPPING_RELEASE = "microcosm-be-evaluation-source-checkpoint-v1"
SUPPORTED_ESTIMATE_BASES = frozenset(
    {
        "dataset_weights",
        "calibration_measure",
        "engine_simulated",
        "input_carried",
    }
)
ESTIMATE_BASES = SUPPORTED_ESTIMATE_BASES | {"unsupported"}
DIRECT_CALIBRATION_BASES = frozenset(
    {"calibration_measure", "dataset_weights"}
)

_UNIT_ALIASES = {
    "persons": "count",
}

PRESENTATION_FIELDS = (
    "kind",
    "input_basis",
    "system_year",
    "input_period",
    "silc_income_year",
    "credit",
    "acknowledgement",
)
# What a source's figures are, when its presentation declares it:
# - published_totals: EUROMOD totals reproduced from a published JRC EUROMOD
#   country report (its Annex 3), not produced by our own run.
PUBLISHED_TOTALS_KIND = "published_totals"
PRESENTATION_KINDS = (PUBLISHED_TOTALS_KIND,)
# The exact sentence every published_totals figure carries as its input basis.
PUBLISHED_TOTALS_INPUT_BASIS = (
    "EUROMOD totals simulated on uprated EU-SILC survey input, not "
    "administrative statistics."
)
# What a published_totals presentation must state besides its kind.
PUBLISHED_TOTALS_REQUIRED_FIELDS = (
    "input_basis",
    "system_year",
    "silc_income_year",
    "credit",
)
# The credit names the JRC and the country's EUROMOD national team ("the JRC
# and the Belgian EUROMOD national team") and the CC BY 4.0 licence.
_PUBLISHED_TOTALS_CREDIT_TEAM = re.compile(
    r"\bJRC and the \S+ EUROMOD national team\b"
)
PUBLISHED_TOTALS_CREDIT_LICENCE = "CC BY 4.0"
# The SILC income year a figure rests on: one EU-SILC income reference year,
# the years a report lists when it does not say which input wave feeds its
# tables, in order ("2023", "2022 or 2023"), or SILC_INCOME_YEAR_NOT_STATED
# when the report does not plainly state the income year of the input that
# system year runs on (whether or not it names the input).  A year is four
# ASCII digits, 1000 to 2999; the label reaches every figure unchanged.
SILC_INCOME_YEAR_NOT_STATED = "not stated in the report"
_YEAR = r"[12][0-9]{3}"
_SILC_INCOME_YEARS = rf"{_YEAR}(?: or {_YEAR})*"
_SILC_INCOME_YEAR_VALUE = re.compile(
    rf"{_SILC_INCOME_YEARS}|{re.escape(SILC_INCOME_YEAR_NOT_STATED)}"
)
# A source whose report runs its system years on different EU-SILC inputs
# states one value per run of system years, in order, joined by "; ":
# "2021 (2022 system); 2023 (2023–2025 systems)".
_SILC_INCOME_YEAR_GROUP = re.compile(
    rf"(?P<value>{_SILC_INCOME_YEARS}|{re.escape(SILC_INCOME_YEAR_NOT_STATED)})"
    rf" \((?P<first>{_YEAR})(?:–(?P<last>{_YEAR}))? (?P<noun>systems?)\)"
)
ESTIMATE_SOURCE_FIELDS = (
    "report_url",
    "report_sha256",
    "table",
    "table_row",
    "variable",
    "simulated",
    "pdf_page",
    "printed_value",
    "printed_unit",
)
ESTIMATE_SOURCE_SIMULATED = frozenset({"Y", "N", "not_printed"})
# Exact scales for the units JRC country reports print; never floats.
PRINTED_UNIT_SCALES = {
    "thousand persons": Decimal(1000),
    "million national currency per year": Decimal(1000000),
}
# The only benchmark provenance a checkpoint that names its benchmark sources
# may be compared with.  Survey aggregates, model outputs and census counts are
# refused.
BENCHMARK_PROVENANCE_CLASS = "administrative"
# A number as a report prints it: optional minus, digits with optional
# thousands commas, optional decimal part.  Both patterns are matched with
# fullmatch ("$" would also match before a final newline).
_PRINTED_NUMBER = re.compile(r"-?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?")
_SHA256_HEX = re.compile(r"[a-f0-9]{64}")

# The two ``*_stated`` flags record what the report's own Source and Comments
# cells for the row state: true when they say so, false when they do not say
# so.  False never means the comparator was checked and found otherwise.
COMPARISON_FLAG_FIELDS = (
    "external_survey_based_stated",
    "external_scope_beyond_private_households_stated",
)
COMPARISON_FIELDS = ("gap_tags", "tag_evidence", *COMPARISON_FLAG_FIELDS)
# Why an estimate and its benchmark may differ, as the report states it: in
# its own Source and Comments cells for the row, or in a sentence of its prose
# about the row (tag_evidence.prose).  These three are the only tags:
# - definitional: the report names an inclusion, exclusion or restriction of
#   the concept (for example "incometax + dividend tax");
# - coverage: the report names a population or territory limit (for example
#   "Figures Metropole");
# - unsourced_external: the report prints no source for its comparator.
# A row whose cells, and any prose sentence recorded for it, state none of
# these has an empty gap_tags list: the report states no gap type for it in
# what was read (never a claim about the report's whole text).
GAP_TAGS = ("definitional", "coverage", "unsourced_external")
TAG_EVIDENCE_FIELDS = ("pdf_page", "source", "comments")
# Optional:
# - note: the tagger's one-line reading of the cells (for example that a
#   Comments cell is about payer numbers, not amounts);
# - prose: a statement in the report's prose, not its Source or Comments
#   cell, on which a tag rests: the exact sentence as printed (line breaks
#   joined) and the PDF page it is on, counted from 1.
TAG_EVIDENCE_OPTIONAL_FIELDS = ("note", "prose")
TAG_EVIDENCE_PROSE_FIELDS = ("pdf_page", "text")
TAG_EVIDENCE_MAX_LENGTH = 600
TAG_EVIDENCE_NOTE_MAX_LENGTH = 200
# A report cell that names no source: blank (income-list totals print no
# cell) or a dash.
_UNSOURCED_REPORT_CELLS = frozenset({"", "-"})


@dataclass(frozen=True)
class PrecomputedCheckpointEntry:
    row_key: str
    role: str
    concept: str
    chronicle_record_ids: tuple[str, ...]
    fact_keys: tuple[str, ...]
    anchor_fact_key: str
    observed_period: TypedPeriod
    benchmark_value: Decimal
    estimate: Decimal | None
    estimate_basis: str
    unit: str
    note: str
    calibration_exposure: CalibrationExposure
    estimate_source: dict[str, Any] | None = None
    comparison: dict[str, Any] | None = None

    @property
    def supported(self) -> bool:
        return self.estimate_basis in SUPPORTED_ESTIMATE_BASES

    @property
    def composite(self) -> bool:
        return len(self.fact_keys) > 1


@dataclass(frozen=True)
class PrecomputedCheckpoint:
    source_id: str
    label: str
    engine: str
    dataset: str
    jurisdiction: str
    population_year: int
    provenance: str
    inputs: dict[str, Any]
    checkpoint_sha256: str
    row_count: int
    entries: tuple[PrecomputedCheckpointEntry, ...]
    aligned_facts: tuple[AlignedFact, ...]
    declarations: tuple[AlignmentDeclaration, ...]
    unresolved_record_ids: dict[str, str]
    unresolved_rows: dict[str, str]
    presentation: dict[str, str] | None = None
    benchmark_sources: tuple[str, ...] | None = None

    @property
    def resolved_row_count(self) -> int:
        return len(self.entries)

    @property
    def supported_row_count(self) -> int:
        return sum(entry.supported for entry in self.entries)

    @property
    def population_period(self) -> TypedPeriod:
        return TypedPeriod(kind="calendar_year", value=str(self.population_year))


def checkpoint_calibration_exposure(
    chronicle_record_ids: Iterable[str],
    estimate_basis: str,
    calibration_target_record_ids: Iterable[str],
) -> CalibrationExposure:
    """Classify checkpoint rows by their exact calibration exposure.

    A row is ``direct_calibration_target`` if and only if every one of its
    Chronicle record IDs belongs to the release target set and its estimate
    basis is ``calibration_measure`` or ``dataset_weights``.  A row is
    ``related_calibration_family`` if every record ID belongs to that set and
    the basis is ``engine_simulated``.  Every other combination, including
    input-carried and unsupported rows, is exactly ``out_of_sample``.
    """

    record_ids = tuple(chronicle_record_ids)
    target_ids = frozenset(calibration_target_record_ids)
    calibrated_concept = bool(record_ids) and all(
        record_id in target_ids for record_id in record_ids
    )
    if calibrated_concept and estimate_basis in DIRECT_CALIBRATION_BASES:
        return CalibrationExposure.DIRECT_CALIBRATION_TARGET
    if calibrated_concept and estimate_basis == "engine_simulated":
        return CalibrationExposure.RELATED_CALIBRATION_FAMILY
    return CalibrationExposure.OUT_OF_SAMPLE


def _decimal(value: Any, *, field: str, row_key: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError(
            f"precomputed checkpoint row {row_key!r} has invalid {field}"
        ) from error
    if not parsed.is_finite():
        raise ValueError(
            f"precomputed checkpoint row {row_key!r} has non-finite {field}"
        )
    return parsed


def _required_text(payload: Mapping[str, Any], field: str, *, context: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{context} requires non-blank {field}")
    return value


def _normalized_unit(unit: str) -> str:
    return _UNIT_ALIASES.get(unit, unit)


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _presentation(payload: Mapping[str, Any]) -> dict[str, str] | None:
    if "presentation" not in payload:
        return None
    return validate_presentation(payload["presentation"])


def validate_presentation(value: Any) -> dict[str, str]:
    """Validate a checkpoint's display text; return it in field order.

    The checkpoint adapter and the frontend bundle publisher share this rule.
    """

    if not isinstance(value, dict) or not value:
        raise ValueError(
            "precomputed checkpoint presentation must be a non-empty object"
        )
    unknown = sorted(set(value) - set(PRESENTATION_FIELDS))
    if unknown:
        raise ValueError(
            f"precomputed checkpoint presentation has unknown fields: {unknown}"
        )
    for field, text in value.items():
        if not isinstance(text, str) or not text.strip():
            raise ValueError(
                f"precomputed checkpoint presentation {field} must be a "
                "non-empty string"
            )
    if "kind" in value and value["kind"] not in PRESENTATION_KINDS:
        raise ValueError(
            f"precomputed checkpoint presentation kind {value['kind']!r} is "
            f"unknown; known kinds are {list(PRESENTATION_KINDS)}"
        )
    if "silc_income_year" in value:
        _check_silc_income_year(value["silc_income_year"])
    if value.get("kind") == PUBLISHED_TOTALS_KIND:
        _check_published_totals(value)
    return {field: value[field] for field in PRESENTATION_FIELDS if field in value}


def _check_silc_income_year(text: str) -> None:
    silc_income_years_by_system_year(text)


def _silc_income_year_value(text: str) -> bool:
    """Whether text is one SILC income year value for a figure."""

    if not _SILC_INCOME_YEAR_VALUE.fullmatch(text):
        return False
    if text == SILC_INCOME_YEAR_NOT_STATED:
        return True
    years = text.split(" or ")
    return years == sorted(set(years))


def silc_income_years_by_system_year(text: str) -> dict[int, str] | None:
    """Parse a presentation's silc_income_year.

    Returns None for one value that holds for every system year ("2023",
    "2022 or 2023", SILC_INCOME_YEAR_NOT_STATED), else the value of each
    system year the label names: "2021 (2022 system); 2023 (2023–2025
    systems)" gives {2022: "2021", 2023: "2023", 2024: "2023", 2025: "2023"}.
    Anything else raises ValueError.  The match is exact: the parser refuses a
    trailing space or newline, and any digit but the ASCII ones.
    """

    malformed = ValueError(
        "precomputed checkpoint presentation silc_income_year must be one "
        "four-digit year, distinct years in order joined by ' or ' (for "
        f"example '2022 or 2023') or {SILC_INCOME_YEAR_NOT_STATED!r}, or one "
        "such value per run of system years, in order (for example '2021 "
        f"(2022 system); 2023 (2023–2025 systems)'), not {text!r}"
    )
    if not isinstance(text, str):
        raise malformed
    if _silc_income_year_value(text):
        return None
    groups = text.split("; ")
    if len(groups) < 2:
        raise malformed
    by_year: dict[int, str] = {}
    previous_value: str | None = None
    for group in groups:
        match = _SILC_INCOME_YEAR_GROUP.fullmatch(group)
        if match is None or not _silc_income_year_value(match["value"]):
            raise malformed
        first = int(match["first"])
        last = first if match["last"] is None else int(match["last"])
        # "2022 system" names one year; "2023–2025 systems" a run of them.
        if match["last"] is None:
            if match["noun"] != "system":
                raise malformed
        elif match["noun"] != "systems" or last <= first:
            raise malformed
        # Runs follow one another without a gap, and each differs in value
        # from the run before it (otherwise the two are one run).
        if by_year and first != max(by_year) + 1:
            raise malformed
        if match["value"] == previous_value:
            raise malformed
        previous_value = match["value"]
        for year in range(first, last + 1):
            by_year[year] = match["value"]
    return by_year


def silc_income_year_for_system_year(text: str, system_year: int) -> str:
    """The SILC income year that a figure of one system year rests on."""

    by_year = silc_income_years_by_system_year(text)
    if by_year is None:
        return text
    if system_year not in by_year:
        raise ValueError(
            f"precomputed checkpoint presentation silc_income_year {text!r} "
            f"names no SILC income year for system year {system_year}"
        )
    return by_year[system_year]


def _check_published_totals(value: Mapping[str, str]) -> None:
    """Hold a reported-totals presentation to the labels its figures carry."""

    context = (
        f"precomputed checkpoint presentation of kind {PUBLISHED_TOTALS_KIND!r}"
    )
    missing = [
        field for field in PUBLISHED_TOTALS_REQUIRED_FIELDS if field not in value
    ]
    if missing:
        raise ValueError(f"{context} requires {missing}")
    if value["input_basis"] != PUBLISHED_TOTALS_INPUT_BASIS:
        raise ValueError(
            f"{context} requires input_basis to be exactly "
            f"{PUBLISHED_TOTALS_INPUT_BASIS!r}"
        )
    credit = value["credit"]
    if (
        not _PUBLISHED_TOTALS_CREDIT_TEAM.search(credit)
        or PUBLISHED_TOTALS_CREDIT_LICENCE not in credit
    ):
        raise ValueError(
            f"{context} requires a credit that names 'the JRC and the "
            f"<country> EUROMOD national team' and "
            f"{PUBLISHED_TOTALS_CREDIT_LICENCE}"
        )


def _check_row_system_year(
    presentation: Mapping[str, str], period: TypedPeriod, *, row_key: str
) -> None:
    """Refuse a reported-totals row whose system year its labels do not cover.

    Each row of a published_totals checkpoint describes one calendar system
    year, its facts' period, and its figure states the SILC income year the
    presentation gives for that year.  The bundle publisher refuses a figure
    without one; a checkpoint is refused when it loads, before a run is made.
    """

    if presentation.get("kind") != PUBLISHED_TOTALS_KIND:
        return
    if period.kind != "calendar_year":
        raise ValueError(
            f"precomputed checkpoint row {row_key!r} has period "
            f"{period.canonical}, not a calendar system year"
        )
    try:
        silc_income_year_for_system_year(
            presentation["silc_income_year"], int(period.value)
        )
    except ValueError as error:
        raise ValueError(
            f"precomputed checkpoint row {row_key!r}: {error}"
        ) from error


def _benchmark_sources(payload: Mapping[str, Any]) -> tuple[str, ...] | None:
    if "benchmark_sources" not in payload:
        return None
    value = payload["benchmark_sources"]
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or not item.strip() for item in value)
    ):
        raise ValueError(
            "precomputed checkpoint benchmark_sources must be a non-empty list "
            "of Chronicle source names"
        )
    if len(value) != len(set(value)):
        raise ValueError(
            "precomputed checkpoint benchmark_sources has duplicate entries"
        )
    if any("." in item for item in value):
        raise ValueError(
            "precomputed checkpoint benchmark_sources names source roots, "
            "not dotted source names"
        )
    return tuple(value)


def _source_root(fact: FactContract) -> str:
    return fact.source.split(".", 1)[0]


def _estimate_source(
    row: Mapping[str, Any], *, row_key: str
) -> dict[str, Any] | None:
    """Validate a row's report-cell citation and return it unchanged."""

    if "estimate_source" not in row:
        return None
    value = row["estimate_source"]
    context = f"precomputed checkpoint row {row_key!r} estimate_source"
    if not isinstance(value, dict):
        raise ValueError(f"{context} must be an object")
    missing = [field for field in ESTIMATE_SOURCE_FIELDS if field not in value]
    unknown = sorted(set(value) - set(ESTIMATE_SOURCE_FIELDS))
    if missing or unknown:
        raise ValueError(
            f"{context} fields do not match the contract; "
            f"missing={missing}, unknown={unknown}"
        )
    report_url = value["report_url"]
    if not isinstance(report_url, str) or not report_url.startswith("https://"):
        raise ValueError(f"{context} report_url must be an https URL")
    if not isinstance(value["report_sha256"], str) or not _SHA256_HEX.fullmatch(
        value["report_sha256"]
    ):
        raise ValueError(
            f"{context} report_sha256 must be 64 lower-case hex characters"
        )
    for field in ("table", "variable"):
        if not isinstance(value[field], str) or not value[field].strip():
            raise ValueError(f"{context} {field} must be a non-empty string")
    for field in ("table_row", "pdf_page"):
        if not _positive_int(value[field]):
            raise ValueError(f"{context} {field} must be an integer of at least 1")
    if value["simulated"] not in ESTIMATE_SOURCE_SIMULATED:
        raise ValueError(
            f"{context} simulated must be one of "
            f"{sorted(ESTIMATE_SOURCE_SIMULATED)}"
        )
    if not isinstance(value["printed_value"], str) or not value[
        "printed_value"
    ].strip():
        raise ValueError(f"{context} printed_value must be a non-empty string")
    if value["printed_unit"] not in PRINTED_UNIT_SCALES:
        raise ValueError(
            f"{context} printed_unit must be one of {sorted(PRINTED_UNIT_SCALES)}"
        )
    return dict(value)


def _check_estimate_source(
    estimate_source: Mapping[str, Any],
    *,
    row_key: str,
    estimate_basis: str,
    estimate: Decimal | None,
    unit: str,
) -> None:
    """Tie the cited report cell to the row's basis, unit and estimate."""

    context = f"precomputed checkpoint row {row_key!r} estimate_source"
    if (estimate_source["simulated"] == "N") != (estimate_basis == "input_carried"):
        raise ValueError(
            f"{context} simulated={estimate_source['simulated']!r} disagrees "
            f"with estimate_basis {estimate_basis!r}: a cell the engine does not "
            "simulate (N) is input_carried, and only such a cell is"
        )
    printed_unit = estimate_source["printed_unit"]
    counts_people = printed_unit == "thousand persons"
    if counts_people != (_normalized_unit(unit) == "count"):
        raise ValueError(
            f"{context} printed_unit {printed_unit!r} does not fit row unit "
            f"{unit!r}"
        )
    if estimate is None:
        return
    printed_value = estimate_source["printed_value"]
    if not _PRINTED_NUMBER.fullmatch(printed_value):
        raise ValueError(
            f"{context} printed_value {printed_value!r} is not a printed number"
        )
    printed_estimate = Decimal(printed_value.replace(",", "")) * PRINTED_UNIT_SCALES[
        printed_unit
    ]
    if printed_estimate != estimate:
        raise ValueError(
            f"{context} printed value {printed_value} {printed_unit} is "
            f"{printed_estimate}, not the row estimate {estimate}"
        )


def validate_comparison(value: Any, *, context: str) -> dict[str, Any]:
    """Validate a row's gap tags, their report evidence and comparator flags.

    The checkpoint adapter, the frontend bundle publisher and the EUROMOD
    checkpoint builder share this one rule set.  Returns a copy.
    """

    if not isinstance(value, dict):
        raise ValueError(f"{context} must be an object")
    missing = [field for field in COMPARISON_FIELDS if field not in value]
    unknown = sorted(set(value) - set(COMPARISON_FIELDS))
    if missing or unknown:
        raise ValueError(
            f"{context} fields do not match the contract; "
            f"missing={missing}, unknown={unknown}"
        )
    tags = value["gap_tags"]
    # An empty list is a finding: the report's cells, and any prose sentence
    # recorded for the row, state no gap type.
    if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
        raise ValueError(f"{context} gap_tags must be a list of tags")
    if len(tags) != len(set(tags)):
        raise ValueError(f"{context} gap_tags has duplicate tags")
    unknown_tags = sorted(set(tags) - set(GAP_TAGS))
    if unknown_tags:
        raise ValueError(
            f"{context} gap_tags has unknown tags {unknown_tags}; "
            f"known tags are {list(GAP_TAGS)}"
        )

    evidence = value["tag_evidence"]
    if not isinstance(evidence, dict):
        raise ValueError(f"{context} tag_evidence must be an object")
    missing = [field for field in TAG_EVIDENCE_FIELDS if field not in evidence]
    unknown = sorted(
        set(evidence) - set(TAG_EVIDENCE_FIELDS) - set(TAG_EVIDENCE_OPTIONAL_FIELDS)
    )
    if missing or unknown:
        raise ValueError(
            f"{context} tag_evidence fields do not match the contract; "
            f"missing={missing}, unknown={unknown}"
        )
    if not _positive_int(evidence["pdf_page"]):
        raise ValueError(
            f"{context} tag_evidence pdf_page must be an integer of at least 1"
        )
    for field in ("source", "comments"):
        text = evidence[field]
        if not isinstance(text, str):
            raise ValueError(f"{context} tag_evidence {field} must be a string")
        if len(text) > TAG_EVIDENCE_MAX_LENGTH:
            raise ValueError(
                f"{context} tag_evidence {field} is longer than "
                f"{TAG_EVIDENCE_MAX_LENGTH} characters"
            )
    if "note" in evidence:
        note = evidence["note"]
        if not isinstance(note, str) or not note.strip() or "\n" in note:
            raise ValueError(
                f"{context} tag_evidence note must be a non-empty single line"
            )
        if len(note) > TAG_EVIDENCE_NOTE_MAX_LENGTH:
            raise ValueError(
                f"{context} tag_evidence note is longer than "
                f"{TAG_EVIDENCE_NOTE_MAX_LENGTH} characters"
            )
    prose = _tag_evidence_prose(evidence, context=context)
    unsourced = evidence["source"].strip() in _UNSOURCED_REPORT_CELLS
    if unsourced != ("unsourced_external" in tags):
        raise ValueError(
            f"{context} gap_tags must include 'unsourced_external' exactly when "
            "the evidence source cell is blank or '-'"
        )
    if (
        {"definitional", "coverage"} & set(tags)
        and prose is None
        and all(
            evidence[field].strip() in _UNSOURCED_REPORT_CELLS
            for field in ("source", "comments")
        )
    ):
        raise ValueError(
            f"{context} a definitional or coverage tag needs report text in "
            "tag_evidence"
        )
    # A prose statement is the evidence for a tag, so it never stands beside
    # an empty tag list ("the report states no gap type") or an
    # unsourced_external tag alone, which rests on the Source cell.
    if prose is not None and not {"definitional", "coverage"} & set(tags):
        raise ValueError(
            f"{context} tag_evidence prose needs a definitional or coverage "
            "tag that rests on it"
        )
    for field in COMPARISON_FLAG_FIELDS:
        if not isinstance(value[field], bool):
            raise ValueError(f"{context} {field} must be true or false")
    copied = {
        field: evidence[field]
        for field in (*TAG_EVIDENCE_FIELDS, *TAG_EVIDENCE_OPTIONAL_FIELDS)
        if field in evidence
    }
    if prose is not None:
        copied["prose"] = prose
    return {
        "gap_tags": list(tags),
        "tag_evidence": copied,
        **{field: value[field] for field in COMPARISON_FLAG_FIELDS},
    }


def _tag_evidence_prose(
    evidence: Mapping[str, Any], *, context: str
) -> dict[str, Any] | None:
    """Validate a tag's prose evidence: the report's sentence and its page."""

    if "prose" not in evidence:
        return None
    prose = evidence["prose"]
    if not isinstance(prose, dict):
        raise ValueError(f"{context} tag_evidence prose must be an object")
    missing = [field for field in TAG_EVIDENCE_PROSE_FIELDS if field not in prose]
    unknown = sorted(set(prose) - set(TAG_EVIDENCE_PROSE_FIELDS))
    if missing or unknown:
        raise ValueError(
            f"{context} tag_evidence prose fields do not match the contract; "
            f"missing={missing}, unknown={unknown}"
        )
    if not _positive_int(prose["pdf_page"]):
        raise ValueError(
            f"{context} tag_evidence prose pdf_page must be an integer of at "
            "least 1"
        )
    text = prose["text"]
    # The sentence as the report prints it, its line breaks joined: one line,
    # single spaces, nothing around it.
    if not isinstance(text, str) or not text.strip() or text != " ".join(
        text.split()
    ):
        raise ValueError(
            f"{context} tag_evidence prose text must be the report's sentence "
            "on one line, with single spaces"
        )
    if len(text) > TAG_EVIDENCE_MAX_LENGTH:
        raise ValueError(
            f"{context} tag_evidence prose text is longer than "
            f"{TAG_EVIDENCE_MAX_LENGTH} characters"
        )
    return {field: prose[field] for field in TAG_EVIDENCE_PROSE_FIELDS}


def _comparison(row: Mapping[str, Any], *, row_key: str) -> dict[str, Any] | None:
    if "comparison" not in row:
        return None
    return validate_comparison(
        row["comparison"],
        context=f"precomputed checkpoint row {row_key!r} comparison",
    )


def _alignment_id(source_id: str, row_key: str, fact_key: str) -> str:
    return f"precomputed-checkpoint:{source_id}:{row_key}:{fact_key}"


def _composite_alignments(
    entry: PrecomputedCheckpointEntry,
    facts: tuple[FactContract, ...],
    *,
    source_id: str,
    checkpoint_sha256: str,
) -> tuple[tuple[AlignedFact, ...], tuple[AlignmentDeclaration, ...]]:
    if not entry.composite:
        return (), ()

    aligned: list[AlignedFact] = []
    declarations: list[AlignmentDeclaration] = []
    anchor_alignment_id = _alignment_id(
        source_id,
        entry.row_key,
        entry.anchor_fact_key,
    )
    for index, fact in enumerate(facts):
        is_anchor = index == 0
        alignment_id = _alignment_id(source_id, entry.row_key, fact.fact_key)
        metadata: dict[str, Any] = {
            "alignment_kind": "semantic",
            "benchmark_basis": "chronicle_record_sum",
            "checkpoint_row_key": entry.row_key,
            "group_anchor_alignment_id": anchor_alignment_id,
            "independent_group_score": is_anchor,
            "calibration_exposure": entry.calibration_exposure.value,
        }
        if is_anchor:
            metadata.update(
                {
                    "chronicle_record_ids": list(entry.chronicle_record_ids),
                    "input_fact_keys": list(entry.fact_keys),
                }
            )
        else:
            metadata.update(
                {
                    "component_record_id": entry.chronicle_record_ids[index],
                    "component_fact_key": fact.fact_key,
                }
            )
        aligned.append(
            AlignedFact(
                alignment_id=alignment_id,
                source_fact_key=fact.fact_key,
                observed_period=fact.period,
                observed_value=fact.value,
                target_period=fact.period,
                aligned_value=entry.benchmark_value,
                alignment_model="chronicle_record_sum",
                alignment_version=checkpoint_sha256,
                factor_sources=(
                    entry.chronicle_record_ids
                    if is_anchor
                    else (anchor_alignment_id,)
                ),
                method_quality=AlignmentQuality.VALIDATED,
                backtest_error=None,
                metadata=metadata,
            )
        )
        declarations.append(
            AlignmentDeclaration(
                alignment_id=alignment_id,
                source_id=source_id,
                measure=fact.measure,
                source_period=fact.period,
                target_period=fact.period,
                quality=AlignmentQuality.VALIDATED,
                fact_key=fact.fact_key,
                score_eligible=is_anchor and entry.supported,
                calibration_exposure=entry.calibration_exposure,
                semantic=True,
            )
        )
    return tuple(aligned), tuple(declarations)


def load_precomputed_checkpoint(
    checkpoint_path: str | Path,
    facts: Iterable[FactContract],
    *,
    calibration_target_record_ids: Iterable[str] = (),
) -> PrecomputedCheckpoint:
    """Load, resolve, and Chronicle-cross-check one immutable checkpoint."""

    path = Path(checkpoint_path)
    checkpoint_bytes = path.read_bytes()
    checkpoint_sha256 = hashlib.sha256(checkpoint_bytes).hexdigest()
    try:
        payload = json.loads(checkpoint_bytes)
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid precomputed checkpoint JSON: {path}") from error
    if not isinstance(payload, dict):
        raise ValueError("precomputed checkpoint must be a JSON object")
    if payload.get("schema_version") != CHECKPOINT_SCHEMA:
        raise ValueError(
            "unsupported precomputed checkpoint schema: "
            f"{payload.get('schema_version')!r}"
        )

    context = "precomputed checkpoint"
    source_id = _required_text(payload, "source_id", context=context)
    label = _required_text(payload, "label", context=context)
    engine = _required_text(payload, "engine", context=context)
    dataset = _required_text(payload, "dataset", context=context)
    jurisdiction = _required_text(payload, "jurisdiction", context=context)
    provenance = _required_text(payload, "provenance", context=context)
    population_year = payload.get("population_year")
    if (
        not isinstance(population_year, int)
        or isinstance(population_year, bool)
        or population_year < 1000
        or population_year > 9999
    ):
        raise ValueError("precomputed checkpoint requires a four-digit population_year")
    inputs = payload.get("inputs", {})
    if not isinstance(inputs, dict):
        raise ValueError("precomputed checkpoint inputs must be an object")
    presentation = _presentation(payload)
    benchmark_sources = _benchmark_sources(payload)
    row_payloads = payload.get("rows")
    if not isinstance(row_payloads, list):
        raise ValueError("precomputed checkpoint rows must be an array")

    fact_values = tuple(facts)
    facts_by_record_id: dict[str, FactContract] = {}
    for fact in fact_values:
        record_id = fact.lineage.get("source_record_id")
        if not isinstance(record_id, str) or not record_id:
            continue
        if record_id in facts_by_record_id:
            raise ValueError(
                "snapshot contains duplicate Chronicle source_record_id: "
                f"{record_id}"
            )
        facts_by_record_id[record_id] = fact

    target_ids = frozenset(calibration_target_record_ids)
    entries: list[PrecomputedCheckpointEntry] = []
    aligned_facts: list[AlignedFact] = []
    declarations: list[AlignmentDeclaration] = []
    unresolved_record_ids: dict[str, str] = {}
    unresolved_rows: dict[str, str] = {}
    seen_row_keys: set[str] = set()
    seen_anchors: set[str] = set()
    for index, row in enumerate(row_payloads):
        if not isinstance(row, dict):
            raise ValueError(f"precomputed checkpoint row {index} must be an object")
        row_context = f"precomputed checkpoint row {index}"
        row_key = _required_text(row, "row_key", context=row_context)
        if row_key in seen_row_keys:
            raise ValueError(f"precomputed checkpoint has duplicate row_key: {row_key}")
        seen_row_keys.add(row_key)
        role = _required_text(row, "role", context=row_context)
        if role not in {"target", "validation"}:
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} has invalid role {role!r}"
            )
        concept = _required_text(row, "concept", context=row_context)
        note = _required_text(row, "note", context=row_context)
        unit = _required_text(row, "unit", context=row_context)
        estimate_basis = _required_text(
            row, "estimate_basis", context=row_context
        )
        if estimate_basis not in ESTIMATE_BASES:
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} has invalid "
                f"estimate_basis {estimate_basis!r}"
            )

        record_id_payload = row.get("chronicle_record_ids")
        if not isinstance(record_id_payload, list) or not record_id_payload:
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} requires record IDs"
            )
        if any(not isinstance(value, str) or not value for value in record_id_payload):
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} has a blank record ID"
            )
        record_ids = tuple(record_id_payload)
        if len(record_ids) != len(set(record_ids)):
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} has duplicate record IDs"
            )
        estimate_source = _estimate_source(row, row_key=row_key)
        comparison = _comparison(row, row_key=row_key)

        missing = tuple(
            record_id for record_id in record_ids if record_id not in facts_by_record_id
        )
        if missing:
            reason = "no snapshot fact has this Chronicle source_record_id"
            for record_id in missing:
                unresolved_record_ids[record_id] = reason
            unresolved_rows[row_key] = (
                "unresolved Chronicle record IDs: " + ", ".join(missing)
            )
            continue
        resolved_facts = tuple(facts_by_record_id[value] for value in record_ids)
        if any(fact.jurisdiction != jurisdiction for fact in resolved_facts):
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} resolves outside "
                f"jurisdiction {jurisdiction}"
            )
        if benchmark_sources is not None:
            for fact in resolved_facts:
                if _source_root(fact) not in benchmark_sources:
                    raise ValueError(
                        f"precomputed checkpoint row {row_key!r} benchmark "
                        f"{fact.source!r} is outside benchmark_sources "
                        f"{list(benchmark_sources)}"
                    )
                if fact.provenance_class != BENCHMARK_PROVENANCE_CLASS:
                    raise ValueError(
                        f"precomputed checkpoint row {row_key!r} benchmark is a "
                        f"{fact.provenance_class!r} fact; a checkpoint that "
                        "names its benchmark sources is compared with "
                        "administrative facts only"
                    )
        period_value = str(row.get("period", ""))
        if not period_value or any(
            fact.period.value != period_value for fact in resolved_facts
        ):
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} period does not match "
                "its Chronicle facts"
            )
        observed_period = resolved_facts[0].period
        if any(fact.period != observed_period for fact in resolved_facts):
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} mixes period types"
            )
        if presentation is not None:
            _check_row_system_year(presentation, observed_period, row_key=row_key)
        normalized_unit = _normalized_unit(unit)
        if any(
            _normalized_unit(fact.unit) != normalized_unit
            for fact in resolved_facts
        ):
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} unit does not match "
                "its Chronicle facts"
            )

        benchmark_value = _decimal(
            row.get("benchmark_value"), field="benchmark_value", row_key=row_key
        )
        chronicle_sum = sum(
            (fact.value for fact in resolved_facts), Decimal(0)
        )
        if benchmark_value != chronicle_sum:
            raise ValueError(
                f"precomputed checkpoint row {row_key!r} benchmark does not "
                f"match Chronicle sum: {benchmark_value} != {chronicle_sum}"
            )

        estimate_payload = row.get("estimate")
        if estimate_basis == "unsupported":
            if estimate_payload is not None:
                raise ValueError(
                    f"unsupported precomputed checkpoint row {row_key!r} "
                    "must not contain an estimate"
                )
            estimate = None
        else:
            if estimate_payload is None:
                raise ValueError(
                    f"supported precomputed checkpoint row {row_key!r} "
                    "requires an estimate"
                )
            estimate = _decimal(
                estimate_payload, field="estimate", row_key=row_key
            )
        if estimate_source is not None:
            _check_estimate_source(
                estimate_source,
                row_key=row_key,
                estimate_basis=estimate_basis,
                estimate=estimate,
                unit=unit,
            )

        fact_keys = tuple(fact.fact_key for fact in resolved_facts)
        anchor_fact_key = fact_keys[0]
        if anchor_fact_key in seen_anchors:
            raise ValueError(
                "precomputed checkpoint rows resolve to duplicate anchor fact: "
                f"{anchor_fact_key}"
            )
        seen_anchors.add(anchor_fact_key)
        entry = PrecomputedCheckpointEntry(
            row_key=row_key,
            role=role,
            concept=concept,
            chronicle_record_ids=record_ids,
            fact_keys=fact_keys,
            anchor_fact_key=anchor_fact_key,
            observed_period=observed_period,
            benchmark_value=benchmark_value,
            estimate=estimate,
            estimate_basis=estimate_basis,
            unit=unit,
            note=note,
            calibration_exposure=checkpoint_calibration_exposure(
                record_ids,
                estimate_basis,
                target_ids,
            ),
            estimate_source=estimate_source,
            comparison=comparison,
        )
        entries.append(entry)
        row_alignments, row_declarations = _composite_alignments(
            entry,
            resolved_facts,
            source_id=source_id,
            checkpoint_sha256=checkpoint_sha256,
        )
        aligned_facts.extend(row_alignments)
        declarations.extend(row_declarations)

    return PrecomputedCheckpoint(
        source_id=source_id,
        label=label,
        engine=engine,
        dataset=dataset,
        jurisdiction=jurisdiction,
        population_year=population_year,
        provenance=provenance,
        inputs=dict(inputs),
        checkpoint_sha256=checkpoint_sha256,
        row_count=len(row_payloads),
        entries=tuple(entries),
        aligned_facts=tuple(aligned_facts),
        declarations=tuple(declarations),
        unresolved_record_ids=unresolved_record_ids,
        unresolved_rows=unresolved_rows,
        presentation=presentation,
        benchmark_sources=benchmark_sources,
    )


def _supported_status(entry: PrecomputedCheckpointEntry) -> CapabilityStatus:
    if (
        entry.calibration_exposure
        is CalibrationExposure.DIRECT_CALIBRATION_TARGET
    ):
        return CapabilityStatus.CALIBRATION_TARGET
    if entry.estimate_basis == "engine_simulated":
        return CapabilityStatus.MODEL
    return CapabilityStatus.DIRECT


def precomputed_checkpoint_capability_specs(
    checkpoint: PrecomputedCheckpoint,
    *,
    source: EvaluationSourceManifest,
) -> tuple[PrecomputedCapabilitySpec, ...]:
    """Describe both supported and explicitly unsupported checkpoint rows."""

    if checkpoint.source_id != source.source_id:
        raise ValueError("precomputed checkpoint and source manifest IDs differ")
    if checkpoint.jurisdiction not in source.jurisdictions:
        raise ValueError(
            "precomputed checkpoint jurisdiction is absent from source manifest"
        )

    alignment_by_fact_key = {
        row.source_fact_key: row for row in checkpoint.aligned_facts
    }
    specs: list[PrecomputedCapabilitySpec] = []
    for entry in checkpoint.entries:
        alignment = alignment_by_fact_key.get(entry.anchor_fact_key)
        supported = entry.supported
        specs.append(
            PrecomputedCapabilitySpec(
                source_id=checkpoint.source_id,
                fact_key=entry.anchor_fact_key,
                mapping_release=MAPPING_RELEASE,
                status=(
                    _supported_status(entry)
                    if supported
                    else CapabilityStatus.UNSUPPORTED_CONCEPT
                ),
                mapping_id=f"precomputed-checkpoint:{entry.row_key}",
                mapping_quality=(
                    MappingQuality.EXACT if supported else MappingQuality.NONE
                ),
                population_period=source.population_period,
                policy_period=source.policy_period,
                period_treatment=(
                    PeriodTreatment.ALIGNED_FACT
                    if supported and alignment is not None
                    else (
                        PeriodTreatment.NATIVE
                        if supported
                        else PeriodTreatment.UNSUPPORTED
                    )
                ),
                alignment_id=(
                    alignment.alignment_id
                    if supported and alignment is not None
                    else None
                ),
                alignment_quality=(
                    alignment.method_quality
                    if supported and alignment is not None
                    else AlignmentQuality.NONE
                ),
                geography_method="precomputed_chronicle_record_alignment",
                calibration_exposure=entry.calibration_exposure,
                score_eligible=supported,
                reason_code=(
                    None if supported else "checkpoint_estimate_unsupported"
                ),
                reason_detail=None if supported else entry.note,
            )
        )
    return tuple(specs)


def materialize_precomputed_results(
    capabilities: Iterable[CapabilityResult],
    specs: Iterable[PrecomputedCapabilitySpec],
    *,
    source_id: str,
    estimates_by_fact_key: Mapping[str, Decimal],
    estimate_bases_by_fact_key: Mapping[str, str],
    dataset_version: str,
    model_version: str | None,
    estimate_sources_by_fact_key: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[tuple[CapabilityResult, ...], tuple[EvaluationResult, ...]]:
    """Apply a generic reviewed surface and materialize its supported values."""

    from ..full_run import apply_precomputed_capability_specs

    spec_values = tuple(specs)
    supported_fact_keys = {
        spec.fact_key
        for spec in spec_values
        if spec.source_id == source_id
        and spec.status not in UNSUPPORTED_CAPABILITY_STATUSES
    }
    estimate_fact_keys = set(estimates_by_fact_key)
    if estimate_fact_keys != set(estimate_bases_by_fact_key):
        raise ValueError(
            "precomputed estimates and estimate bases have different facts"
        )
    if estimate_fact_keys != supported_fact_keys:
        raise ValueError(
            "precomputed estimates do not match the supported capability surface"
        )
    estimate_sources = dict(estimate_sources_by_fact_key or {})
    if not set(estimate_sources) <= supported_fact_keys:
        raise ValueError(
            "precomputed estimate sources name facts outside the supported "
            "capability surface"
        )

    materialized_capabilities = apply_precomputed_capability_specs(
        capabilities,
        spec_values,
    )
    results: list[EvaluationResult] = []
    for materialized in materialized_capabilities:
        if (
            materialized.source_id != source_id
            or materialized.fact_key not in supported_fact_keys
        ):
            continue
        estimate = estimates_by_fact_key[materialized.fact_key]
        if not estimate.is_finite():
            raise ValueError(
                f"precomputed estimate is non-finite: {materialized.fact_key}"
            )
        results.append(
            EvaluationResult.from_capability(
                materialized,
                estimate=estimate,
                dataset_version=dataset_version,
                model_version=model_version,
                estimate_basis=estimate_bases_by_fact_key[
                    materialized.fact_key
                ],
                estimate_source=(
                    dict(estimate_sources[materialized.fact_key])
                    if materialized.fact_key in estimate_sources
                    else None
                ),
            )
        )
    return materialized_capabilities, tuple(results)


def materialize_precomputed_checkpoint_results(
    capabilities: Iterable[CapabilityResult],
    checkpoint: PrecomputedCheckpoint,
    *,
    source: EvaluationSourceManifest,
) -> tuple[tuple[CapabilityResult, ...], tuple[EvaluationResult, ...]]:
    """Materialize every supported row while retaining unsupported reasons."""

    specs = precomputed_checkpoint_capability_specs(checkpoint, source=source)
    supported_entries = tuple(entry for entry in checkpoint.entries if entry.supported)
    return materialize_precomputed_results(
        capabilities,
        specs,
        source_id=checkpoint.source_id,
        estimates_by_fact_key={
            entry.anchor_fact_key: entry.estimate
            for entry in supported_entries
            if entry.estimate is not None
        },
        estimate_bases_by_fact_key={
            entry.anchor_fact_key: entry.estimate_basis
            for entry in supported_entries
        },
        dataset_version=source.dataset_version,
        model_version=source.model_version,
        estimate_sources_by_fact_key={
            entry.anchor_fact_key: entry.estimate_source
            for entry in supported_entries
            if entry.estimate_source is not None
        },
    )
