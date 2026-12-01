"""The JRC EUROMOD 2026 cells, mappings, tags, concept gate and checkpoints.

Invariants:
- every committed cell file matches its report entry and the pinned cell count;
- every mapping candidate names an extracted amount row and known benchmarks,
  and tags.yaml lists exactly the mapping candidates;
- a (row, year) is compared only when the report prints an External value
  whose Source is the row's own and the Eurostat benchmark lies within the
  tolerance of it;
- an estimate is the printed EUROMOD value times one million, a benchmark is
  the exact sum of its Chronicle facts, and Simulated N <=> input_carried;
- every compared row carries its candidate's comparison object (gap tags from
  definitional, coverage and unsourced_external only, possibly none, with the
  report's prose sentence and PDF page when a tag rests on one), and every
  checkpoint the exact input-basis label, its kind, the JRC credit and the
  SILC income year(s) the report states, exactly;
- every gate row names its estimate basis (engine_simulated or
  input_carried);
- committed checkpoints agree with the committed cells, mappings and tags.
"""

import csv
import json
import re
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from evaluation_harness.adapters.precomputed_checkpoint import (
    load_precomputed_checkpoint,
    silc_income_year_for_system_year,
)
from evaluation_harness.contracts import FactContract, TypedPeriod
from scripts import build_euromod_jrc_checkpoints as builder
from scripts.build_euromod_jrc_checkpoints import (
    COMPARED,
    CONCEPT_GAP,
    EXTERNAL_SOURCE_MISMATCH,
    MILLION_CURRENCY,
    NO_BENCHMARK,
    NO_EXTERNAL,
    UNVERIFIED_TOTAL,
    Cell,
    build_country,
    index_facts,
    load_yaml,
    read_cells,
)

INTEGRATION = builder.INTEGRATION
CHECKPOINTS = INTEGRATION / "checkpoints"
CELL_COUNTS = {"BE": 595, "ES": 687, "FR": 545, "IE": 567, "LT": 836, "NL": 292}
TOLERANCE = Decimal("0.10")
INPUT_BASIS = (
    "EUROMOD totals simulated on uprated EU-SILC survey input, not "
    "administrative statistics."
)
NATIONAL_TEAMS = {
    "BE": "Belgian",
    "ES": "Spanish",
    "FR": "French",
    "IE": "Irish",
    "LT": "Lithuanian",
    "NL": "Dutch",
}


def reports() -> dict:
    return load_yaml(builder.REPORTS_PATH)


def mappings() -> dict:
    return load_yaml(builder.MAPPINGS_PATH)


def tags() -> dict:
    return load_yaml(builder.TAGS_PATH)


def test_committed_cells_match_reports_and_pinned_counts() -> None:
    payload = reports()
    assert sorted(payload["countries"]) == sorted(CELL_COUNTS)
    assert payload["system_years"] == [2022, 2023, 2024, 2025]
    assert payload["input_basis"].startswith(
        "EUROMOD totals simulated on uprated EU-SILC survey input, not "
        "administrative statistics"
    )
    for code, report in payload["countries"].items():
        assert re.fullmatch(r"[a-f0-9]{64}", report["report_sha256"])
        assert report["report_url"].startswith("https://")
        assert report["report_url"].endswith(f"/Y16_CR_{code}.pdf")
        cells = read_cells(builder.CELLS_DIR / f"{code.lower()}.csv")
        assert len(cells) == CELL_COUNTS[code]
        keys = [(cell.table, cell.table_row, cell.year) for cell in cells]
        assert len(keys) == len(set(keys))
        for cell in cells:
            assert cell.year in payload["system_years"]
            assert cell.simulated in {"Y", "N", "not_printed"}
            assert (cell.simulated == "not_printed") == (cell.row_kind == "aggregate")
            assert cell.components_simulated in {"", "Y", "N"}
            assert builder._PRINTED.fullmatch(cell.euromod_printed)
            assert not cell.external_printed or builder._PRINTED.fullmatch(
                cell.external_printed
            )
            amount = cell.table in {"A3.2", "A3.4", "A3.6"}
            assert cell.unit == (MILLION_CURRENCY if amount else "thousand persons")


@pytest.mark.parametrize(
    "token",
    ["77,531", "0", "-1.5", "1,234,567.89", "100000"],
)
def test_printed_token_is_a_plain_number(token: str) -> None:
    assert builder._PRINTED.fullmatch(token)
    # The whole token, in ASCII digits, and nothing around it.
    for other in (token + "\n", "\n" + token, token + " ", token.replace("1", "１") + "２"):
        assert not builder._PRINTED.fullmatch(other)


@pytest.mark.parametrize(
    ("printed", "refused"),
    [("77,531", False), ("77,531\n", True), ("７７", True)],
)
def test_extract_refuses_a_token_that_is_not_a_plain_number(
    monkeypatch: pytest.MonkeyPatch, printed: str, refused: bool
) -> None:
    # One parsed row per table: EUROMOD's four years, then the other blocks.
    row = SimpleNamespace(
        idx=0,
        label="Income tax (tin_s)",
        flag="Y",
        kind="component",
        group="",
        raw=[printed] * 4 + ["74,000"] * 16,
        page=10,
    )
    tables = {
        number: {"years": SYSTEM_YEARS, "series": [], "rows": [row]}
        for number in builder.TABLES
    }
    monkeypatch.setattr(
        builder.annex, "parse_text", lambda text, wanted: (tables, [], [], [])
    )
    if refused:
        with pytest.raises(ValueError, match="unexpected token"):
            builder.extract_cells("FR", "", SYSTEM_YEARS)
    else:
        cells = builder.extract_cells("FR", "", SYSTEM_YEARS)
        assert {cell.euromod_printed for cell in cells} == {printed}


def test_every_mapping_candidate_names_an_extracted_amount_row() -> None:
    payload = mappings()
    assert Decimal(payload["tolerance"]) == TOLERANCE
    for code, candidates in payload["countries"].items():
        cells = read_cells(builder.CELLS_DIR / f"{code.lower()}.csv")
        rows = {(cell.table, cell.table_row): cell for cell in cells}
        seen = set()
        for candidate in candidates:
            key = (candidate["table"], candidate["row"])
            assert key not in seen
            seen.add(key)
            assert candidate["table"] in {"A3.4", "A3.6"}
            assert rows[key].variable == candidate["variable"]
            assert candidate["benchmarks"]
            assert set(candidate["benchmarks"]) <= set(payload["benchmarks"])
            assert set(candidate) <= {
                "table",
                "row",
                "variable",
                "benchmarks",
                "external_source_repeats",
            }


def test_tags_list_exactly_the_mapping_candidates() -> None:
    mapping_payload = mappings()
    tag_payload = tags()
    assert sorted(tag_payload["countries"]) == sorted(mapping_payload["countries"])
    counts: Counter = Counter()
    for code, candidates in mapping_payload["countries"].items():
        comparisons = builder.country_tags(code, tag_payload, candidates)
        assert set(comparisons) == {
            (candidate["table"], candidate["row"], candidate["variable"])
            for candidate in candidates
        }
        for comparison in comparisons.values():
            counts.update(comparison["gap_tags"] or ["<none stated>"])
            # No Source or Comments cell in these six reports states that the
            # External is survey-based or covers more than private households.
            assert comparison["external_survey_based_stated"] is False
            assert (
                comparison["external_scope_beyond_private_households_stated"]
                is False
            )
    # For 38 candidates the report's cells, and any prose sentence recorded
    # for the row, state no gap type: their list is empty.
    assert counts == {
        "<none stated>": 38,
        "unsourced_external": 10,
        "definitional": 7,
        "coverage": 3,
    }


