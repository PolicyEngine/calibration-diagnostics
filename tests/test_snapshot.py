import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from evaluation_harness.snapshot import (
    EUROSTAT_JURISDICTIONS,
    SnapshotDiff,
    compile_snapshot,
    diff_snapshots,
    load_consumer_rows,
)

REPORTS_PATH = (
    Path(__file__).resolve().parents[1]
    / "integrations"
    / "euromod_jrc_2026"
    / "reports.yaml"
)


def consumer_row(
    fact_key: str,
    *,
    semantic_key: str = "ledger.semantic_fact.v2:111111111111111111111111",
    value: int | str = 100,
    period_type: str = "tax_year",
    period_value: int | str = 2023,
    geography_level: str = "country",
    geography_id: str = "0100000US",
    unit: str = "usd",
    source_name: str = "irs_soi",
    measure_id: str = "adjusted_gross_income",
) -> dict:
    return {
        "schema_version": "ledger.consumer_fact.v1",
        "aggregate_fact_key": fact_key,
        "semantic_fact_key": semantic_key,
        "legacy_fact_key": "ledger.fact.v1:222222222222222222222222",
        "source_release_key": "ledger.source_release.v2:333333333333333333333333",
        "source_series_key": "ledger.source_series.v2:444444444444444444444444",
        "observed_measure_key": "ledger.observed_measure.v2:555555555555555555555555",
        "dimension_set_key": "ledger.dimension_set.v2:666666666666666666666666",
        "universe_constraint_set_key": "ledger.universe_constraint_set.v2:777777777777777777777777",
        "value": value,
        "value_type": "integer",
        "assertion": "observation",
        "provenance_class": "administrative",
        "period": {"type": period_type, "value": period_value},
        "geography": {"level": geography_level, "id": geography_id},
        "entity": {"name": "tax_unit", "role": "filing_unit"},
        "aggregation": {"method": "sum"},
        "observed_measure": {
            "source_name": source_name,
            "source_table": "Table 1.1",
            "source_measure_id": measure_id,
            "source_concept": f"{source_name}.{measure_id}",
            "unit": unit,
        },
        "dimensions": {"filing_status": "all", "income_range": "all"},
        "universe_constraints": {
            "domain": "all_individual_income_tax_returns",
            "constraints": [{"variable": "is_filer", "operator": "eq", "value": True}],
        },
        "source": {
            "source_name": source_name,
            "source_table": "Table 1.1",
            "source_file": "source.xlsx",
            "vintage": "tax_year_2023",
            "extracted_at": "2026-08-01",
            "extraction_method": "fixture",
            "source_sha256": "a" * 64,
            "source_size_bytes": 10,
            "raw_r2_uri": "r2://ledger-raw/source.xlsx",
        },
        "lineage": {
            "source_record_id": "table.row.measure",
            "source_cell_keys": ["ledger.source_cell.v1:888888888888888888888888"],
            "source_row_keys": [],
        },
        "label": "Adjusted gross income",
    }


def write_bundle(path: Path, rows: list[dict], *, with_manifest: bool = True) -> Path:
    path.mkdir()
    facts = path / "consumer_facts.jsonl"
    facts.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
    if with_manifest:
        (path / "manifest.json").write_text(
            json.dumps(
                {
                    # Deprecated upstream identifiers: this fixture verifies
                    # compatibility with older Chronicle consumer manifests.
                    "schema_version": "policyengine_ledger.consumer_artifact.v1",
                    "consumer_fact_schema_versions": ["ledger.consumer_fact.v1"],
                    "fact_row_count": len(rows),
                    "facts_sha256": hashlib.sha256(facts.read_bytes()).hexdigest(),
                    "ledger_commit": "chronicle-commit-1",
                    "ledger_release": "chronicle-release-1",
                }
            )
        )
    return path


