"""End-to-end runs for EU member states with no Microcosm build.

Each test compiles a Chronicle snapshot from current (v5) consumer rows, so
the Eurostat jurisdiction rule, the standalone runner, the checkpoint fields
and the frontend bundle are exercised together.  The fixtures use only the six
countries this integration carries (BE, ES, FR, IE, LT and NL).
"""

import hashlib
import json
from pathlib import Path

import pytest

from evaluation_harness.adapters.precomputed_checkpoint import CHECKPOINT_SCHEMA
from evaluation_harness.frontend_bundle import verify_frontend_bundle
from evaluation_harness.snapshot import compile_snapshot
from scripts import run_full_chronicle_evaluation
from scripts import build_euromod_jrc_checkpoints as builder
from scripts.run_full_chronicle_evaluation import (
    EVALUATION_JURISDICTION_CHOICES,
    SOURCE_PLAN_REGISTRY,
    STANDALONE_JURISDICTIONS,
    run,
)


REPORT_SHA256 = "d" * 64
INPUT_BASIS = (
    "EUROMOD totals simulated on uprated EU-SILC survey input, not "
    "administrative statistics."
)
CREDIT = (
    "EUROMOD J2.0+ figures published by the JRC and the French EUROMOD "
    "national team. CC BY 4.0. Reproduced from the report; we did not run "
    "EUROMOD."
)


def consumer_row(
    index: int,
    *,
    geo: str,
    record_id: str,
    value: int,
    unit: str = "eur",
    provenance_class: str = "administrative",
    source_name: str = "eurostat",
) -> dict:
    return {
        "schema_version": "chronicle.consumer_fact.v5",
        "aggregate_fact_key": f"ledger.aggregate_fact.v2:{index:024d}",
        "semantic_fact_key": f"ledger.semantic_fact.v2:{index:024d}",
        "value": value,
        "value_type": "integer",
        "assertion": "observation",
        "provenance_class": provenance_class,
        "period": {"type": "calendar_year", "value": 2023},
        "geography": {"level": "country", "id": geo, "name": geo},
        "entity": {"name": "government", "role": "general_government"},
        "aggregation": {"method": "sum"},
        "observed_measure": {
            "source_name": source_name,
            "source_table": "gov_10a_taxag",
            "source_measure_id": "revenue",
            "source_concept": f"{source_name}.gov_10a_taxag.revenue",
            "unit": unit,
        },
        "dimensions": {"geo": geo, "na_item": f"item-{index}"},
        "universe_constraints": {"domain": "general_government", "constraints": []},
        "source": {
            "source_name": source_name,
            "source_table": "gov_10a_taxag",
            "url": "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/gov_10a_taxag",
            "source_sha256": "e" * 64,
            "raw_r2_key": f"raw/eurostat-gov-10a-taxag/package/2026/{'e' * 64}/data.json",
        },
        "lineage": {
            "source_record_id": record_id,
            "source_cell_keys": [f"ledger.source_cell.v1:{index:024d}"],
            "source_row_keys": [],
        },
        "label": f"Eurostat {geo} item {index}",
    }


def write_snapshot(tmp_path: Path) -> Path:
    rows = [
        consumer_row(1, geo="FR", record_id="eurostat.fr.d51", value=74963000000),
        consumer_row(2, geo="FR", record_id="eurostat.fr.d62", value=8000000000),
        consumer_row(3, geo="FR", record_id="eurostat.fr.people", value=500000, unit="count"),
        consumer_row(4, geo="LT", record_id="eurostat.lt.d51", value=12000000000),
        consumer_row(5, geo="NL", record_id="eurostat.nl.d51", value=300000000000),
        consumer_row(6, geo="EU27_2020", record_id="eurostat.eu.d51", value=1),
    ]
    bundle = tmp_path / "chronicle-bundle"
    bundle.mkdir()
    facts = bundle / "consumer_facts.jsonl"
    facts.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
    (bundle / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "policyengine_ledger.consumer_artifact.v2",
                "consumer_fact_schema_versions": ["chronicle.consumer_fact.v5"],
                "fact_row_count": len(rows),
                "facts_sha256": hashlib.sha256(facts.read_bytes()).hexdigest(),
            }
        )
    )
    return compile_snapshot(bundle, tmp_path / "snapshot").output_path


def estimate_source(**overrides) -> dict:
    value = {
        "report_url": "https://euromod-web.jrc.ec.europa.eu/Y16_CR_FR.pdf",
        "report_sha256": REPORT_SHA256,
        "table": "A3.4",
        "table_row": 2,
        "variable": "tin_s",
        "simulated": "Y",
        "pdf_page": 41,
        "printed_value": "71,250",
        "printed_unit": "million national currency per year",
    }
    value.update(overrides)
    return value