# The Belgian report's own words on its income-support comparison (section
# 4.1.2, footnote 35; printed page 105), checked with grep -F on the report
# text with its lines joined.
BE_INCOME_SUPPORT_PROSE = {
    "pdf_page": 107,
    "text": (
        "Therefore, the validation is carried out using the amounts and "
        "beneficiaries of regular income support only."
    ),
}


def test_a_prose_tag_carries_the_reports_sentence_and_page() -> None:
    mapping_payload = mappings()
    tag_payload = tags()
    prose = {}
    for code, candidates in mapping_payload["countries"].items():
        for key, comparison in builder.country_tags(
            code, tag_payload, candidates
        ).items():
            if "prose" in comparison["tag_evidence"]:
                prose[(code, *key)] = comparison
    # Only Belgium's income support rests a tag on the report's prose.
    (bsa,) = prose.values()
    assert list(prose) == [("BE", "A3.6", 9, "bsa_s")]
    assert bsa["gap_tags"] == ["definitional"]
    assert bsa["tag_evidence"]["prose"] == BE_INCOME_SUPPORT_PROSE
    # Its Source and Comments cells stay as the report prints them.
    assert bsa["tag_evidence"]["pdf_page"] == 149
    assert bsa["tag_evidence"]["source"] == "NBB (amounts)/POD MI (recipients)"
    assert bsa["tag_evidence"]["comments"] == "<2018 = 2018; >2022 = 2022"


def test_tag_notes_carry_the_taggers_reading_of_the_cells() -> None:
    mapping_payload = mappings()
    tag_payload = tags()
    notes = {}
    for code, candidates in mapping_payload["countries"].items():
        for key, comparison in builder.country_tags(
            code, tag_payload, candidates
        ).items():
            if "note" in comparison["tag_evidence"]:
                notes[(code, key[2])] = comparison["tag_evidence"]["note"]
    payer = "The comment is about payer numbers, not amounts."
    assert notes == {
        ("BE", "bsa_s"): (
            "The comment is a rule for carrying values across years, not a scope."
        ),
        ("ES", "tin_s"): (
            '"cuota liquida" names the measure; the cells state no contrast.'
        ),
        ("IE", "tscee00_s"): payer,
        ("IE", "tscse00_s"): payer,
        ("IE", "tscer_s"): payer,
        ("LT", "bsa00_s"): (
            "Read literally, the Source names a different benefit: it repeats "
            "the housing-allowance row's Source."
        ),
        ("NL", "bsa00_s"): "The comment is about recipient numbers, not amounts.",
    }


def test_mappings_keep_the_cross_country_decisions() -> None:
    payload = mappings()["countries"]
    be = {(candidate["table"], candidate["row"]): candidate for candidate in payload["BE"]}
    # poa (row 1) shares il_ext_poapsu's anchor fact and psu (row 2) its
    # survivors' fact, so neither is a separate candidate.
    assert ("A3.6", 1) not in be
    assert ("A3.6", 2) not in be
    assert be[("A3.6", 48)]["benchmarks"] == ["old_age_pension", "survivors_pension"]
    # LT bsa00_s prints the housing-allowance row's Source; it is the only
    # candidate marked so.
    lt = {(candidate["table"], candidate["row"]): candidate for candidate in payload["LT"]}
    assert lt[("A3.6", 10)]["external_source_repeats"] == "bho"
    marked = [
        (code, candidate["variable"])
        for code, candidates in payload.items()
        for candidate in candidates
        if "external_source_repeats" in candidate
    ]
    assert marked == [("LT", "bsa00_s")]


# --- gate and row construction on synthetic inputs ---------------------------

RID = "eurostat.{dataset}.cy{year}.fixture.{geo}.{code}_{geo}.value"


def fact(dataset: str, dimension: str, code: str, year: int, value: int, **kw) -> FactContract:
    geo = kw.get("geo", "FR")
    record_id = RID.format(dataset=dataset, year=year, geo=geo.lower(), code=code.lower())
    return FactContract(
        fact_key=f"fact:{record_id}",
        source="eurostat",
        jurisdiction=geo,
        period=TypedPeriod(kind="calendar_year", value=str(year)),
        geography_level="country",
        geography_id=geo,
        entity="government",
        measure=f"eurostat.{dataset}.value",
        unit=kw.get("unit", "eur"),
        value=Decimal(value),
        dimensions={"geo": geo, dimension: code, "time": year},
        universe_constraints=(),
        provenance_class=kw.get("provenance_class", "administrative"),
        lineage={"source_record_id": record_id},
    )


def cell(table: str, row: int, variable: str, year: int, euromod: str, external: str, **kw) -> Cell:
    return Cell(
        table=table,
        table_row=row,
        variable=variable,
        row_label=f"{variable} label ({variable})",
        row_kind=kw.get("row_kind", "component"),
        simulated=kw.get("simulated", "Y"),
        components_simulated=kw.get("components_simulated", ""),
        year=year,
        euromod_printed=euromod,
        external_printed=external,
        unit=MILLION_CURRENCY,
        pdf_page=kw.get("page", 140),
    )


FIXTURE_MAPPINGS = {
    "tolerance": "0.10",
    "benchmarks": {
        "income_tax": {"dataset": "gov_10a_taxag", "dimension": "na_item", "code": "D51A_C1", "label": "Income tax"},
        "employee_sic": {"dataset": "gov_10a_taxag", "dimension": "na_item", "code": "D613CE", "label": "Employee SIC"},
        "employer_sic": {"dataset": "gov_10a_taxag", "dimension": "na_item", "code": "D611C", "label": "Employer SIC"},
        "old_age": {"dataset": "spr_exp_fol", "dimension": "spdep", "code": "CASH_P_OLD_PEN", "label": "Old age"},
        "survivors": {"dataset": "spr_exp_fsu", "dimension": "spdep", "code": "CASH_P_SRV_PEN", "label": "Survivors"},
        "income_support": {"dataset": "spr_exp_fex", "dimension": "spdep", "code": "CASH_P_INC", "label": "Income support"},
    },
    "countries": {
        "FR": [
            {"table": "A3.4", "row": 1, "variable": "tin_s", "benchmarks": ["income_tax"]},
            {"table": "A3.4", "row": 10, "variable": "ils_sicee", "benchmarks": ["employee_sic"]},
            {"table": "A3.4", "row": 20, "variable": "ils_sicer", "benchmarks": ["employer_sic"]},
            {"table": "A3.6", "row": 48, "variable": "il_ext_poapsu", "benchmarks": ["old_age", "survivors"]},
            # Its printed Source is another row's.
            {"table": "A3.6", "row": 10, "variable": "bsa00_s", "benchmarks": ["income_support"], "external_source_repeats": "bho"},
        ]
    },
}
FIXTURE_REPORTS = {
    "euromod_version": "EUROMOD J2.0+",
    "system_years": [2022, 2023, 2024, 2025],
    "input_basis": INPUT_BASIS,
    "credit": (
        "{euromod_version} figures published by the JRC and the "
        "{national_team} EUROMOD national team in EUROMOD Country Report – "
        "{name} {system_years}. CC BY 4.0. Reproduced from the report; we did "
        "not run EUROMOD."
    ),
    "acknowledgement": (
        "EUROMOD figures from the published reports ({euromod_version}, "
        "{system_years}); we did not run EUROMOD."
    ),
    "countries": {
        "FR": {
            "name": "France",
            "national_team": "French",
            "report_url": "https://example.test/Y16_CR_FR.pdf",
            "report_sha256": "a" * 64,
            "population_year": 2024,
            "input_dataset": "EU-SILC 2024 (FR_2024_c1)",
            "input_period": "EU-SILC 2024 (FR_2024_c1), income reference year 2023",
            "silc_income_years_by_system_year": {
                2022: [2023],
                2023: [2023],
                2024: [2023],
                2025: [2023],
            },
        }
    },
}