def test_load_consumer_rows_supports_real_chronicle_shape(tmp_path: Path) -> None:
    bundle = write_bundle(
        tmp_path / "bundle",
        [
            consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa"),
            consumer_row(
                "ledger.aggregate_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb",
                semantic_key="ledger.semantic_fact.v2:999999999999999999999999",
                value="-25.5",
                period_type="month",
                period_value="2024-12",
                geography_level="state",
                geography_id="0400000US06",
                unit="count",
                source_name="cms_medicaid",
                measure_id="enrollment",
            ),
        ],
    )
    facts, metadata = load_consumer_rows(bundle)
    assert len(facts) == 2
    assert facts[0].fact_key.startswith("ledger.aggregate_fact.v2:")
    assert facts[0].source == "irs_soi"
    assert [fact.jurisdiction for fact in facts] == ["US", "US"]
    assert facts[0].lineage["source_record_id"] == "table.row.measure"
    assert facts[1].period.canonical == "month:2024-12"
    assert facts[1].geography_level == "state"
    assert metadata["chronicle_commit"] == "chronicle-commit-1"


def test_load_consumer_rows_derives_be_from_authoritative_evidence(
    tmp_path: Path,
) -> None:
    package_source_id = consumer_row(
        "ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa",
        geography_id="opaque-country-code",
        source_name="opaque_source",
    )
    package_source_id["source"]["source_id"] = "belgium"

    current_export_package_id = consumer_row(
        "ledger.aggregate_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb",
        geography_id="opaque-country-code",
        source_name="opaque_source",
    )
    current_export_package_id["source"]["raw_r2_key"] = (
        "raw/belgium/example-package/2025/sha256/source.csv"
    )

    eurostat_geo = consumer_row(
        "ledger.aggregate_fact.v2:cccccccccccccccccccccccc",
        geography_id="BE",
        source_name="eurostat",
    )
    eurostat_geo["dimensions"]["geo"] = "BE"

    nis_geography = consumer_row(
        "ledger.aggregate_fact.v2:dddddddddddddddddddddddd",
        geography_level="commune",
        geography_id="11001",
        source_name="opaque_source",
    )
    nis_geography["geography"]["vintage"] = "nis_2025"

    bundle = write_bundle(
        tmp_path / "bundle",
        [package_source_id, current_export_package_id, eurostat_geo, nis_geography],
        with_manifest=False,
    )
    facts, _ = load_consumer_rows(bundle)
    assert [fact.jurisdiction for fact in facts] == ["BE", "BE", "BE", "BE"]


def test_load_consumer_rows_does_not_default_unknown_facts_to_be(
    tmp_path: Path,
) -> None:
    source_name_guess = consumer_row(
        "ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa",
        geography_id="BE_UNKNOWN",
        source_name="statbel",
    )
    non_be_eurostat_geo = consumer_row(
        "ledger.aggregate_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb",
        geography_id="FR",
        source_name="eurostat",
    )
    non_be_eurostat_geo["dimensions"]["geo"] = "FR"

    bundle = write_bundle(
        tmp_path / "bundle",
        [source_name_guess, non_be_eurostat_geo],
        with_manifest=False,
    )
    facts, _ = load_consumer_rows(bundle)
    assert [fact.jurisdiction for fact in facts] == ["unknown", "FR"]


def eurostat_row(fact_key: str, geo: str, *, geography_id: str | None = None) -> dict:
    row = consumer_row(
        fact_key,
        geography_id=geography_id if geography_id is not None else geo,
        source_name="eurostat",
        unit="eur",
    )
    row["dimensions"]["geo"] = geo
    return row


def test_eurostat_jurisdictions_are_the_euromod_report_countries() -> None:
    # Only the six countries with JRC EUROMOD checkpoints name a jurisdiction.
    reports = yaml.safe_load(REPORTS_PATH.read_text())
    assert EUROSTAT_JURISDICTIONS == set(reports["countries"])
    assert EUROSTAT_JURISDICTIONS == {"BE", "ES", "FR", "IE", "LT", "NL"}