def fr_checkpoint() -> dict:
    return {
        "schema_version": CHECKPOINT_SCHEMA,
        "source_id": "euromod_fr2026_jrc_silc",
        "label": "EUROMOD FR_2026 on EU-SILC (JRC country report 2026)",
        "engine": "EUROMOD FR_2026",
        "dataset": "EU-SILC 2023 (uprated)",
        "jurisdiction": "FR",
        "population_year": 2023,
        # A source other than a Microcosm build opens its provenance with its
        # own input basis (the bundle publisher refuses anything else).
        "provenance": (
            f"{INPUT_BASIS} JRC EUROMOD Country Report 2026, Annex 3."
        ),
        "presentation": {
            "kind": "published_totals",
            "input_basis": INPUT_BASIS,
            "system_year": "2026",
            "input_period": "EU-SILC 2023, income reference year 2022",
            "silc_income_year": "2022",
            "credit": CREDIT,
        },
        "benchmark_sources": ["eurostat"],
        "inputs": {"report_sha256": REPORT_SHA256},
        "rows": [
            {
                "row_key": "a3_4_tin_s_2023",
                "role": "validation",
                "concept": "personal income tax",
                "period": 2023,
                "chronicle_record_ids": ["eurostat.fr.d51"],
                "benchmark_value": 74963000000,
                "estimate": 71250000000,
                "estimate_basis": "engine_simulated",
                "unit": "eur",
                "note": "JRC country report table A3.4",
                "estimate_source": estimate_source(),
            },
            {
                "row_key": "a3_6_bfa_2023",
                "role": "validation",
                "concept": "family benefits",
                "period": 2023,
                "chronicle_record_ids": ["eurostat.fr.d62"],
                "benchmark_value": 8000000000,
                "estimate": 7612500000,
                "estimate_basis": "input_carried",
                "unit": "eur",
                "note": "JRC country report table A3.6",
                "estimate_source": estimate_source(
                    table="A3.6",
                    table_row=4,
                    variable="bfa",
                    simulated="N",
                    printed_value="7,612.5",
                ),
            },
        ],
    }


def lt_checkpoint() -> dict:
    # A 2025-report source ID, so the fixture never shares an ID with the
    # committed euromod_lt2026_jrc_silc checkpoint.
    payload = fr_checkpoint()
    payload.update(
        {
            "source_id": "euromod_lt2025_jrc_silc",
            "label": "EUROMOD LT_2025 on EU-SILC (JRC country report 2025)",
            "engine": "EUROMOD LT_2025",
            "jurisdiction": "LT",
            "rows": [
                {
                    "row_key": "a3_4_tin_s_2023",
                    "role": "validation",
                    "concept": "personal income tax",
                    "period": 2023,
                    "chronicle_record_ids": ["eurostat.lt.d51"],
                    "benchmark_value": 12000000000,
                    "estimate": 11000000000,
                    "estimate_basis": "engine_simulated",
                    "unit": "eur",
                    "note": "JRC country report table A3.4",
                    "estimate_source": estimate_source(
                        report_url="https://euromod-web.jrc.ec.europa.eu/Y15_CR_LT.pdf",
                        printed_value="11,000",
                    ),
                }
            ],
        }
    )
    del payload["presentation"]
    return payload


def write_checkpoint(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload))
    return path


def fact_rows(bundle: Path) -> dict[str, dict]:
    manifest = json.loads((bundle / "manifest.json").read_text())
    rows: dict[str, dict] = {}
    for partition in manifest["partitions"]["facts"]:
        for row in json.loads((bundle / partition["path"]).read_text())["rows"]:
            rows[row["provenance"]["source_record_id"]] = row
    return rows


def test_standalone_jurisdictions_are_the_integrations_countries_but_belgium() -> None:
    # The runner accepts exactly the countries with JRC EUROMOD checkpoints:
    # Belgium through its Microcosm registry, the other five standalone.
    reports = builder.load_yaml(builder.REPORTS_PATH)
    assert STANDALONE_JURISDICTIONS == set(reports["countries"]) - {"BE"}
    assert set(EVALUATION_JURISDICTION_CHOICES) == (
        set(SOURCE_PLAN_REGISTRY) | STANDALONE_JURISDICTIONS
    )
    assert {"BE", "ES", "FR", "IE", "LT", "NL"} <= set(
        EVALUATION_JURISDICTION_CHOICES
    )
    for code in ("EL", "GR", "DE", "EU27_2020"):
        assert code not in EVALUATION_JURISDICTION_CHOICES