def tag(table: str, row: int, variable: str, gap_tags: list[str], source: str, comments: str = "-") -> dict:
    return {
        "table": table,
        "row": row,
        "variable": variable,
        "gap_tags": gap_tags,
        "pdf_page": 170,
        "source": source,
        "comments": comments,
        "external_survey_based_stated": False,
        "external_scope_beyond_private_households_stated": False,
    }


FIXTURE_TAGS = [
    # A sourced External whose cells state no gap type.
    {**tag("A3.4", 1, "tin_s", [], "Tax authority"), "note": "No scope stated."},
    tag("A3.4", 10, "ils_sicee", ["unsourced_external"], "", ""),
    tag("A3.4", 20, "ils_sicer", ["unsourced_external"], "", ""),
    tag("A3.6", 48, "il_ext_poapsu", ["definitional"], "NBB", "old age + survivors"),
    tag("A3.6", 10, "bsa00_s", ["definitional"], "Heating and water supply costs"),
]


def fixture_tags(candidates: list[dict]) -> dict:
    """tags.yaml for exactly these FR candidates."""

    keys = {(row["table"], row["row"], row["variable"]) for row in candidates}
    return {
        "countries": {
            "FR": [
                entry
                for entry in FIXTURE_TAGS
                if (entry["table"], entry["row"], entry["variable"]) in keys
            ]
        }
    }


def expected_comparison(entry: dict) -> dict:
    evidence = {
        "pdf_page": entry["pdf_page"],
        "source": entry["source"],
        "comments": entry["comments"],
    }
    if "note" in entry:
        evidence["note"] = entry["note"]
    return {
        "gap_tags": entry["gap_tags"],
        "tag_evidence": evidence,
        "external_survey_based_stated": entry["external_survey_based_stated"],
        "external_scope_beyond_private_households_stated": entry[
            "external_scope_beyond_private_households_stated"
        ],
    }


def fixture_inputs():
    cells = [
        # In tolerance (1,050 / 1,000), outside it (1,200 / 1,000), no External.
        cell("A3.4", 1, "tin_s", 2023, "1,100", "1,000"),
        cell("A3.4", 1, "tin_s", 2024, "1,100", "1,000"),
        cell("A3.4", 1, "tin_s", 2025, "1,100", ""),
        # Income-list totals: components all Y, and one component N.
        cell("A3.4", 10, "ils_sicee", 2023, "500.5", "480", simulated="not_printed", row_kind="aggregate", components_simulated="Y"),
        cell("A3.4", 20, "ils_sicer", 2023, "900", "880", simulated="not_printed", row_kind="aggregate", components_simulated="N"),
        # Composite benchmark, input-carried; 2024 has no survivors fact.
        cell("A3.6", 48, "il_ext_poapsu", 2023, "700", "640", simulated="N"),
        cell("A3.6", 48, "il_ext_poapsu", 2024, "710", "650", simulated="N"),
        # Within tolerance (92 / 90), but its Source is another row's.
        cell("A3.6", 10, "bsa00_s", 2023, "95", "90"),
        # The row whose Source bsa00_s repeats; not a candidate.
        cell("A3.6", 9, "bho", 2023, "40", ""),
    ]
    facts = [
        fact("gov_10a_taxag", "na_item", "D51A_C1", 2023, 1_050_000_000),
        fact("gov_10a_taxag", "na_item", "D51A_C1", 2024, 1_200_000_000),
        fact("gov_10a_taxag", "na_item", "D51A_C1", 2025, 1_250_000_000),
        fact("gov_10a_taxag", "na_item", "D613CE", 2023, 470_000_000),
        fact("gov_10a_taxag", "na_item", "D611C", 2023, 870_000_000),
        fact("spr_exp_fol", "spdep", "CASH_P_OLD_PEN", 2023, 560_000_000),
        fact("spr_exp_fsu", "spdep", "CASH_P_SRV_PEN", 2023, 80_000_000),
        fact("spr_exp_fol", "spdep", "CASH_P_OLD_PEN", 2024, 570_000_000),
        fact("spr_exp_fex", "spdep", "CASH_P_INC", 2023, 92_000_000),
        # A non-Eurostat fact with matching dimensions is never a benchmark.
        FactContract(
            fact_key="fact:other",
            source="statbel",
            jurisdiction="FR",
            period=TypedPeriod(kind="calendar_year", value="2024"),
            geography_level="country",
            geography_id="FR",
            entity="government",
            measure="statbel.value",
            unit="eur",
            value=Decimal(80_000_000),
            dimensions={"geo": "FR", "spdep": "CASH_P_SRV_PEN"},
            universe_constraints=(),
            provenance_class="administrative",
            lineage={"source_record_id": "statbel.spr_exp_fsu.fixture"},
        ),
    ]
    return cells, facts


def build_fixture():
    cells, facts = fixture_inputs()
    checkpoint, gate = build_country(
        "FR",
        FIXTURE_REPORTS,
        FIXTURE_MAPPINGS,
        cells,
        index_facts(facts),
        snapshot_id="chronicle-fixture",
        inputs={"cells_csv_sha256": "b" * 64},
        tags=fixture_tags(FIXTURE_MAPPINGS["countries"]["FR"]),
    )
    return checkpoint, gate, facts


def test_gate_compares_only_cells_whose_benchmark_matches_the_report_external() -> None:
    _checkpoint, gate, _facts = build_fixture()
    status = {(row["variable"], row["year"]): row["status"] for row in gate}
    assert status == {
        ("tin_s", 2023): COMPARED,
        ("tin_s", 2024): CONCEPT_GAP,
        ("tin_s", 2025): NO_EXTERNAL,
        ("ils_sicee", 2023): COMPARED,
        ("ils_sicer", 2023): UNVERIFIED_TOTAL,
        ("il_ext_poapsu", 2023): COMPARED,
        ("il_ext_poapsu", 2024): NO_BENCHMARK,
        ("bsa00_s", 2023): EXTERNAL_SOURCE_MISMATCH,
    }
    for row in gate:
        if row["status"] == COMPARED:
            ratio = Decimal(row["benchmark_over_external"])
            assert abs(ratio - 1) <= TOLERANCE
    assert list(gate[0]) == list(builder.GATE_COLUMNS)


