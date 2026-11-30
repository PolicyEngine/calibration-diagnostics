"""Build standalone EUROMOD checkpoints from the JRC EUROMOD country reports 2026.

EUROMOD totals are simulated on uprated EU-SILC survey input; they are not
administrative statistics. Each JRC EUROMOD country report prints them in its
Annex 3 tables A3.1 to A3.6 for the 2022 to 2025 tax-benefit systems, with a
Simulated (Y/N) flag per row and, for many rows, an External comparator. This
script has two steps.

``extract`` reads each report PDF named in
``integrations/euromod_jrc_2026/reports.yaml`` (SHA-256 checked, then
``pdftotext -layout`` and ``scripts/jrc_euromod_annex.py``) and writes
``integrations/euromod_jrc_2026/cells/<cc>.csv``: every printed EUROMOD cell,
and the report's External value for the same row and year. ``--check``
rebuilds the files in memory and fails if a committed file differs::

    uv run python scripts/build_euromod_jrc_checkpoints.py extract --pdf-dir DIR [--check]

``build`` joins those cells to a compiled Chronicle snapshot through
``integrations/euromod_jrc_2026/mappings.yaml`` and writes, per country, a
standalone checkpoint ``euromod_<cc>2026_jrc_silc.json`` and a gate report::

    uv run python scripts/build_euromod_jrc_checkpoints.py build \\
        --snapshot SNAPSHOT --output DIR [--country FR ...]

A (row, year) becomes a checkpoint row only when the report prints an External
value for it and the Eurostat benchmark lies within the mapping's tolerance of
that External value, which checks that both describe the same concept. The
External value never becomes a benchmark. Benchmarks are the Chronicle facts
themselves, so every checkpoint declares ``benchmark_sources: [eurostat]`` and
the adapter refuses any non-administrative benchmark.

Each compared row also carries ``comparison``: its gap tags and the report's
Source and Comments cells behind them, and, for a tag that rests on a
sentence of the report's prose, that sentence and its PDF page, from
``integrations/euromod_jrc_2026/tags.yaml``, which must list exactly the
mapping candidates.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jrc_euromod_annex as annex  # noqa: E402

from evaluation_harness.adapters.precomputed_checkpoint import (  # noqa: E402
    CHECKPOINT_SCHEMA,
    COMPARISON_FLAG_FIELDS,
    PUBLISHED_TOTALS_KIND,
    SILC_INCOME_YEAR_NOT_STATED,
    silc_income_year_for_system_year,
    validate_comparison,
    validate_presentation,
)
from evaluation_harness.contracts import FactContract  # noqa: E402
from evaluation_harness.full_run import load_snapshot_facts  # noqa: E402

INTEGRATION = ROOT / "integrations" / "euromod_jrc_2026"
REPORTS_PATH = INTEGRATION / "reports.yaml"
MAPPINGS_PATH = INTEGRATION / "mappings.yaml"
TAGS_PATH = INTEGRATION / "tags.yaml"
CELLS_DIR = INTEGRATION / "cells"

TABLES = (1, 2, 3, 4, 5, 6)
COUNT_TABLES = {1, 3, 5}
THOUSAND_PERSONS = "thousand persons"
MILLION_CURRENCY = "million national currency per year"
NOT_PRINTED = "not_printed"
BENCHMARK_SOURCE = "eurostat"
BENCHMARK_UNIT = "eur"
# Every checkpoint this script writes reproduces totals from a published
# report; its presentation says so (the adapter's PRESENTATION_KINDS).
PRESENTATION_KIND = PUBLISHED_TOTALS_KIND
MILLION = Decimal(1_000_000)
# How an input_period states an EU-SILC income reference year: "income
# reference year 2023", or "income reference period the previous calendar
# year (2023)".  Only a year directly after exactly those words counts; the
# wave year ("EU-SILC 2024") and the population year do not, however close
# they stand.  Each statement gives one year: a year joined to a second one by
# a comma, "or", "and", "to", a slash or a dash ("2022 or 2023", "2022–2023")
# is not read at all.  Other joiners are not recognized, so give each year its
# own statement.
_INCOME_REFERENCE_YEAR = re.compile(
    r"\bincome reference (?:"
    r"year (?P<year>[0-9]{4})"
    r"|period the previous calendar year \((?P<period_year>[0-9]{4})\)"
    r")(?!(?:,? | or | and | to | ?[/–-] ?)?[0-9])"
)
# The adapter accepts printed numbers in exactly this form.  Match it with
# fullmatch, which "$" does not stand for: it also matches before a newline.
_PRINTED = re.compile(r"-?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?")

CELL_COLUMNS = (
    "table",
    "table_row",
    "variable",
    "row_label",
    "row_kind",
    "simulated",
    "components_simulated",
    "year",
    "euromod_printed",
    "external_printed",
    "unit",
    "pdf_page",
)
GATE_COLUMNS = (
    "country",
    "table",
    "table_row",
    "variable",
    "year",
    "status",
    "euromod_eur",
    "external_eur",
    "benchmark_eur",
    "benchmark_over_external",
    "chronicle_record_ids",
    "gap_tags",
    # The report's prose statement a tag rests on (tag_evidence.prose); empty
    # when the tags rest on the Source and Comments cells alone.
    "tag_prose_pdf_page",
    "tag_prose_text",
    "external_survey_based_stated",
    "external_scope_beyond_private_households_stated",
    "input_basis",
    # engine_simulated or input_carried (report flag N: carried from the
    # uprated input, not simulated); empty for an income-list total whose
    # components are not all flagged Y.
    "estimate_basis",
    "system_year",
    # The SILC income year of the input this row's system year runs on, as
    # the report states it ("2023", "2022 or 2023"), or "not stated in the
    # report".
    "silc_income_year",
)

# Gate statuses, in the order they are checked.
COMPARED = "compared"
NO_EXTERNAL = "excluded_no_external_value"
NO_BENCHMARK = "excluded_no_eurostat_fact"
# The report prints, as this row's Source, the Source text of another row
# (mappings.yaml ``external_source_repeats``), so its External value does not
# confirm the concept.
EXTERNAL_SOURCE_MISMATCH = "excluded_external_source_mismatch"
CONCEPT_GAP = "excluded_concept_gap"
UNVERIFIED_TOTAL = "excluded_total_flag_unverified"
TAG_KEY_FIELDS = ("table", "row", "variable")
# Each tags.yaml entry: its key, then the report's cells and the tagger's
# reading of them.  ``note`` (the tagger's reading) and ``prose`` (a sentence
# of the report's prose that a tag rests on, with its PDF page) are optional.
TAG_ENTRY_FIELDS = (
    *TAG_KEY_FIELDS,
    "gap_tags",
    "pdf_page",
    "source",
    "comments",
    *COMPARISON_FLAG_FIELDS,
)
TAG_ENTRY_OPTIONAL_FIELDS = ("note", "prose")


@dataclass(frozen=True)
class Cell:
    table: str
    table_row: int
    variable: str
    row_label: str
    row_kind: str
    simulated: str
    components_simulated: str
    year: int
    euromod_printed: str
    external_printed: str
    unit: str
    pdf_page: int


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_yaml(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text())
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must hold a mapping")
    return payload


def _decimal(printed: str) -> Decimal:
    return Decimal(printed.replace(",", ""))


# --- extract -----------------------------------------------------------------


def pdf_text(pdf: Path) -> str:
    result = subprocess.run(
        ["pdftotext", "-layout", str(pdf), "-"], check=True, capture_output=True
    )
    return result.stdout.decode("utf-8", errors="replace")


def _series_offsets(number: int, header: list[str]) -> tuple[int, int]:
    """Return the raw-token offsets of the EUROMOD and External blocks."""

    expected = (
        ["EUROMOD", "External"] if number in (1, 2) else ["EUROMOD", "SILC", "External"]
    )
    if header and header != expected:
        raise ValueError(f"A3.{number}: unexpected header groups {header}")
    # A3.1/A3.2: EUROMOD x4 | External x4 | Ratio x4.
    # A3.3-A3.6: EUROMOD x4 | SILC x4 | Ratio x4 | External x4 | Ratio x4.
    return 0, (4 if number in (1, 2) else 12)


def _normalized(text: str) -> str:
    return " ".join(text.split())


def extract_cells(code: str, text: str, system_years: Iterable[int]) -> list[Cell]:
    years = tuple(system_years)
    tables, _blocks, _issues, _lines = annex.parse_text(text, set(TABLES))
    missing = [number for number in TABLES if number not in tables]
    if missing:
        raise ValueError(f"{code}: tables {missing} not found in the report text")
    cells: list[Cell] = []
    for number in TABLES:
        table = tables[number]
        if [int(year) for year in table["years"][: len(years)]] != list(years):
            raise ValueError(f"{code} A3.{number}: EUROMOD years {table['years'][:4]}")
        euromod_offset, external_offset = _series_offsets(number, table["series"])
        rows = table["rows"]
        for row in rows:
            variable = annex.find_code(row.label)
            if not variable:
                raise ValueError(f"{code} A3.{number}: row without a code: {row.label!r}")
            label = _normalized(row.label)
            simulated = row.flag if row.flag in ("Y", "N") else NOT_PRINTED
            components_simulated = ""
            if row.kind == "aggregate":
                flags = [
                    other.flag
                    for other in rows
                    if other.kind == "component"
                    and _normalized(other.group) == label
                ]
                if flags:
                    components_simulated = (
                        "Y" if all(flag == "Y" for flag in flags) else "N"
                    )
            for index, year in enumerate(years):
                token = row.raw[euromod_offset + index]
                if annex.parse_value(token) is None:
                    continue
                external = row.raw[external_offset + index]
                for printed in (token, external):
                    if printed != "NaN" and not _PRINTED.fullmatch(printed):
                        raise ValueError(f"{code} A3.{number}: unexpected token {printed!r}")
                cells.append(
                    Cell(
                        table=f"A3.{number}",
                        table_row=row.idx + 1,
                        variable=variable,
                        row_label=label,
                        row_kind=row.kind,
                        simulated=simulated,
                        components_simulated=components_simulated,
                        year=year,
                        euromod_printed=token,
                        external_printed=(
                            external if annex.parse_value(external) is not None else ""
                        ),
                        unit=THOUSAND_PERSONS if number in COUNT_TABLES else MILLION_CURRENCY,
                        pdf_page=row.page,
                    )
                )
    return cells


def cells_csv(cells: Iterable[Cell]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CELL_COLUMNS)
    for cell in cells:
        writer.writerow([getattr(cell, column) for column in CELL_COLUMNS])
    return buffer.getvalue().encode("utf-8")


def read_cells(path: Path) -> list[Cell]:
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != CELL_COLUMNS:
            raise ValueError(f"{path} columns {reader.fieldnames} != {CELL_COLUMNS}")
        return [
            Cell(
                **{
                    **row,
                    "table_row": int(row["table_row"]),
                    "year": int(row["year"]),
                    "pdf_page": int(row["pdf_page"]),
                }
            )
            for row in reader
        ]


def extract(pdf_dir: Path, countries: Iterable[str], check: bool) -> int:
    reports = load_yaml(REPORTS_PATH)
    years = reports["system_years"]
    differences = []
    for code in countries:
        report = reports["countries"][code]
        pdf = pdf_dir / Path(report["report_url"]).name
        digest = _sha256(pdf.read_bytes())
        if digest != report["report_sha256"]:
            raise ValueError(f"{pdf}: sha256 {digest} != {report['report_sha256']}")
        data = cells_csv(extract_cells(code, pdf_text(pdf), years))
        target = CELLS_DIR / f"{code.lower()}.csv"
        if check:
            if not target.exists() or target.read_bytes() != data:
                differences.append(str(target))
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        count = len(data.splitlines()) - 1
        print(f"{code}: {count} cells -> {target.relative_to(ROOT)}")
    if differences:
        print("cells differ from the reports: " + ", ".join(differences))
        return 1
    return 0


# --- build -------------------------------------------------------------------

FactIndex = dict[tuple[str, str, str, str, str], list[FactContract]]


def index_facts(facts: Iterable[FactContract]) -> FactIndex:
    """Index Eurostat facts by (dataset, item dimension, code, geo, year)."""

    index: FactIndex = defaultdict(list)
    for fact in facts:
        record_id = fact.lineage.get("source_record_id", "")
        root, _, rest = record_id.partition(".")
        if root != BENCHMARK_SOURCE:
            continue
        dataset = rest.split(".", 1)[0]
        geo = fact.dimensions.get("geo")
        for dimension in ("na_item", "spdep"):
            code = fact.dimensions.get(dimension)
            if code is not None and geo is not None:
                index[(dataset, dimension, str(code), str(geo), fact.period.value)].append(
                    fact
                )
    return index


def _resolve(index: FactIndex, benchmark: dict[str, str], geo: str, year: int):
    key = (benchmark["dataset"], benchmark["dimension"], benchmark["code"], geo, str(year))
    matches = index.get(key, [])
    if len(matches) > 1:
        ids = sorted(fact.lineage["source_record_id"] for fact in matches)
        raise ValueError(f"{key} matches several Chronicle facts: {ids}")
    if not matches:
        return None
    fact = matches[0]
    if fact.provenance_class != "administrative" or fact.unit != BENCHMARK_UNIT:
        raise ValueError(
            f"{fact.lineage['source_record_id']} is {fact.provenance_class} in "
            f"{fact.unit}; benchmarks must be administrative EUR facts"
        )
    return fact


def _json_number(value: Decimal) -> int | str:
    if value != value.to_integral_value():
        return str(value)
    return int(value)


def _basis(cell: Cell) -> str | None:
    if cell.simulated == "Y":
        return "engine_simulated"
    if cell.simulated == "N":
        return "input_carried"
    # Income-list totals carry no printed flag. They are simulated only when
    # every component row the report prints under them is flagged Y.
    return "engine_simulated" if cell.components_simulated == "Y" else None


def _note(cell: Cell) -> str:
    note = (
        f"EUROMOD {cell.variable}, {cell.row_label}: JRC EUROMOD country report "
        f"2026, table {cell.table}, row {cell.table_row}."
    )
    if cell.simulated == "N":
        note += (
            " Flagged N: an EU-SILC input that EUROMOD uprates and carries, "
            "not a simulation."
        )
    elif cell.simulated == NOT_PRINTED:
        note += (
            " Income-list total with no printed flag; every component row "
            "under it is flagged Y."
        )
    return note


def _tag_key(entry: dict[str, Any]) -> tuple[str, int, str]:
    return (entry["table"], entry["row"], entry["variable"])


def country_tags(
    code: str, tags: dict[str, Any], candidates: list[dict[str, Any]]
) -> dict[tuple[str, int, str], dict[str, Any]]:
    """Return each mapping candidate's comparison object from tags.yaml.

    tags.yaml must list exactly the country's mapping candidates, so a
    candidate added without reading its Source and Comments cells is refused.
    """

    entries = tags["countries"].get(code, [])
    by_key: dict[tuple[str, int, str], dict[str, Any]] = {}
    for position, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"{code} tags.yaml entry {position} must be a mapping")
        missing = [field for field in TAG_ENTRY_FIELDS if field not in entry]
        unknown = sorted(
            set(entry) - set(TAG_ENTRY_FIELDS) - set(TAG_ENTRY_OPTIONAL_FIELDS)
        )
        if missing or unknown:
            raise ValueError(
                f"{code} tags.yaml entry {position} fields do not match the "
                f"contract; missing={missing}, unknown={unknown}"
            )
        key = _tag_key(entry)
        if key in by_key:
            raise ValueError(f"{code} tags.yaml lists {key} twice")
        evidence = {
            "pdf_page": entry["pdf_page"],
            "source": entry["source"],
            "comments": entry["comments"],
        }
        for field in TAG_ENTRY_OPTIONAL_FIELDS:
            if field in entry:
                evidence[field] = entry[field]
        comparison = {
            "gap_tags": entry["gap_tags"],
            "tag_evidence": evidence,
            **{field: entry[field] for field in COMPARISON_FLAG_FIELDS},
        }
        by_key[key] = validate_comparison(
            comparison, context=f"{code} tags.yaml {key}"
        )
    candidate_keys = {_tag_key(candidate) for candidate in candidates}
    if set(by_key) != candidate_keys:
        raise ValueError(
            f"{code} tags.yaml and mappings.yaml list different candidates: "
            f"untagged={sorted(candidate_keys - set(by_key))}, "
            f"unmapped={sorted(set(by_key) - candidate_keys)}"
        )
    return by_key


def _flag(value: bool) -> str:
    return "true" if value else "false"


def _joined(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _provenance(
    reports: dict[str, Any], report: dict[str, Any], rows: list[dict[str, Any]]
) -> str:
    input_basis = " ".join(reports["input_basis"].split())
    years = reports["system_years"]
    tables = sorted({row["estimate_source"]["table"] for row in rows})
    where = "Annex 3"
    if tables:
        where += f", table{'s' if len(tables) > 1 else ''} {_joined(tables)}"
    text = (
        f"{input_basis} Published in the JRC EUROMOD Country Report – "
        f"{report['name']} {years[0]}–{years[-1]} (2026), {where}; input "
        f"{report['input_dataset']}."
    )
    if any(row["estimate_basis"] == "input_carried" for row in rows):
        text += (
            " Rows the report flags Simulated = N are carried from that "
            "uprated input, not simulated."
        )
    return text + (
        " Each total is compared with the Eurostat administrative total for "
        "the same concept and year."
    )


def stated_income_reference_years(input_period: str) -> list[int]:
    """Return the income reference years an input_period states, in order."""

    text = " ".join(input_period.split())
    return sorted(
        {
            int(match["year"] or match["period_year"])
            for match in _INCOME_REFERENCE_YEAR.finditer(text)
        }
    )


def _is_year(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def silc_income_years_by_system_year(
    code: str, report: dict[str, Any], system_years: list[int]
) -> dict[int, list[int]]:
    """Return, per system year, the EU-SILC income years the report states.

    reports.yaml records them as ``silc_income_years_by_system_year``: for
    each of the reports' system years, the income reference year(s) of the
    input that system runs on, from the report's database tables ("Income
    reference period"); an empty list where the report does not plainly state
    the income year of the input that system year runs on.  Spain's report
    lists two EU-SILC waves and does not say which
    feeds which system, so each of its system years has both.  Every listed
    year together must be exactly the income reference years
    ``input_period`` states in words: the wave year ("EU-SILC 2024") is not
    an income year, and nothing short of a full year matches.
    """

    context = f"{code} reports.yaml silc_income_years_by_system_year"
    by_year = report.get("silc_income_years_by_system_year")
    if not isinstance(by_year, dict) or list(by_year) != list(system_years):
        raise ValueError(
            f"{context} must list exactly the system years {system_years}, in order"
        )
    for system_year, years in by_year.items():
        if (
            not isinstance(years, list)
            or any(not _is_year(year) for year in years)
            or years != sorted(set(years))
        ):
            raise ValueError(
                f"{context} for {system_year} must be a sorted list of distinct "
                "years, empty where the report does not plainly state the income "
                "year of the input that system year runs on"
            )
    listed = sorted({year for years in by_year.values() for year in years})
    if not listed:
        raise ValueError(f"{context} states no income year for any system year")
    stated = stated_income_reference_years(report["input_period"])
    if listed != stated:
        raise ValueError(
            f"{context} lists {listed}, not exactly the income reference years "
            f"its input_period states {stated}"
        )
    return {system_year: list(years) for system_year, years in by_year.items()}


def silc_income_year_value(years: list[int]) -> str:
    """One system year's SILC income year as a figure states it.

    "2023", "2022 or 2023", or SILC_INCOME_YEAR_NOT_STATED when the report
    does not plainly state the income year of the input that system year runs
    on.
    """

    if not years:
        return SILC_INCOME_YEAR_NOT_STATED
    return " or ".join(str(year) for year in years)


def silc_income_year_label(by_year: dict[int, list[int]]) -> str:
    """The source's SILC income year(s), as its presentation states them.

    One value when every system year has the same ("2023", "2022 or 2023");
    otherwise one value per run of system years, in order: "2021 (2022
    system); 2023 (2023–2025 systems)".
    """

    runs: list[tuple[str, list[int]]] = []
    for system_year, years in by_year.items():
        value = silc_income_year_value(years)
        if runs and runs[-1][0] == value:
            runs[-1][1].append(system_year)
        else:
            runs.append((value, [system_year]))
    if len(runs) == 1:
        return runs[0][0]
    return "; ".join(
        f"{value} ({years[0]} system)"
        if len(years) == 1
        else f"{value} ({years[0]}–{years[-1]} systems)"
        for value, years in runs
    )


def _report_text(reports: dict[str, Any], report: dict[str, Any], field: str) -> str:
    """Fill a reports.yaml text template with the report's own fields."""

    years = reports["system_years"]
    return " ".join(reports[field].split()).format(
        euromod_version=reports["euromod_version"],
        national_team=report["national_team"],
        name=report["name"],
        system_years=f"{years[0]}–{years[-1]}",
    )