def test_fr_standalone_run_publishes_a_verified_bundle(tmp_path: Path) -> None:
    snapshot = write_snapshot(tmp_path)
    checkpoint = write_checkpoint(tmp_path / "fr.json", fr_checkpoint())
    output = tmp_path / "run-fr"

    run(
        snapshot,
        None,
        None,
        output,
        jurisdictions=["FR"],
        precomputed_checkpoints=[checkpoint],
    )

    bundle = output / "frontend"
    manifest = verify_frontend_bundle(bundle)
    assert manifest["jurisdictions"] == ["FR"]
    assert manifest["source_ids"] == ["euromod_fr2026_jrc_silc"]
    assert manifest["fact_count"] == 3

    run_summary = json.loads((output / "summary.json").read_text())
    assert run_summary["evaluation_scope"]["jurisdictions"] == ["FR"]
    assert run_summary["evaluation_scope"]["source_snapshot_fact_count"] == 6
    assert run_summary["evaluation_scope"]["included_fact_count"] == 3
    assert "microcosm_be_release" not in run_summary
    recorded = run_summary["precomputed_checkpoints"]["euromod_fr2026_jrc_silc"]
    assert recorded["label"] == fr_checkpoint()["label"]
    assert recorded["provenance"] == fr_checkpoint()["provenance"]
    assert recorded["presentation"] == fr_checkpoint()["presentation"]
    assert recorded["benchmark_sources"] == ["eurostat"]
    assert recorded["checkpoint_sha256"] == hashlib.sha256(
        checkpoint.read_bytes()
    ).hexdigest()
    assert recorded["calibration_exposure_counts"] == {"out_of_sample": 2}

    summary = json.loads((bundle / "summary.json").read_text())
    (source,) = summary["sources"]
    assert source["label"] == fr_checkpoint()["label"]
    assert source["presentation"] == fr_checkpoint()["presentation"]
    assert source["provenance"] == fr_checkpoint()["provenance"]
    assert source["dataset_version"] == "EU-SILC 2023 (uprated)"
    assert source["model_version"] == "EUROMOD FR_2026"

    groups = json.loads((bundle / "groups.json").read_text())["groups"]
    assert not any("populace" in row["dimension"] for row in groups)

    rows = fact_rows(bundle)
    assert set(rows) == {"eurostat.fr.d51", "eurostat.fr.d62", "eurostat.fr.people"}
    tax = rows["eurostat.fr.d51"]["sources"]["euromod_fr2026_jrc_silc"]
    assert tax["estimate_source"] == estimate_source()
    assert tax["estimate_basis"] == "engine_simulated"
    assert tax["calibration_exposure"] == "out_of_sample"
    assert tax["benchmark_value"] == "74963000000"
    # Each figure states its input basis, credit, SILC income year and the
    # row's system year.
    assert tax["input_basis"] == INPUT_BASIS
    assert tax["credit"] == CREDIT
    assert tax["silc_income_year"] == "2022"
    assert tax["policy_period"] == "calendar_year:2023"
    # Two compared facts: no display score, mean gap or performance buckets
    # in the data.
    assert source["score"]["display_score"] is None
    assert source["score"]["loss"] is None
    assert "performance_buckets" not in source
    for group in groups:
        cell = group["sources"]["euromod_fr2026_jrc_silc"]
        assert not {"display_score", "loss", "performance_buckets"} & set(cell)
    benefit = rows["eurostat.fr.d62"]["sources"]["euromod_fr2026_jrc_silc"]
    assert benefit["estimate_basis"] == "input_carried"
    assert benefit["estimate_source"]["simulated"] == "N"
    people = rows["eurostat.fr.people"]["sources"]["euromod_fr2026_jrc_silc"]
    assert "estimate_source" not in people
    assert "input_basis" not in people
    assert people["execution_method"] == "none"


def test_lt_standalone_run_through_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    snapshot = write_snapshot(tmp_path)
    checkpoint = write_checkpoint(tmp_path / "lt.json", lt_checkpoint())
    output = tmp_path / "run-lt"
    monkeypatch.setattr(
        "sys.argv",
        [
            "run_full_chronicle_evaluation.py",
            "--jurisdiction",
            "LT",
            "--snapshot",
            str(snapshot),
            "--checkpoint",
            str(checkpoint),
            "--output",
            str(output),
        ],
    )
    run_full_chronicle_evaluation.main()
    capsys.readouterr()

    bundle = output / "frontend"
    manifest = verify_frontend_bundle(bundle)
    assert manifest["jurisdictions"] == ["LT"]
    assert manifest["source_ids"] == ["euromod_lt2025_jrc_silc"]
    (source,) = json.loads((bundle / "summary.json").read_text())["sources"]
    assert source["label"] == lt_checkpoint()["label"]
    # A checkpoint without presentation: no display text, no provenance, no
    # per-figure labels, and its summary measure stays.
    assert "presentation" not in source
    assert "provenance" not in source
    assert source["score"]["display_score"] is not None
    assert "performance_buckets" in source
    rows = fact_rows(bundle)
    assert set(rows) == {"eurostat.lt.d51"}
    cell = rows["eurostat.lt.d51"]["sources"]["euromod_lt2025_jrc_silc"]
    assert cell["estimate"] == "11000000000"
    assert cell["estimate_source"]["printed_value"] == "11,000"
    assert "input_basis" not in cell