def test_every_candidate_cell_carries_its_tags() -> None:
    checkpoint, gate, _facts = build_fixture()
    entries = {
        (entry["table"], entry["row"], entry["variable"]): entry
        for entry in FIXTURE_TAGS
    }
    for row in gate:
        entry = entries[(row["table"], row["table_row"], row["variable"])]
        assert row["gap_tags"] == " ".join(entry["gap_tags"])
        assert row["external_survey_based_stated"] == "false"
        assert row["external_scope_beyond_private_households_stated"] == "false"
        # Every gate row states the input basis, its system year and the SILC
        # income year from reports.yaml.
        assert row["input_basis"] == INPUT_BASIS
        assert row["system_year"] == row["year"]
        assert row["silc_income_year"] == "2023"
        # No fixture tag rests on prose.
        assert row["tag_prose_pdf_page"] == ""
        assert row["tag_prose_text"] == ""
    tin = next(row for row in gate if row["variable"] == "tin_s")
    assert tin["gap_tags"] == ""
    # The estimate basis marks carried rows (report flag N), and stays empty
    # for a total whose components are not all flagged Y.
    basis = {(row["variable"], row["year"]): row["estimate_basis"] for row in gate}
    assert basis[("tin_s", 2023)] == "engine_simulated"
    assert basis[("ils_sicee", 2023)] == "engine_simulated"
    assert basis[("ils_sicer", 2023)] == ""
    assert basis[("il_ext_poapsu", 2023)] == "input_carried"
    assert basis[("il_ext_poapsu", 2024)] == "input_carried"
    for row in checkpoint["rows"]:
        source = row["estimate_source"]
        entry = entries[(source["table"], source["table_row"], source["variable"])]
        assert row["comparison"] == expected_comparison(entry)


def test_a_prose_tag_reaches_the_gate_report_and_the_compared_rows() -> None:
    cells, facts = fixture_inputs()
    candidates = FIXTURE_MAPPINGS["countries"]["FR"][:1]
    mapping = {**FIXTURE_MAPPINGS, "countries": {"FR": candidates}}
    tag_payload = fixture_tags(candidates)
    prose = {"pdf_page": 107, "text": "The validation counts regular payments only."}
    tag_payload["countries"]["FR"] = [
        {
            **tag_payload["countries"]["FR"][0],
            "gap_tags": ["definitional"],
            "prose": prose,
        }
    ]
    checkpoint, gate = build_country(
        "FR",
        FIXTURE_REPORTS,
        mapping,
        cells,
        index_facts(facts),
        snapshot_id="s",
        inputs={},
        tags=tag_payload,
    )
    assert {row["year"] for row in gate} == {2023, 2024, 2025}
    for row in gate:
        assert row["gap_tags"] == "definitional"
        assert row["tag_prose_pdf_page"] == 107
        assert row["tag_prose_text"] == prose["text"]
    (row,) = checkpoint["rows"]
    assert row["comparison"]["gap_tags"] == ["definitional"]
    assert row["comparison"]["tag_evidence"]["prose"] == prose
    # The Source and Comments cells stay beside it.
    assert row["comparison"]["tag_evidence"]["source"] == "Tax authority"


@pytest.mark.parametrize(
    ("prose", "match"),
    [
        ({"pdf_page": 107}, "missing=\\['text'\\]"),
        ({"pdf_page": "107", "text": "Only regular payments."}, "pdf_page"),
        ({"pdf_page": 107, "text": "Only regular\npayments."}, "one line"),
    ],
)
def test_a_prose_tag_needs_the_exact_sentence_and_its_pdf_page(
    prose: dict, match: str
) -> None:
    candidates = FIXTURE_MAPPINGS["countries"]["FR"][:1]
    tag_payload = fixture_tags(candidates)
    tag_payload["countries"]["FR"] = [
        {**tag_payload["countries"]["FR"][0], "prose": prose}
    ]
    with pytest.raises(ValueError, match=match):
        builder.country_tags("FR", tag_payload, candidates)


def test_checkpoint_labels_its_input_basis_and_credits_the_jrc() -> None:
    checkpoint, _gate, _facts = build_fixture()
    presentation = checkpoint["presentation"]
    assert presentation["kind"] == "published_totals"
    assert list(presentation) == [
        "kind",
        "input_basis",
        "system_year",
        "input_period",
        "silc_income_year",
        "credit",
        "acknowledgement",
    ]
    assert presentation["input_basis"] == INPUT_BASIS
    assert presentation["silc_income_year"] == "2023"
    assert presentation["credit"] == (
        "EUROMOD J2.0+ figures published by the JRC and the French EUROMOD "
        "national team in EUROMOD Country Report – France 2022–2025. CC BY "
        "4.0. Reproduced from the report; we did not run EUROMOD."
    )
    assert presentation["acknowledgement"] == (
        "EUROMOD figures from the published reports (EUROMOD J2.0+, "
        "2022–2025); we did not run EUROMOD."
    )
    provenance = checkpoint["provenance"]
    assert provenance.startswith(INPUT_BASIS + " ")
    # Tables come from the compared rows; il_ext_poapsu is flagged N.
    assert "Annex 3, tables A3.4 and A3.6;" in provenance
    assert "Simulated = N are carried from that uprated input" in provenance
    assert provenance.endswith(
        "Each total is compared with the Eurostat administrative total for "
        "the same concept and year."
    )


def test_provenance_names_only_the_tables_its_rows_use() -> None:
    cells, facts = fixture_inputs()
    candidates = FIXTURE_MAPPINGS["countries"]["FR"][:1]
    mapping = {**FIXTURE_MAPPINGS, "countries": {"FR": candidates}}
    checkpoint, _gate = build_country(
        "FR",
        FIXTURE_REPORTS,
        mapping,
        cells,
        index_facts(facts),
        snapshot_id="s",
        inputs={},
        tags=fixture_tags(candidates),
    )
    assert "Annex 3, table A3.4;" in checkpoint["provenance"]
    assert "Simulated = N" not in checkpoint["provenance"]


def test_tags_must_list_exactly_the_mapping_candidates() -> None:
    cells, facts = fixture_inputs()
    candidates = FIXTURE_MAPPINGS["countries"]["FR"]
    with pytest.raises(ValueError, match="list different candidates"):
        build_country(
            "FR",
            FIXTURE_REPORTS,
            FIXTURE_MAPPINGS,
            cells,
            index_facts(facts),
            snapshot_id="s",
            inputs={},
            tags=fixture_tags(candidates[:-1]),
        )


@pytest.mark.parametrize(
    ("override", "match"),
    [
        ({"gap_tags": ["scope"]}, "unknown tags"),
        ({"gap_tags": ["unclassified"]}, "unknown tags"),
        ({"source": "-"}, "unsourced_external"),
        ({"external_survey_based_stated": "no"}, "true or false"),
        ({"note": "two\nlines"}, "non-empty single line"),
        ({"reading": "free text"}, "do not match the contract"),
        ({"external_survey_based": False}, "unknown=\\['external_survey_based'\\]"),
    ],
)
def test_tags_must_pass_the_comparison_contract(override: dict, match: str) -> None:
    cells, facts = fixture_inputs()
    candidates = FIXTURE_MAPPINGS["countries"]["FR"][:1]
    mapping = {**FIXTURE_MAPPINGS, "countries": {"FR": candidates}}
    tag_payload = fixture_tags(candidates)
    tag_payload["countries"]["FR"] = [{**tag_payload["countries"]["FR"][0], **override}]
    with pytest.raises(ValueError, match=match):
        build_country(
            "FR",
            FIXTURE_REPORTS,
            mapping,
            cells,
            index_facts(facts),
            snapshot_id="s",
            inputs={},
            tags=tag_payload,
        )