def build_country(
    code: str,
    reports: dict[str, Any],
    mappings: dict[str, Any],
    cells: list[Cell],
    index: FactIndex,
    *,
    snapshot_id: str,
    inputs: dict[str, str],
    tags: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    report = reports["countries"][code]
    tolerance = Decimal(str(mappings["tolerance"]))
    benchmarks = mappings["benchmarks"]
    candidates = mappings["countries"][code]
    comparisons = country_tags(code, tags, candidates)
    by_row: dict[tuple[str, int], list[Cell]] = defaultdict(list)
    for cell in cells:
        by_row[(cell.table, cell.table_row)].append(cell)
    extracted_variables = {cell.variable for cell in cells}
    for candidate in candidates:
        repeats = candidate.get("external_source_repeats")
        if repeats is not None and repeats not in extracted_variables:
            raise ValueError(
                f"{code} {candidate}: external_source_repeats names "
                f"{repeats!r}, which no extracted {code} cell has"
            )
    input_basis = " ".join(reports["input_basis"].split())
    income_years_by_system_year = silc_income_years_by_system_year(
        code, report, reports["system_years"]
    )
    income_year_label = silc_income_year_label(income_years_by_system_year)

    rows: list[dict[str, Any]] = []
    gate: list[dict[str, Any]] = []
    for candidate in candidates:
        row_cells = by_row.get((candidate["table"], candidate["row"]))
        if not row_cells:
            raise ValueError(f"{code} {candidate}: no extracted cells")
        variables = {cell.variable for cell in row_cells}
        if variables != {candidate["variable"]}:
            raise ValueError(f"{code} {candidate}: extracted variables {variables}")
        if any(cell.unit != MILLION_CURRENCY for cell in row_cells):
            raise ValueError(f"{code} {candidate}: only amount tables can be mapped")
        specs = [benchmarks[name] for name in candidate["benchmarks"]]
        comparison = comparisons[_tag_key(candidate)]
        prose = comparison["tag_evidence"].get("prose")
        for cell in sorted(row_cells, key=lambda item: item.year):
            estimate = _decimal(cell.euromod_printed) * MILLION
            facts = [_resolve(index, spec, code, cell.year) for spec in specs]
            record_ids = [
                fact.lineage["source_record_id"] for fact in facts if fact is not None
            ]
            external = (
                _decimal(cell.external_printed) * MILLION
                if cell.external_printed
                else None
            )
            benchmark = (
                sum((fact.value for fact in facts), Decimal(0))
                if all(fact is not None for fact in facts)
                else None
            )
            ratio = (
                benchmark / external
                if benchmark is not None and external not in (None, Decimal(0))
                else None
            )
            basis = _basis(cell)
            if cell.year not in income_years_by_system_year:
                raise ValueError(
                    f"{code} {candidate}: system year {cell.year} is not one of "
                    f"the reports' system years {reports['system_years']}"
                )
            # This row's own SILC income year, which the presentation label
            # (and so each bundle figure) must give for its system year.
            income_year = silc_income_year_value(
                income_years_by_system_year[cell.year]
            )
            if income_year != silc_income_year_for_system_year(
                income_year_label, cell.year
            ):
                raise ValueError(
                    f"{code}: presentation silc_income_year {income_year_label!r} "
                    f"does not give {income_year!r} for system year {cell.year}"
                )
            if external is None:
                status = NO_EXTERNAL
            elif benchmark is None:
                status = NO_BENCHMARK
            elif candidate.get("external_source_repeats"):
                status = EXTERNAL_SOURCE_MISMATCH
            elif abs(ratio - 1) > tolerance:
                status = CONCEPT_GAP
            elif basis is None:
                status = UNVERIFIED_TOTAL
            else:
                status = COMPARED
            gate.append(
                {
                    "country": code,
                    "table": cell.table,
                    "table_row": cell.table_row,
                    "variable": cell.variable,
                    "year": cell.year,
                    "status": status,
                    "euromod_eur": _json_number(estimate),
                    "external_eur": "" if external is None else _json_number(external),
                    "benchmark_eur": "" if benchmark is None else _json_number(benchmark),
                    "benchmark_over_external": (
                        "" if ratio is None else f"{ratio:.4f}"
                    ),
                    "chronicle_record_ids": " ".join(record_ids),
                    "gap_tags": " ".join(comparison["gap_tags"]),
                    "tag_prose_pdf_page": "" if prose is None else prose["pdf_page"],
                    "tag_prose_text": "" if prose is None else prose["text"],
                    **{
                        field: _flag(comparison[field])
                        for field in COMPARISON_FLAG_FIELDS
                    },
                    "input_basis": input_basis,
                    "estimate_basis": basis or "",
                    "system_year": cell.year,
                    "silc_income_year": income_year,
                }
            )
            if status != COMPARED:
                continue
            rows.append(
                {
                    "row_key": (
                        f"{cell.table.replace('.', '_').lower()}_r{cell.table_row:02d}_"
                        f"{cell.variable.lower()}_{cell.year}"
                    ),
                    "role": "validation",
                    "concept": " + ".join(spec["label"] for spec in specs),
                    "period": cell.year,
                    "chronicle_record_ids": record_ids,
                    "benchmark_value": _json_number(benchmark),
                    "estimate": _json_number(estimate),
                    "estimate_basis": basis,
                    "unit": BENCHMARK_UNIT,
                    "note": _note(cell),
                    "estimate_source": {
                        "report_url": report["report_url"],
                        "report_sha256": report["report_sha256"],
                        "table": cell.table,
                        "table_row": cell.table_row,
                        "variable": cell.variable,
                        "simulated": cell.simulated,
                        "pdf_page": cell.pdf_page,
                        "printed_value": cell.euromod_printed,
                        "printed_unit": cell.unit,
                    },
                    "comparison": comparison,
                }
            )
    years = reports["system_years"]
    system_years = f"{years[0]}–{years[-1]}"
    checkpoint = {
        "schema_version": CHECKPOINT_SCHEMA,
        "source_id": f"euromod_{code.lower()}2026_jrc_silc",
        "label": f"{reports['euromod_version']} on EU-SILC (JRC country report 2026)",
        "engine": f"{reports['euromod_version']}, tax-benefit systems {system_years}",
        "dataset": f"{report['input_dataset']}, uprated (JRC input, not held)",
        "jurisdiction": code,
        "population_year": report["population_year"],
        "provenance": _provenance(reports, report, rows),
        # validate_presentation holds a published_totals presentation to the
        # exact input-basis sentence, the JRC credit, the system year and the
        # SILC income year(s), so a checkpoint the adapter would refuse is
        # never written.
        "presentation": validate_presentation(
            {
                "kind": PRESENTATION_KIND,
                "input_basis": input_basis,
                "system_year": (
                    f"{system_years} (one row per tax-benefit system year)"
                ),
                "input_period": " ".join(report["input_period"].split()),
                "silc_income_year": income_year_label,
                "credit": _report_text(reports, report, "credit"),
                "acknowledgement": _report_text(
                    reports, report, "acknowledgement"
                ),
            }
        ),
        "benchmark_sources": [BENCHMARK_SOURCE],
        "inputs": {
            **inputs,
            "report_url": report["report_url"],
            "report_sha256": report["report_sha256"],
            "chronicle_snapshot_id": snapshot_id,
        },
        "rows": rows,
    }
    return checkpoint, gate


def build(snapshot: Path, output: Path, countries: Iterable[str]) -> int:
    reports = load_yaml(REPORTS_PATH)
    mappings = load_yaml(MAPPINGS_PATH)
    tags = load_yaml(TAGS_PATH)
    facts, manifest = load_snapshot_facts(snapshot)
    index = index_facts(facts)
    output.mkdir(parents=True, exist_ok=True)
    gate_rows: list[dict[str, Any]] = []
    for code in countries:
        cells_path = CELLS_DIR / f"{code.lower()}.csv"
        inputs = {
            "cells_csv_sha256": _sha256(cells_path.read_bytes()),
            "mappings_sha256": _sha256(MAPPINGS_PATH.read_bytes()),
            "tags_sha256": _sha256(TAGS_PATH.read_bytes()),
        }
        checkpoint, gate = build_country(
            code,
            reports,
            mappings,
            read_cells(cells_path),
            index,
            snapshot_id=manifest["snapshot_id"],
            inputs=inputs,
            tags=tags,
        )
        if not checkpoint["rows"]:
            raise ValueError(f"{code}: no row passed the concept gate")
        path = output / f"{checkpoint['source_id']}.json"
        path.write_text(json.dumps(checkpoint, indent=2, ensure_ascii=False) + "\n")
        gate_rows.extend(gate)
        print(
            f"{code}: {len(checkpoint['rows'])} compared of {len(gate)} candidate "
            f"cells -> {path}"
        )
    with (output / "gate_report.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=GATE_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(gate_rows)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    extract_parser = commands.add_parser("extract")
    extract_parser.add_argument("--pdf-dir", type=Path, required=True)
    extract_parser.add_argument("--check", action="store_true")
    build_parser = commands.add_parser("build")
    build_parser.add_argument("--snapshot", type=Path, required=True)
    build_parser.add_argument("--output", type=Path, required=True)
    for sub in (extract_parser, build_parser):
        sub.add_argument("--country", action="append", type=str.upper)
    args = parser.parse_args(argv)
    countries = args.country or sorted(load_yaml(REPORTS_PATH)["countries"])
    if args.command == "extract":
        return extract(args.pdf_dir, countries, args.check)
    return build(args.snapshot, args.output, countries)


if __name__ == "__main__":
    raise SystemExit(main())