def test_standalone_run_takes_several_checkpoints_on_different_surfaces(
    tmp_path: Path,
) -> None:
    snapshot = write_snapshot(tmp_path)
    second = fr_checkpoint()
    second.update(
        {
            "source_id": "euromod_fr2025_jrc_silc",
            "label": "EUROMOD FR_2025 on EU-SILC (JRC country report 2025)",
            "rows": second["rows"][1:],
        }
    )
    output = tmp_path / "run-fr"
    run(
        snapshot,
        None,
        None,
        output,
        jurisdictions="FR",
        precomputed_checkpoints=[
            write_checkpoint(tmp_path / "fr2026.json", fr_checkpoint()),
            write_checkpoint(tmp_path / "fr2025.json", second),
        ],
    )
    manifest = verify_frontend_bundle(output / "frontend")
    assert manifest["source_ids"] == [
        "euromod_fr2025_jrc_silc",
        "euromod_fr2026_jrc_silc",
    ]


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"source_id": "microcosm_fr_v01_euromod"}, "must not name Microcosm"),
        ({"source_id": "populace_fr"}, "must not name Microcosm"),
        ({"jurisdiction": "LT"}, "declares LT"),
        ({"benchmark_sources": None}, "must declare benchmark_sources"),
    ],
)
def test_standalone_run_refuses_mislabelled_checkpoints(
    tmp_path: Path, change: dict, match: str
) -> None:
    snapshot = write_snapshot(tmp_path)
    payload = fr_checkpoint()
    payload.update(change)
    # A None value stands for leaving the field out.
    payload = {key: value for key, value in payload.items() if value is not None}
    if change.get("jurisdiction") == "LT":
        # Keep the rows resolvable so the jurisdiction check is what fails.
        payload["rows"] = []
    with pytest.raises(ValueError, match=match):
        run(
            snapshot,
            None,
            None,
            tmp_path / "run",
            jurisdictions=["FR"],
            precomputed_checkpoints=[write_checkpoint(tmp_path / "x.json", payload)],
        )


def test_standalone_run_refuses_duplicate_sources_and_missing_checkpoints(
    tmp_path: Path,
) -> None:
    snapshot = write_snapshot(tmp_path)
    first = write_checkpoint(tmp_path / "a.json", fr_checkpoint())
    second = write_checkpoint(tmp_path / "b.json", fr_checkpoint())
    with pytest.raises(ValueError, match="duplicate checkpoint source_id"):
        run(
            snapshot,
            None,
            None,
            tmp_path / "run-a",
            jurisdictions=["FR"],
            precomputed_checkpoints=[first, second],
        )
    with pytest.raises(ValueError, match="at least one --checkpoint"):
        run(snapshot, None, None, tmp_path / "run-b", jurisdictions=["FR"])
    with pytest.raises(ValueError, match="no Microcosm release"):
        run(
            snapshot,
            None,
            None,
            tmp_path / "run-c",
            jurisdictions=["FR"],
            precomputed_checkpoints=[first],
            microcosm_release_dir=tmp_path,
        )
    # EU member states outside the six this integration carries are refused.
    for index, code in enumerate(("GR", "EL", "DE")):
        with pytest.raises(
            ValueError, match="unregistered evaluation jurisdictions"
        ):
            run(
                snapshot,
                None,
                None,
                tmp_path / f"run-d{index}",
                jurisdictions=[code],
                precomputed_checkpoints=[first],
            )


def test_standalone_run_refuses_survey_benchmarks(tmp_path: Path) -> None:
    rows = [
        consumer_row(
            1,
            geo="FR",
            record_id="eurostat.fr.d51",
            value=74963000000,
            provenance_class="survey_aggregate",
        ),
        consumer_row(2, geo="FR", record_id="eurostat.fr.d62", value=8000000000),
    ]
    bundle = tmp_path / "chronicle-bundle"
    bundle.mkdir()
    (bundle / "consumer_facts.jsonl").write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
    )
    snapshot = compile_snapshot(bundle, tmp_path / "snapshot").output_path
    with pytest.raises(ValueError, match="administrative facts only"):
        run(
            snapshot,
            None,
            None,
            tmp_path / "run",
            jurisdictions=["FR"],
            precomputed_checkpoints=[
                write_checkpoint(tmp_path / "fr.json", fr_checkpoint())
            ],
        )