@pytest.mark.parametrize("field", ["comments", "gap_tags", "pdf_page", "variable"])
def test_a_tag_entry_missing_a_field_names_the_contract(field: str) -> None:
    candidates = FIXTURE_MAPPINGS["countries"]["FR"][:1]
    tag_payload = fixture_tags(candidates)
    # A copy: fixture_tags returns the shared FIXTURE_TAGS entries.
    entry = dict(tag_payload["countries"]["FR"][0])
    del entry[field]
    tag_payload["countries"]["FR"] = [entry]
    with pytest.raises(
        ValueError, match=f"do not match the contract; missing=\\['{field}'\\]"
    ):
        builder.country_tags("FR", tag_payload, candidates)


def test_external_source_repeats_must_name_an_extracted_row() -> None:
    cells, facts = fixture_inputs()
    candidates = [
        {**candidate, "external_source_repeats": "bhoo"}
        if candidate["variable"] == "bsa00_s"
        else candidate
        for candidate in FIXTURE_MAPPINGS["countries"]["FR"]
    ]
    mapping = {**FIXTURE_MAPPINGS, "countries": {"FR": candidates}}
    with pytest.raises(ValueError, match="'bhoo', which no extracted FR cell has"):
        build_country(
            "FR",
            FIXTURE_REPORTS,
            mapping,
            cells,
            index_facts(facts),
            snapshot_id="s",
            inputs={},
            tags=fixture_tags(candidates),
        )


SYSTEM_YEARS = [2022, 2023, 2024, 2025]


def by_system_year(*years: object) -> dict[int, object]:
    return dict(zip(SYSTEM_YEARS, years))


@pytest.mark.parametrize(
    ("by_year", "match"),
    [
        (None, "must list exactly the system years"),
        ([2023], "must list exactly the system years"),
        ({2023: [2023], 2024: [2023], 2025: [2023]}, "must list exactly the system years"),
        (
            {2023: [2023], 2022: [2023], 2024: [2023], 2025: [2023]},
            "must list exactly the system years",
        ),
        (
            {2021: [2023], 2022: [2023], 2023: [2023], 2024: [2023], 2025: [2023]},
            "must list exactly the system years",
        ),
        (by_system_year(2023, [2023], [2023], [2023]), "sorted list of distinct years"),
        (by_system_year([2023, 2022], [2023], [2023], [2023]), "sorted list of distinct"),
        (by_system_year([2023, 2023], [2023], [2023], [2023]), "sorted list of distinct"),
        (by_system_year(["2023"], [2023], [2023], [2023]), "sorted list of distinct"),
        (by_system_year([True], [2023], [2023], [2023]), "sorted list of distinct"),
        (by_system_year([], [], [], []), "states no income year for any system year"),
        (by_system_year([2021], [2021], [2021], [2021]), "not exactly the income reference"),
        # The EU-SILC wave year named in the input period is not its income
        # year, and part of a year matches nothing.
        (by_system_year([2024], [2024], [2024], [2024]), "not exactly the income reference"),
        (by_system_year([202], [2023], [2023], [2023]), "not exactly the income reference"),
        (by_system_year([2022], [2023], [2023], [2023]), "not exactly the income reference"),
        (
            by_system_year([2023], [2023, 2024], [2023], [2023]),
            "not exactly the income reference",
        ),
    ],
)
def test_silc_income_years_must_be_exactly_the_stated_income_years(
    by_year: object, match: str
) -> None:
    # The input period reads "EU-SILC 2024 (FR_2024_c1), income reference
    # year 2023".
    report = dict(FIXTURE_REPORTS["countries"]["FR"])
    if by_year is None:
        del report["silc_income_years_by_system_year"]
    else:
        report["silc_income_years_by_system_year"] = by_year
    with pytest.raises(ValueError, match=match):
        builder.silc_income_years_by_system_year("FR", report, SYSTEM_YEARS)


@pytest.mark.parametrize(
    ("by_year", "label", "values"),
    [
        (
            by_system_year([2023], [2023], [2023], [2023]),
            "2023",
            ["2023", "2023", "2023", "2023"],
        ),
        (
            by_system_year([2022, 2023], [2022, 2023], [2022, 2023], [2022, 2023]),
            "2022 or 2023",
            ["2022 or 2023"] * 4,
        ),
        (
            by_system_year([2021], [2023], [2023], [2023]),
            "2021 (2022 system); 2023 (2023–2025 systems)",
            ["2021", "2023", "2023", "2023"],
        ),
        (
            by_system_year([], [2023], [2023], [2023]),
            "not stated in the report (2022 system); 2023 (2023–2025 systems)",
            ["not stated in the report", "2023", "2023", "2023"],
        ),
        (
            by_system_year([2021], [2021], [2023], []),
            "2021 (2022–2023 systems); 2023 (2024 system); not stated in the "
            "report (2025 system)",
            ["2021", "2021", "2023", "not stated in the report"],
        ),
    ],
)
def test_each_system_year_states_its_own_silc_income_year(
    by_year: dict, label: str, values: list[str]
) -> None:
    # The source label names each run of system years; every figure (gate
    # row and bundle cell) states its own system year's value.
    assert builder.silc_income_year_label(by_year) == label
    assert [builder.silc_income_year_value(years) for years in by_year.values()] == values
    assert [
        silc_income_year_for_system_year(label, year) for year in SYSTEM_YEARS
    ] == values


def test_a_report_that_runs_its_2022_system_on_an_earlier_wave_labels_each_row() -> None:
    # The Lithuanian report runs its 2022 system on EU-SILC 2022 (income year
    # 2021) and its later systems on EU-SILC 2024 (income year 2023).
    reports_payload = json.loads(json.dumps(FIXTURE_REPORTS))
    report = reports_payload["countries"]["FR"]
    report["input_period"] = (
        "EU-SILC 2022, income reference year 2021, for the 2022 system, and "
        "EU-SILC 2024 (FR_2024_c1), income reference year 2023, for the "
        "2023–2025 systems"
    )
    report["silc_income_years_by_system_year"] = {
        2022: [2021],
        2023: [2023],
        2024: [2023],
        2025: [2023],
    }
    cells, facts = fixture_inputs()
    cells = [
        *cells,
        cell("A3.4", 1, "tin_s", 2022, "1,000", "1,000"),
    ]
    facts = [*facts, fact("gov_10a_taxag", "na_item", "D51A_C1", 2022, 1_010_000_000)]
    checkpoint, gate = build_country(
        "FR",
        reports_payload,
        FIXTURE_MAPPINGS,
        cells,
        index_facts(facts),
        snapshot_id="chronicle-fixture",
        inputs={"cells_csv_sha256": "b" * 64},
        tags=fixture_tags(FIXTURE_MAPPINGS["countries"]["FR"]),
    )
    years = {(row["variable"], row["year"]): row["silc_income_year"] for row in gate}
    assert years[("tin_s", 2022)] == "2021"
    assert years[("tin_s", 2023)] == "2023"
    assert years[("tin_s", 2025)] == "2023"
    assert {
        value for (variable, year), value in years.items() if year != 2022
    } == {"2023"}
    label = checkpoint["presentation"]["silc_income_year"]
    assert label == "2021 (2022 system); 2023 (2023–2025 systems)"
    rows = {row["row_key"]: row for row in checkpoint["rows"]}
    assert "a3_4_r01_tin_s_2022" in rows
    for row in checkpoint["rows"]:
        assert silc_income_year_for_system_year(label, row["period"]) == (
            "2021" if row["period"] == 2022 else "2023"
        )


