"""The JRC EUROMOD 2026 cells, mappings, concept gate and checkpoints.

Invariants:
- every committed cell file matches its report entry and the pinned cell count;
- every mapping candidate names an extracted amount row and known benchmarks;
- a (row, year) is scored only when the report prints an External value and
  the Eurostat benchmark lies within the tolerance of it;
- an estimate is the printed EUROMOD value times one million, a benchmark is
  the exact sum of its Chronicle facts, and Simulated N <=> input_carried;
- committed checkpoints agree with the committed cells and mappings.
"""

import csv
import json
import re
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
    CONCEPT_GAP,
    MILLION_CURRENCY,
    NO_BENCHMARK,
    NO_EXTERNAL,
    SCORED,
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


def reports() -> dict:
    return load_yaml(builder.REPORTS_PATH)


def mappings() -> dict:
    return load_yaml(builder.MAPPINGS_PATH)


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
    },
    "countries": {
        "FR": [
            {"table": "A3.4", "row": 1, "variable": "tin_s", "benchmarks": ["income_tax"]},
            {"table": "A3.4", "row": 10, "variable": "ils_sicee", "benchmarks": ["employee_sic"]},
            {"table": "A3.4", "row": 20, "variable": "ils_sicer", "benchmarks": ["employer_sic"]},
            {"table": "A3.6", "row": 48, "variable": "il_ext_poapsu", "benchmarks": ["old_age", "survivors"]},
        ]
    },
}
FIXTURE_REPORTS = {
    "euromod_version": "EUROMOD J2.0+",
    "system_years": [2022, 2023, 2024, 2025],
    "input_basis": (
        "EUROMOD totals simulated on uprated EU-SILC survey input, not "
        "administrative statistics."
    ),
    "countries": {
        "FR": {
            "name": "France",
            "report_url": "https://example.test/Y16_CR_FR.pdf",
            "report_sha256": "a" * 64,
            "population_year": 2024,
            "input_dataset": "EU-SILC 2024 (FR_2024_c1)",
            "input_period": "EU-SILC 2024 (FR_2024_c1), income reference year 2023",
        }
    },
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
    )
    return checkpoint, gate, facts


def test_gate_scores_only_cells_whose_benchmark_matches_the_report_external() -> None:
    _checkpoint, gate, _facts = build_fixture()
    status = {(row["variable"], row["year"]): row["status"] for row in gate}
    assert status == {
        ("tin_s", 2023): SCORED,
        ("tin_s", 2024): CONCEPT_GAP,
        ("tin_s", 2025): NO_EXTERNAL,
        ("ils_sicee", 2023): SCORED,
        ("ils_sicer", 2023): UNVERIFIED_TOTAL,
        ("il_ext_poapsu", 2023): SCORED,
        ("il_ext_poapsu", 2024): NO_BENCHMARK,
    }
    for row in gate:
        if row["status"] == SCORED:
            ratio = Decimal(row["benchmark_over_external"])
            assert abs(ratio - 1) <= TOLERANCE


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
    mapping = {**FIXTURE_MAPPINGS, "countries": {"FR": FIXTURE_MAPPINGS["countries"]["FR"][:1]}}
    with pytest.raises(ValueError, match=match):
        build_country("FR", FIXTURE_REPORTS, mapping, cells, index_facts(facts), snapshot_id="s", inputs={})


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
    mapping = {**FIXTURE_MAPPINGS, "countries": {"FR": FIXTURE_MAPPINGS["countries"]["FR"][:1]}}
    with pytest.raises(ValueError, match="several Chronicle facts"):
        build_country("FR", FIXTURE_REPORTS, mapping, cells, index_facts(facts), snapshot_id="s", inputs={})


# --- committed checkpoints ---------------------------------------------------


def committed_checkpoints() -> list[Path]:
    return sorted(CHECKPOINTS.glob("euromod_*2026_jrc_silc.json"))


def test_committed_checkpoints_agree_with_cells_mappings_and_gate() -> None:
    paths = committed_checkpoints()
    assert [path.name for path in paths] == [
        f"euromod_{code.lower()}2026_jrc_silc.json" for code in sorted(CELL_COUNTS)
    ]
    payload = mappings()
    report_payload = reports()
    with (CHECKPOINTS / "gate_report.csv").open(newline="") as handle:
        gate = list(csv.DictReader(handle))
    scored = {
        (row["country"], row["table"], int(row["table_row"]), int(row["year"]))
        for row in gate
        if row["status"] == SCORED
    }
    seen = set()
    for path in paths:
        checkpoint = json.loads(path.read_text())
        code = checkpoint["jurisdiction"]
        report = report_payload["countries"][code]
        assert checkpoint["benchmark_sources"] == ["eurostat"]
        assert checkpoint["inputs"]["report_sha256"] == report["report_sha256"]
        cells = {
            (cell.table, cell.table_row, cell.year): cell
            for cell in read_cells(builder.CELLS_DIR / f"{code.lower()}.csv")
        }
        candidates = {
            (candidate["table"], candidate["row"]) for candidate in payload["countries"][code]
        }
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
            seen.add((code, *key))
    assert seen == scored
