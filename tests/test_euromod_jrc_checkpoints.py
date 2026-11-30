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
  definitional, coverage and unsourced_external only, possibly none), and every
  checkpoint the exact input-basis label, its kind and the JRC credit;
- committed checkpoints agree with the committed cells, mappings and tags.
"""

import csv
import json
import re
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from evaluation_harness.adapters.precomputed_checkpoint import (
    load_precomputed_checkpoint,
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
            assert builder._PRINTED.match(cell.euromod_printed)
            assert not cell.external_printed or builder._PRINTED.match(
                cell.external_printed
            )
            amount = cell.table in {"A3.2", "A3.4", "A3.6"}
            assert cell.unit == (MILLION_CURRENCY if amount else "thousand persons")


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
    # 39 candidates' cells state no gap type: their list is empty.
    assert counts == {
        "<none stated>": 39,
        "unsourced_external": 10,
        "definitional": 6,
        "coverage": 3,
    }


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
            "silc_income_years": [2023],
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
    tin = next(row for row in gate if row["variable"] == "tin_s")
    assert tin["gap_tags"] == ""
    for row in checkpoint["rows"]:
        source = row["estimate_source"]
        entry = entries[(source["table"], source["table_row"], source["variable"])]
        assert row["comparison"] == expected_comparison(entry)


def test_checkpoint_labels_its_input_basis_and_credits_the_jrc() -> None:
    checkpoint, _gate, _facts = build_fixture()
    presentation = checkpoint["presentation"]
    assert presentation["kind"] == "published_totals"
    assert list(presentation)[0] == "kind"
    assert presentation["input_basis"] == INPUT_BASIS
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


@pytest.mark.parametrize(
    ("years", "match"),
    [
        (None, "sorted list of distinct years"),
        ([], "sorted list of distinct years"),
        ([2023, 2022], "sorted list of distinct years"),
        (["2023"], "sorted list of distinct years"),
        ([2021], "lists 2021, which its input_period does not name"),
    ],
)
def test_silc_income_years_must_come_from_the_input_period(
    years: object, match: str
) -> None:
    report = dict(FIXTURE_REPORTS["countries"]["FR"])
    if years is None:
        del report["silc_income_years"]
    else:
        report["silc_income_years"] = years
    with pytest.raises(ValueError, match=match):
        builder.silc_income_years("FR", report)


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
    for row in gate:
        assert row["input_basis"] == INPUT_BASIS
        assert row["system_year"] == row["year"]
        assert row["silc_income_year"] == (
            "2022 or 2023" if row["country"] == "ES" else "2023"
        )
        assert set(row["gap_tags"].split()) <= {
            "definitional",
            "coverage",
            "unsourced_external",
        }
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
        assert checkpoint["provenance"].startswith(INPUT_BASIS + " ")
        assert "microcosm" not in checkpoint["provenance"].lower()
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