@pytest.mark.parametrize(
    ("input_period", "years"),
    [
        ("EU-SILC 2024 (BE_2024_c1), income reference year 2023", [2023]),
        (
            "EU-SILC 2024 (IE_2024_b1), income reference period the previous "
            "calendar year (2023)",
            [2023],
        ),
        (
            "EU-SILC 2023 (ES_2023_b1, income reference year 2022) and EU-SILC "
            "2024 (ES_2024_b1, income reference year 2023); the report lists "
            "both, so the population year shown is the later one, 2024",
            [2022, 2023],
        ),
    ],
)
def test_stated_income_reference_years_skip_wave_and_population_years(
    input_period: str, years: list[int]
) -> None:
    assert builder.stated_income_reference_years(input_period) == years
    report = {
        "input_period": input_period,
        "silc_income_years_by_system_year": by_system_year(years, years, years, years),
    }
    assert builder.silc_income_years_by_system_year(
        "XX", report, SYSTEM_YEARS
    ) == by_system_year(years, years, years, years)


@pytest.mark.parametrize(
    ("input_period", "years"),
    [
        # A wave year near the words is not the income year they state.
        ("EU-SILC 2024 (X), income reference year not printed (EU-SILC 2024)", []),
        ("EU-SILC 2024 (X), income reference year: EU-SILC 2024", []),
        ("income reference period not printed (EU-SILC 2024)", []),
        # Only the two wordings the reports' texts use, with the year directly
        # after them, in four ASCII digits.
        ("income reference period 2023", []),
        ("income reference year (2023)", []),
        ("income reference period the previous calendar year 2023", []),
        ("income reference year 20231", []),
        ("income reference year 202", []),
        ("income reference year ２０２３", []),
        ("no-income reference yearly 2023", []),
        # Two years after the words are not read as the first of them.
        ("income reference year 2022 or 2023", []),
        ("income reference year 2022 and 2023", []),
        ("income reference year 2022–2023", []),
        ("income reference year 2022/23", []),
        ("income reference year 2022, 2023", []),
        # The words may wrap over a line; each statement counts on its own.
        (
            "EU-SILC 2022, income reference\n  year 2021, for the 2022 system, and "
            "EU-SILC 2024, income reference year 2023, for the 2023–2025 systems",
            [2021, 2023],
        ),
    ],
)
def test_only_a_year_directly_after_the_words_is_an_income_reference_year(
    input_period: str, years: list[int]
) -> None:
    assert builder.stated_income_reference_years(input_period) == years
    # The probe the pattern read as 2024: no wave year is accepted for it.
    report = {
        "input_period": input_period,
        "silc_income_years_by_system_year": by_system_year([2024], [2024], [2024], [2024]),
    }
    with pytest.raises(ValueError, match="not exactly the income reference"):
        builder.silc_income_years_by_system_year("XX", report, SYSTEM_YEARS)


def test_reports_record_the_income_reference_years_each_report_states() -> None:
    # Each report's database table, "Income reference period": Table 3.1
    # (Lithuania: Table 3.2; Ireland: Table 24, "Previous calendar year" for
    # its 2024 collection). Spain lists two inputs: Table 3.1 gives 2022 for
    # ES_2023_b1 and its text 2023 for ES_2024_b1, and it does not say which
    # feeds which system. Three reports say in plain words that the 2022
    # system runs on an earlier input: France ("2023 dataset for the 2022
    # policy system", whose income year it does not state plainly), Ireland
    # (Annex 4, "Dataset For 2022 Simulations": IE_2023_b1, "SILC 2023 –
    # Income year 2022") and Lithuania ("for the 2022 policy year, we use
    # EU-SILC 2022 data (2021 income year)"). The Belgian and Dutch reports do
    # not say what the Annex 3 figures of their 2022 system rest on: a
    # sentence about the extended consumption-tax database does not count as
    # saying so, for either (reports.yaml quotes both).
    payload = reports()
    assert payload["system_years"] == SYSTEM_YEARS
    later = [[2023], [2023], [2023]]
    assert {
        code: builder.silc_income_years_by_system_year(code, report, SYSTEM_YEARS)
        for code, report in payload["countries"].items()
    } == {
        "BE": by_system_year([], *later),
        "ES": by_system_year(*[[2022, 2023]] * 4),
        "FR": by_system_year([], *later),
        "IE": by_system_year([2022], *later),
        "LT": by_system_year([2021], *later),
        "NL": by_system_year([], *later),
    }


def test_input_dataset_never_names_one_input_for_every_system_year() -> None:
    # Where system years rest on different inputs, or the report states none
    # for one of them, input_dataset (the checkpoint's dataset and provenance,
    # shown on every figure) names each run of system years, so a figure's
    # dataset never contradicts its SILC income year; and input_period says
    # whose year the population year is.
    payload = reports()
    runs = {}
    for code, report in payload["countries"].items():
        by_year = builder.silc_income_years_by_system_year(code, report, SYSTEM_YEARS)
        label = builder.silc_income_year_label(by_year)
        dataset = " ".join(report["input_dataset"].split())
        input_period = " ".join(report["input_period"].split())
        runs[code] = re.findall(r"\((\d{4}(?:–\d{4})? systems?)\)", label)
        for run in runs[code]:
            assert f"for the {run}" in dataset, (code, run)
            assert run in input_period, (code, run)
        if len(runs[code]) > 1 or any(len(years) > 1 for years in by_year.values()):
            assert "the population year shown is the" in input_period, code
        # The report names no input for these systems, and the dataset says so.
        assert (
            "an input the report does not state for the 2022 system" in dataset
        ) == (code in {"BE", "NL"})
        assert (
            "does not state which EU-SILC input the Annex 3 figures of its 2022 "
            "system rest on" in input_period
        ) == (code in {"BE", "NL"})
    assert runs == {
        "BE": ["2022 system", "2023–2025 systems"],
        "ES": [],
        "FR": ["2022 system", "2023–2025 systems"],
        "IE": ["2022 system", "2023–2025 systems"],
        "LT": ["2022 system", "2023–2025 systems"],
        "NL": ["2022 system", "2023–2025 systems"],
    }


def test_the_input_period_states_what_the_reports_say_of_their_income_year() -> None:
    # Ireland: its tables give the previous calendar year, its text the 12
    # months before the interview. France: section 3.5 prints income years for
    # a list of datasets, so the text says "state plainly", never "print".
    texts = {
        code: " ".join(report["input_period"].split())
        for code, report in reports()["countries"].items()
    }
    assert (
        "as the report's Tables 24 and 27 and its Annex 4 print them" in texts["IE"]
    )
    assert (
        "income information relates to the 12 months prior to the interview"
        in texts["IE"]
    )
    assert "whose income year the report does not state plainly" in texts["FR"]
    assert not any("does not print" in text for text in texts.values())


def test_acknowledgement_speaks_only_of_the_reproduced_figures() -> None:
    # The Belgium page also shows Microcosm-BE x EUROMOD, a source we produced
    # by running EUROMOD, so the page-level acknowledgement must not say we
    # never ran it.
    payload = reports()
    text = builder._report_text(payload, payload["countries"]["BE"], "acknowledgement")
    assert text.startswith(
        "The EUROMOD-on-EU-SILC figures here are reproduced from the published "
        "EUROMOD Country Reports (EUROMOD J2.0+, tax-benefit systems "
        "2022–2025); we did not run EUROMOD to produce them."
    )
    assert not re.search(r"we did not run EUROMOD\.", text)
    assert "The reproduced figures are the JRC's and the national teams'" in text