def test_load_consumer_rows_maps_only_the_six_eurostat_geos_to_their_codes(
    tmp_path: Path,
) -> None:
    rows = [
        eurostat_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa", "FR"),
        # Member states outside the six stay unknown, Greece (EL) included.
        eurostat_row("ledger.aggregate_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb", "EL"),
        eurostat_row("ledger.aggregate_fact.v2:cccccccccccccccccccccccc", "EU27_2020"),
        eurostat_row("ledger.aggregate_fact.v2:dddddddddddddddddddddddd", "EA20"),
        eurostat_row("ledger.aggregate_fact.v2:eeeeeeeeeeeeeeeeeeeeeeee", "GR"),
        # The geo dimension decides, even when the geography id is opaque.
        eurostat_row(
            "ledger.aggregate_fact.v2:ffffffffffffffffffffffff",
            "IE",
            geography_id="opaque-country-code",
        ),
        eurostat_row("ledger.aggregate_fact.v2:111111111111111111111111", "DE"),
        eurostat_row("ledger.aggregate_fact.v2:222222222222222222222222", "LT"),
    ]
    bundle = write_bundle(tmp_path / "bundle", rows, with_manifest=False)
    facts, _ = load_consumer_rows(bundle)
    assert {fact.fact_key[-1]: fact.jurisdiction for fact in facts} == {
        "a": "FR",
        "b": "unknown",
        "c": "unknown",
        "d": "unknown",
        "e": "unknown",
        "f": "IE",
        "1": "unknown",
        "2": "LT",
    }


def test_load_consumer_rows_needs_eurostat_geo_evidence_for_eu_codes(
    tmp_path: Path,
) -> None:
    # A member-state code from a non-Eurostat source, or in a package id the
    # explicit map does not name, is not jurisdiction evidence.
    country_code = consumer_row(
        "ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa",
        geography_id="LT",
        source_name="opaque_source",
    )
    geo_dimension_elsewhere = consumer_row(
        "ledger.aggregate_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb",
        geography_id="opaque-country-code",
        source_name="opaque_source",
    )
    geo_dimension_elsewhere["dimensions"]["geo"] = "NL"
    unmapped_package = consumer_row(
        "ledger.aggregate_fact.v2:cccccccccccccccccccccccc",
        geography_id="opaque-country-code",
        source_name="opaque_source",
    )
    unmapped_package["source"]["raw_r2_key"] = "raw/france/package/2026/sha/fr.csv"
    bundle = write_bundle(
        tmp_path / "bundle",
        [country_code, geo_dimension_elsewhere, unmapped_package],
        with_manifest=False,
    )
    facts, _ = load_consumer_rows(bundle)
    assert [fact.jurisdiction for fact in facts] == ["unknown", "unknown", "unknown"]


def test_load_consumer_rows_keeps_us_and_uk_classification(tmp_path: Path) -> None:
    us_country = consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")
    us_state = consumer_row(
        "ledger.aggregate_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb",
        geography_level="state",
        geography_id="0400000US06",
    )
    # Eurostat's euro/dollar exchange rate carries no member-state geo.
    eurostat_exchange_rate = consumer_row(
        "ledger.aggregate_fact.v2:cccccccccccccccccccccccc",
        geography_level="statistical_scope",
        geography_id="eurostat:ert_bil_eur_a:USD",
        source_name="eurostat",
    )
    uk_source = consumer_row(
        "ledger.aggregate_fact.v2:dddddddddddddddddddddddd",
        geography_id="opaque",
        source_name="hmrc",
    )
    uk_geography = consumer_row(
        "ledger.aggregate_fact.v2:eeeeeeeeeeeeeeeeeeeeeeee",
        geography_id="E06000001",
        source_name="opaque_source",
    )
    # UK evidence keeps precedence over every EU rule.
    uk_before_eu = consumer_row(
        "ledger.aggregate_fact.v2:ffffffffffffffffffffffff",
        geography_id="K02000001",
        source_name="eurostat",
    )
    uk_before_eu["dimensions"]["geo"] = "IE"
    bundle = write_bundle(
        tmp_path / "bundle",
        [
            us_country,
            us_state,
            eurostat_exchange_rate,
            uk_source,
            uk_geography,
            uk_before_eu,
        ],
        with_manifest=False,
    )
    facts, _ = load_consumer_rows(bundle)
    assert [fact.jurisdiction for fact in facts] == [
        "US",
        "US",
        "US",
        "UK",
        "UK",
        "UK",
    ]