def test_checkpoint_rows_carry_exact_values_basis_and_report_cell() -> None:
    checkpoint, _gate, _facts = build_fixture()
    assert checkpoint["source_id"] == "euromod_fr2026_jrc_silc"
    assert checkpoint["benchmark_sources"] == ["eurostat"]
    assert "microcosm" not in checkpoint["source_id"]
    assert checkpoint["presentation"]["input_basis"] == FIXTURE_REPORTS["input_basis"]
    assert checkpoint["presentation"]["input_period"].startswith("EU-SILC 2024")
    rows = {row["row_key"]: row for row in checkpoint["rows"]}
    assert sorted(rows) == [
        "a3_4_r01_tin_s_2023",
        "a3_4_r10_ils_sicee_2023",
        "a3_6_r48_il_ext_poapsu_2023",
    ]
    tin = rows["a3_4_r01_tin_s_2023"]
    assert tin["estimate"] == 1_100_000_000
    assert tin["benchmark_value"] == 1_050_000_000
    assert tin["estimate_basis"] == "engine_simulated"
    assert tin["estimate_source"]["printed_value"] == "1,100"
    assert tin["estimate_source"]["simulated"] == "Y"
    sicee = rows["a3_4_r10_ils_sicee_2023"]
    assert sicee["estimate"] == 500_500_000
    assert sicee["estimate_source"]["simulated"] == "not_printed"
    assert sicee["estimate_basis"] == "engine_simulated"
    pensions = rows["a3_6_r48_il_ext_poapsu_2023"]
    assert pensions["benchmark_value"] == 640_000_000
    assert len(pensions["chronicle_record_ids"]) == 2
    assert pensions["estimate_basis"] == "input_carried"
    assert pensions["estimate_source"]["simulated"] == "N"
    assert "not a simulation" in pensions["note"]


def test_built_checkpoint_loads_through_the_adapter(tmp_path: Path) -> None:
    checkpoint, _gate, facts = build_fixture()
    path = tmp_path / "checkpoint.json"
    path.write_text(json.dumps(checkpoint))
    loaded = load_precomputed_checkpoint(path, facts)
    assert loaded.benchmark_sources == ("eurostat",)
    assert not loaded.unresolved_rows
    assert loaded.supported_row_count == len(checkpoint["rows"])


@pytest.mark.parametrize(
    ("override", "match"),
    [
        ({"provenance_class": "survey_aggregate"}, "administrative EUR facts"),
        ({"unit": "count"}, "administrative EUR facts"),
    ],
)
def test_benchmarks_must_be_administrative_eur_facts(override: dict, match: str) -> None:
    cells, _facts = fixture_inputs()
    facts = [fact("gov_10a_taxag", "na_item", "D51A_C1", 2023, 1, **override)]
    candidates = FIXTURE_MAPPINGS["countries"]["FR"][:1]
    mapping = {**FIXTURE_MAPPINGS, "countries": {"FR": candidates}}
    with pytest.raises(ValueError, match=match):
        build_country(
            "FR",
            FIXTURE_REPORTS,
            mapping,
            cells,
            index_facts(facts),
            snapshot_id="s",
            inputs={},
            tags=fixture_tags(candidates),
        )


def test_a_benchmark_matching_two_facts_is_refused() -> None:
    cells, _facts = fixture_inputs()
    facts = [
        fact("gov_10a_taxag", "na_item", "D51A_C1", 2023, 1),
        fact("gov_10a_taxag", "na_item", "D51A_C1", 2023, 2, geo="FR"),
    ]
    facts[1] = replace(
        facts[1],
        fact_key="fact:dup",
        lineage={"source_record_id": "eurostat.gov_10a_taxag.dup"},
    )
    candidates = FIXTURE_MAPPINGS["countries"]["FR"][:1]
    mapping = {**FIXTURE_MAPPINGS, "countries": {"FR": candidates}}
    with pytest.raises(ValueError, match="several Chronicle facts"):
        build_country(
            "FR",
            FIXTURE_REPORTS,
            mapping,
            cells,
            index_facts(facts),
            snapshot_id="s",
            inputs={},
            tags=fixture_tags(candidates),
        )


# --- committed checkpoints ---------------------------------------------------


# What each committed figure states as its SILC income year: (country,
# 2022) for the 2022 system, (country, 2023) for the 2023-2025 systems.
EXPECTED_SILC_INCOME_YEAR = {
    ("BE", 2022): "not stated in the report",
    ("BE", 2023): "2023",
    ("ES", 2022): "2022 or 2023",
    ("ES", 2023): "2022 or 2023",
    ("FR", 2022): "not stated in the report",
    ("FR", 2023): "2023",
    ("IE", 2022): "2022",
    ("IE", 2023): "2023",
    ("LT", 2022): "2021",
    ("LT", 2023): "2023",
    ("NL", 2022): "not stated in the report",
    ("NL", 2023): "2023",
}


def committed_checkpoints() -> list[Path]:
    return sorted(CHECKPOINTS.glob("euromod_*2026_jrc_silc.json"))