@pytest.mark.parametrize(
    "row_contract",
    [
        "ledger.consumer_fact.v1",
        "chronicle.consumer_fact.v2",
        "chronicle.consumer_fact.v3",
        "chronicle.consumer_fact.v4",
        "chronicle.consumer_fact.v5",
    ],
)
def test_load_accepts_every_chronicle_row_contract(
    tmp_path: Path, row_contract: str
) -> None:
    row = consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")
    row["schema_version"] = row_contract
    if row_contract != "ledger.consumer_fact.v1":
        # Later contracts add optional labels and a geography name.
        row["geography"]["name"] = "United States"
        row["dimension_labels"] = {"filing_status": "Filing status"}
    bundle = write_bundle(tmp_path / "bundle", [row], with_manifest=False)
    facts, _ = load_consumer_rows(bundle)
    assert [fact.jurisdiction for fact in facts] == ["US"]


def test_load_accepts_facts_only_v2_artifact_manifest(tmp_path: Path) -> None:
    row = consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")
    row["schema_version"] = "chronicle.consumer_fact.v5"
    bundle = write_bundle(tmp_path / "bundle", [row], with_manifest=False)
    facts_path = bundle / "consumer_facts.jsonl"
    (bundle / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "policyengine_ledger.consumer_artifact.v2",
                "consumer_fact_schema_versions": ["chronicle.consumer_fact.v5"],
                "consumer_fact_schema_sha256": "b" * 64,
                "fact_row_count": 1,
                "facts_sha256": hashlib.sha256(facts_path.read_bytes()).hexdigest(),
            }
        )
    )
    facts, metadata = load_consumer_rows(bundle)
    assert len(facts) == 1
    assert metadata["chronicle_commit"] is None
    assert metadata["input_manifest_sha256"] is not None
    compiled = compile_snapshot(bundle, tmp_path / "snapshot")
    assert compiled.manifest["consumer_schema_version"] == "ledger.consumer_fact.v1"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", "policyengine_chronicle.consumer_artifact.v9"),
        ("consumer_fact_schema_versions", ["chronicle.consumer_fact.v9"]),
        ("consumer_fact_schema_versions", "chronicle.consumer_fact.v5"),
    ],
)
def test_load_rejects_unknown_artifact_or_declared_row_contract(
    tmp_path: Path, field: str, value: object
) -> None:
    bundle = write_bundle(
        tmp_path / "bundle",
        [consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")],
    )
    manifest_path = bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest[field] = value
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="schema"):
        load_consumer_rows(bundle)


def test_snapshot_identity_is_unchanged_for_existing_v1_bundles(
    tmp_path: Path,
) -> None:
    # Pinned before the later Chronicle contracts were accepted: an existing
    # v1 bundle keeps its snapshot ID.
    with_manifest = write_bundle(
        tmp_path / "with-manifest",
        [consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")],
    )
    without_manifest = write_bundle(
        tmp_path / "without-manifest",
        [consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")],
        with_manifest=False,
    )
    assert (
        compile_snapshot(with_manifest, tmp_path / "s1").manifest["snapshot_id"]
        == "chronicle-c54f660e871ad58219c06d0f"
    )
    assert (
        compile_snapshot(without_manifest, tmp_path / "s2").manifest["snapshot_id"]
        == "chronicle-c51ad9104e9857d654192475"
    )


def test_load_rejects_unknown_consumer_schema(tmp_path: Path) -> None:
    row = consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")
    row["schema_version"] = "ledger.consumer_fact.v2"
    bundle = write_bundle(tmp_path / "bundle", [row], with_manifest=False)
    with pytest.raises(ValueError, match="schema"):
        load_consumer_rows(bundle)


def test_load_rejects_duplicate_aggregate_fact_keys(tmp_path: Path) -> None:
    row = consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")
    bundle = write_bundle(tmp_path / "bundle", [row, deepcopy(row)], with_manifest=False)
    with pytest.raises(ValueError, match="duplicate"):
        load_consumer_rows(bundle)


def test_load_rejects_manifest_hash_mismatch(tmp_path: Path) -> None:
    bundle = write_bundle(
        tmp_path / "bundle",
        [consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")],
    )
    manifest_path = bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["facts_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="hash"):
        load_consumer_rows(bundle)


def test_compile_snapshot_writes_immutable_catalog(tmp_path: Path) -> None:
    bundle = write_bundle(
        tmp_path / "bundle",
        [consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa")],
    )
    output = tmp_path / "snapshot"
    compiled = compile_snapshot(bundle, output)
    assert compiled.manifest["fact_count"] == 1
    assert compiled.manifest["snapshot_id"].startswith("chronicle-")
    assert (output / "facts.jsonl").exists()
    assert json.loads((output / "catalog_summary.json").read_text())["by_source"] == {
        "irs_soi": 1
    }
    with pytest.raises(FileExistsError):
        compile_snapshot(bundle, output)


def test_snapshot_diff_reports_values_additions_removals_and_key_churn(tmp_path: Path) -> None:
    old_a = consumer_row("ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa", value=100)
    old_b = consumer_row(
        "ledger.aggregate_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb",
        semantic_key="ledger.semantic_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb",
        value=50,
    )
    new_a = deepcopy(old_a)
    new_a["value"] = 125
    churned_b = deepcopy(old_b)
    churned_b["aggregate_fact_key"] = "ledger.aggregate_fact.v2:cccccccccccccccccccccccc"
    added = consumer_row(
        "ledger.aggregate_fact.v2:dddddddddddddddddddddddd",
        semantic_key="ledger.semantic_fact.v2:dddddddddddddddddddddddd",
        value=10,
    )
    old = write_bundle(tmp_path / "old", [old_a, old_b], with_manifest=False)
    new = write_bundle(tmp_path / "new", [new_a, churned_b, added], with_manifest=False)
    old_snapshot = compile_snapshot(old, tmp_path / "old-snapshot")
    new_snapshot = compile_snapshot(new, tmp_path / "new-snapshot")
    result = diff_snapshots(old_snapshot.output_path, new_snapshot.output_path)
    assert result.changed_values == (old_a["aggregate_fact_key"],)
    assert result.changed_definitions == ()
    assert result.key_churn == (
        (
            old_b["semantic_fact_key"],
            old_b["aggregate_fact_key"],
            churned_b["aggregate_fact_key"],
        ),
    )
    assert added["aggregate_fact_key"] in result.added
    assert old_b["aggregate_fact_key"] not in result.removed


def test_snapshot_diff_disambiguates_repeated_semantic_keys_for_key_churn(
    tmp_path: Path,
) -> None:
    semantic = "ledger.semantic_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa"
    old_state = consumer_row(
        "ledger.aggregate_fact.v2:aaaaaaaaaaaaaaaaaaaaaaaa",
        semantic_key=semantic,
        geography_level="state",
        geography_id="0400000US06",
    )
    country = consumer_row(
        "ledger.aggregate_fact.v2:bbbbbbbbbbbbbbbbbbbbbbbb",
        semantic_key=semantic,
    )
    new_state = deepcopy(old_state)
    new_state["aggregate_fact_key"] = "ledger.aggregate_fact.v2:cccccccccccccccccccccccc"
    old = compile_snapshot(
        write_bundle(tmp_path / "old-duplicate", [old_state, country], with_manifest=False),
        tmp_path / "old-duplicate-snapshot",
    )
    new = compile_snapshot(
        write_bundle(tmp_path / "new-duplicate", [country, new_state], with_manifest=False),
        tmp_path / "new-duplicate-snapshot",
    )
    result = diff_snapshots(old.output_path, new.output_path)
    assert result.key_churn == (
        (
            semantic,
            old_state["aggregate_fact_key"],
            new_state["aggregate_fact_key"],
        ),
    )