def test_committed_checkpoints_agree_with_cells_mappings_tags_and_gate() -> None:
    paths = committed_checkpoints()
    assert [path.name for path in paths] == [
        f"euromod_{code.lower()}2026_jrc_silc.json" for code in sorted(CELL_COUNTS)
    ]
    payload = mappings()
    tag_payload = tags()
    report_payload = reports()
    with (CHECKPOINTS / "gate_report.csv").open(newline="") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames or ()) == builder.GATE_COLUMNS
        gate = list(reader)
    compared = {
        (row["country"], row["table"], int(row["table_row"]), int(row["year"]))
        for row in gate
        if row["status"] == COMPARED
    }
    cells_by_country = {
        code: {
            (cell.table, cell.table_row, cell.year): cell
            for cell in read_cells(builder.CELLS_DIR / f"{code.lower()}.csv")
        }
        for code in CELL_COUNTS
    }
    comparisons_by_country = {
        code: builder.country_tags(code, tag_payload, payload["countries"][code])
        for code in CELL_COUNTS
    }
    for row in gate:
        assert row["input_basis"] == INPUT_BASIS
        assert row["system_year"] == row["year"]
        # Each row states its own system year's SILC income year.
        assert row["silc_income_year"] == builder.silc_income_year_value(
            builder.silc_income_years_by_system_year(
                row["country"],
                report_payload["countries"][row["country"]],
                report_payload["system_years"],
            )[int(row["year"])]
        )
        assert row["silc_income_year"] == EXPECTED_SILC_INCOME_YEAR[
            (row["country"], 2022 if row["year"] == "2022" else 2023)
        ]
        assert set(row["gap_tags"].split()) <= {
            "definitional",
            "coverage",
            "unsourced_external",
        }
        # The estimate basis follows the report's Simulated flag.
        source_cell = cells_by_country[row["country"]][
            (row["table"], int(row["table_row"]), int(row["year"]))
        ]
        assert row["estimate_basis"] == (builder._basis(source_cell) or "")
        assert (row["estimate_basis"] == "input_carried") == (
            source_cell.simulated == "N"
        )
        # A prose tag's sentence and page come from tags.yaml.
        comparison = comparisons_by_country[row["country"]][
            (row["table"], int(row["table_row"]), row["variable"])
        ]
        prose = comparison["tag_evidence"].get("prose")
        assert row["tag_prose_pdf_page"] == (
            "" if prose is None else str(prose["pdf_page"])
        )
        assert row["tag_prose_text"] == ("" if prose is None else prose["text"])
    seen = set()
    for path in paths:
        checkpoint = json.loads(path.read_text())
        code = checkpoint["jurisdiction"]
        report = report_payload["countries"][code]
        assert checkpoint["benchmark_sources"] == ["eurostat"]
        assert checkpoint["inputs"]["report_sha256"] == report["report_sha256"]
        assert checkpoint["inputs"]["mappings_sha256"] == builder._sha256(
            builder.MAPPINGS_PATH.read_bytes()
        )
        assert checkpoint["inputs"]["tags_sha256"] == builder._sha256(
            builder.TAGS_PATH.read_bytes()
        )
        presentation = checkpoint["presentation"]
        assert presentation["input_basis"] == INPUT_BASIS
        assert (
            f"the JRC and the {NATIONAL_TEAMS[code]} EUROMOD national team"
            in presentation["credit"]
        )
        assert "CC BY 4.0" in presentation["credit"]
        assert "Reproduced from the report; we did not run EUROMOD." in (
            presentation["credit"]
        )
        assert presentation["acknowledgement"].startswith(
            "The EUROMOD-on-EU-SILC figures here are reproduced from"
        )
        assert "we did not run EUROMOD to produce them." in (
            presentation["acknowledgement"]
        )
        assert presentation["kind"] == "published_totals"
        assert presentation["silc_income_year"] == builder.silc_income_year_label(
            builder.silc_income_years_by_system_year(
                code, report, report_payload["system_years"]
            )
        )
        assert checkpoint["provenance"].startswith(INPUT_BASIS + " ")
        assert "microcosm" not in checkpoint["provenance"].lower()
        # The dataset and input period are the report entry's, word for word.
        dataset = " ".join(report["input_dataset"].split())
        assert checkpoint["dataset"] == f"{dataset}, uprated (JRC input, not held)"
        assert f"; input {dataset}. " in checkpoint["provenance"]
        assert presentation["input_period"] == " ".join(report["input_period"].split())
        cells = {
            (cell.table, cell.table_row, cell.year): cell
            for cell in read_cells(builder.CELLS_DIR / f"{code.lower()}.csv")
        }
        candidates = {
            (candidate["table"], candidate["row"]) for candidate in payload["countries"][code]
        }
        comparisons = builder.country_tags(
            code, tag_payload, payload["countries"][code]
        )
        for row in checkpoint["rows"]:
            source = row["estimate_source"]
            key = (source["table"], source["table_row"], row["period"])
            source_cell = cells[key]
            assert (source["table"], source["table_row"]) in candidates
            assert source["printed_value"] == source_cell.euromod_printed
            assert source["simulated"] == source_cell.simulated
            assert source["pdf_page"] == source_cell.pdf_page
            assert source["report_url"] == report["report_url"]
            assert Decimal(row["estimate"]) == builder._decimal(source_cell.euromod_printed) * builder.MILLION
            assert (row["estimate_basis"] == "input_carried") == (source["simulated"] == "N")
            external = builder._decimal(source_cell.external_printed) * builder.MILLION
            assert abs(Decimal(row["benchmark_value"]) / external - 1) <= TOLERANCE
            assert all(record.startswith("eurostat.") for record in row["chronicle_record_ids"])
            assert row["comparison"] == comparisons[
                (source["table"], source["table_row"], source["variable"])
            ]
            seen.add((code, *key))
    assert seen == compared


def test_committed_gate_report_keeps_the_cross_country_decisions() -> None:
    with (CHECKPOINTS / "gate_report.csv").open(newline="") as handle:
        gate = list(csv.DictReader(handle))
    by_cell = {
        (row["country"], row["variable"], int(row["year"])): row for row in gate
    }
    # BE psu is not a candidate.
    assert not any(
        row["country"] == "BE" and row["variable"] == "psu" for row in gate
    )
    # LT bsa00_s prints another row's Source: never compared.
    lt_income_support = [
        row for row in gate if row["country"] == "LT" and row["variable"] == "bsa00_s"
    ]
    assert lt_income_support
    assert {row["status"] for row in lt_income_support} <= {
        EXTERNAL_SOURCE_MISMATCH,
        NO_EXTERNAL,
        NO_BENCHMARK,
    }
    assert EXTERNAL_SOURCE_MISMATCH in {row["status"] for row in lt_income_support}
    # LT disability and survivors stay on the pension cells, uncompared.
    for variable in ("bdi", "bsu"):
        rows = [
            row for row in gate if row["country"] == "LT" and row["variable"] == variable
        ]
        assert rows and all(row["status"] != COMPARED for row in rows)
    assert by_cell[("ES", "ils_sicse", 2022)]["gap_tags"] == "unsourced_external"
    # A compared row whose cells state no gap type has no tag at all.
    assert by_cell[("BE", "tin_s", 2022)]["status"] == COMPARED
    assert by_cell[("BE", "tin_s", 2022)]["gap_tags"] == ""
    assert by_cell[("BE", "tin_s", 2022)]["tag_prose_text"] == ""
    # Belgium's income support: a definitional tag the report states in its
    # prose, with its sentence and PDF page.
    for year in (2022, 2024):
        row = by_cell[("BE", "bsa_s", year)]
        assert row["status"] == COMPARED
        assert row["gap_tags"] == "definitional"
        assert row["tag_prose_pdf_page"] == "107"
        assert row["tag_prose_text"] == BE_INCOME_SUPPORT_PROSE["text"]
    # Carried rows (report flag N) say so; the input-basis column alone
    # would read as simulated.
    for year in (2022, 2023, 2024):
        row = by_cell[("FR", "poa00", year)]
        assert row["status"] == COMPARED
        assert row["estimate_basis"] == "input_carried"
    # Chronicle leaves out Belgium's old-age and survivors' cash series
    # (PolicyEngine/chronicle#453, scheme 49), so Belgium's pensions row has
    # no Eurostat fact. The row still records that it is carried.
    for year in (2022, 2023, 2024):
        row = by_cell[("BE", "il_ext_poapsu", year)]
        assert row["status"] == NO_BENCHMARK
        assert row["estimate_basis"] == "input_carried"
    assert len(gate) == 221
    assert sum(row["status"] == COMPARED for row in gate) == 53
    assert {row["estimate_basis"] for row in gate if row["status"] == COMPARED} == {
        "engine_simulated",
        "input_carried",
    }


def test_committed_text_uses_neutral_wording() -> None:
    # The builder's own wording: provenance, presentation and row notes.
    pattern = re.compile(
        r"\bscor|\berrors?\b|\bwrong\b|\bfails?\b|\boff\b|\breplac", re.IGNORECASE
    )
    for path in committed_checkpoints():
        checkpoint = json.loads(path.read_text())
        texts = [
            checkpoint["label"],
            checkpoint["provenance"],
            *checkpoint["presentation"].values(),
            *(row["note"] for row in checkpoint["rows"]),
        ]
        for text in texts:
            assert not pattern.search(text), (path.name, text)
