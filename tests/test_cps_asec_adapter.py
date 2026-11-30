from __future__ import annotations

import copy
import csv
import dataclasses
import hashlib
import importlib.util
import json
import re
import zipfile
from decimal import Decimal
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from evaluation_harness.adapters.cps_asec import (
    AGE_CODES,
    AGGREGATE_SCHEMA,
    GEOGRAPHIES,
    HFDVAL_NOT_ALLOCATED_ALTERNATIVE,
    HFDVAL_NOT_ALLOCATED_DEFINITION,
    HOUSEHOLD_COLUMNS,
    PERSON_COLUMNS,
    RELEASES,
    REPLICATE_COLUMNS,
    STATE_FIPS_CODES,
    STATE_GEOIDS,
    STATISTICS,
    US_GEOID,
    CPSASECMember,
    CPSASECRelease,
    CPSASECRunner,
    aggregate_grid,
    build_cps_asec_aggregates,
    estimate_with_sdr,
    execute_cps_asec,
    select_age_codes,
)
from evaluation_harness.contracts import (
    AggregateQuery,
    FactContract,
    SourceType,
    TypedPeriod,
)
from evaluation_harness.execution import RunGroup, build_run_groups
from evaluation_harness.mappings import MappingRegistry
from evaluation_harness.planner import CapabilityPlanner, EvaluationSourceManifest


BASE = RELEASES[2026]
SOURCE_ID = BASE.source_id
CALIFORNIA = "0400000US06"
NEW_YORK = "0400000US36"
ALABAMA = "0400000US01"
# Replicate r = 1..160 moves the full-sample weight by +delta (odd r) or -delta
# (even r), so a cell whose records share one pattern has SE = 2 * sum(delta * value).
SIGNS = (0, *(1 if replicate % 2 else -1 for replicate in range(1, 161)))
PERSON_DEFAULTS = {name: 0 for name in PERSON_COLUMNS} | {
    "NOW_CAID": 2,
    "NOW_MCAID": 2,
    "NOW_PCHIP": 2,
    "MRK": 2,
}


def _household(sequence: int, state: int, weight: int, **values: int) -> dict[str, int]:
    return {
        "H_IDNUM": 9_000 + sequence,
        "H_SEQ": sequence,
        "H_HHTYPE": 1,
        "HSUP_WGT": weight,
        "GESTFIPS": state,
        "HFOODSP": 2,
        "HFDVAL": 0,
        "HFOODNO": 0,
        "HFOODMO": 0,
        "I_HFDVAL": 0,
        "I_HFOODS": 0,
        **values,
    }


def _add_person(
    dataset: dict[str, list[dict]],
    household: int,
    position: int,
    relationship: int,
    age: int,
    weight: int,
    delta: float,
    **values: int,
) -> None:
    dataset["persons"].append(
        {
            "PERIDNUM": household * 100 + position,
            **PERSON_DEFAULTS,
            "PH_SEQ": household,
            "PPPOS": position,
            "PERRP": relationship,
            "A_AGE": age,
            "MARSUPWT": weight,
            **values,
        }
    )
    full = weight / 100
    dataset["replicates"].append(
        {
            "PPPOS": position,
            "h_seq": household,
            **{f"pwwgt{index}": full + SIGNS[index] * delta for index in range(161)},
        }
    )


def _dataset() -> dict[str, list[dict]]:
    dataset: dict[str, list[dict]] = {"households": [], "persons": [], "replicates": []}
    for state in STATE_FIPS_CODES:
        dataset["households"].append(_household(state, state, 100_000))
        _add_person(dataset, state, 41, 41, 30, 100_000, 0.0)
    # California SNAP household, not allocated.
    dataset["households"].append(
        _household(101, 6, 150_025, HFOODSP=1, HFDVAL=1201, HFOODNO=3, HFOODMO=12)
    )
    _add_person(
        dataset, 101, 41, 40, 40, 150_025, 0.5,
        WSAL_VAL=50_000, SEMP_VAL=-2_000, FRSE_VAL=300,
        NOW_CAID=1, NOW_MCAID=1, MRK=1, PAW_TYP=1, PAW_MON=12,
    )
    _add_person(
        dataset, 101, 42, 42, 80, 200_000, 1.0,
        SS_VAL=15_000, SSI_VAL=3_000, PAW_TYP=2, PAW_MON=6,
    )
    _add_person(dataset, 101, 43, 48, 5, 120_000, 0.25, NOW_PCHIP=1, NOW_MCAID=1)
    # New York SNAP households, amounts allocated.
    dataset["households"].append(
        _household(102, 36, 80_050, HFOODSP=1, HFDVAL=600, HFOODNO=1, HFOODMO=6, I_HFDVAL=1)
    )
    _add_person(
        dataset, 102, 41, 41, 85, 80_050, 0.5,
        SSI_VAL=5_000, PAW_TYP=3, PAW_MON=4,
        INT_VAL=120, DIV_VAL=75, UC_VAL=900, VET_VAL=1_200,
    )
    dataset["households"].append(
        _household(
            103, 36, 50_000, HFOODSP=1, HFDVAL=300, HFOODNO=2, HFOODMO=3,
            I_HFDVAL=1, I_HFOODS=1,
        )
    )
    _add_person(dataset, 103, 41, 40, 64, 50_000, 0.0)
    # Alabama SNAP household whose receipt (not amount) was allocated.
    dataset["households"].append(
        _household(104, 1, 100_000, HFOODSP=1, HFDVAL=100, HFOODNO=1, HFOODMO=1, I_HFOODS=1)
    )
    _add_person(dataset, 104, 41, 40, 50, 100_000, 0.0)
    # Type A non-interview: outside the universe, no persons.
    dataset["households"].append(
        _household(200, 6, 0, H_HHTYPE=2, HFOODSP=0)
    )
    # The replicate file is not in person order: the builder must join by key.
    dataset["replicates"].reverse()
    return dataset


def _write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def _write_zip(path: Path, dataset: dict[str, list[dict]]) -> Path:
    scratch = path.parent / f"{path.stem}-members"
    scratch.mkdir()
    members = {
        BASE.household.filename: (dataset["households"], ["H_IDNUM", *HOUSEHOLD_COLUMNS]),
        BASE.person.filename: (dataset["persons"], ["PERIDNUM", *PERSON_COLUMNS]),
        BASE.replicate.filename: (
            dataset["replicates"],
            ["PPPOS", "h_seq", *(f"pwwgt{index}" for index in range(161))],
        ),
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename, (rows, columns) in members.items():
            member_path = scratch / filename
            _write_csv(member_path, rows, columns)
            archive.write(member_path, arcname=filename)
    return path


def _release_for_zip(path: Path) -> CPSASECRelease:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with zipfile.ZipFile(path) as archive:
        def member(template: CPSASECMember) -> CPSASECMember:
            payload = archive.read(template.filename)
            return CPSASECMember(
                filename=template.filename,
                sha256=hashlib.sha256(payload).hexdigest(),
                record_count=payload.count(b"\n") - 1,
            )

        return dataclasses.replace(
            BASE,
            zip_filename=path.name,
            zip_sha256=digest,
            household=member(BASE.household),
            person=member(BASE.person),
            replicate=member(BASE.replicate),
        )


def _build(tmp_path: Path, dataset: dict[str, list[dict]]) -> tuple[Path, CPSASECRelease]:
    archive = _write_zip(tmp_path / "asecpub26csv.zip", dataset)
    release = _release_for_zip(archive)
    output = tmp_path / "cps_asec_2026.parquet"
    build_cps_asec_aggregates(release, archive, output)
    return output, release


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, CPSASECRelease]:
    return _build(tmp_path_factory.mktemp("cps_asec"), _dataset())


@pytest.fixture
def runner(built: tuple[Path, CPSASECRelease]) -> CPSASECRunner:
    path, release = built
    return CPSASECRunner(path, release)


def _group(entity: str, **overrides: object) -> RunGroup:
    arguments: dict[str, object] = {
        "source_id": SOURCE_ID,
        "population_period": "calendar_year:2025",
        "policy_period": None,
        "geography_method": "asec_state_or_country",
        "entity": entity,
        "fact_keys": ("fact",),
        "required_variables": ("__geography__",),
    }
    arguments.update(overrides)
    return RunGroup(**arguments)


def _query(
    statistic: str,
    geography: str,
    *,
    weight: str = "HSUP_WGT",
    extra: tuple[dict, ...] = (),
    operation: str = "weighted_sum",
    denominator: str | None = None,
) -> AggregateQuery:
    return AggregateQuery(
        operation=operation,
        value_expression=statistic,
        weight=weight,
        constraints=({"dimension": "__geography__", "value": geography}, *extra),
        denominator_expression=denominator,
    )


def _age(operator: str, value: object) -> dict:
    return {"variable": "age", "operator": operator, "value": value, "unit": "years"}


def _estimate(runner: CPSASECRunner, entity: str, query: AggregateQuery):
    return estimate_with_sdr(query, runner.prepare(_group(entity)))


# ---------------------------------------------------------------------------
# Registry


def test_registry_pins_both_releases() -> None:
    assert sorted(RELEASES) == [2025, 2026]
    current = RELEASES[2026]
    assert current.source_id == "census_cps_asec_2026"
    assert current.dataset_version == "census-cps-asec-2026-public-use-csv@2026-07-27"
    assert current.population_period == "calendar_year:2025"
    assert current.zip_sha256 == (
        "fe819d0d2fc4470c282e76c247b8aa8b6054811619730307e9f2fe6186707d93"
    )
    assert current.household.sha256.startswith("e5e1ab43")
    assert current.person.sha256.startswith("f7892069")
    assert current.replicate.sha256.startswith("e445fab5")
    assert (current.household.record_count, current.person.record_count) == (
        88_026,
        134_729,
    )
    assert current.replicate.record_count == current.person.record_count
    prior = RELEASES[2025]
    assert prior.source_id == "census_cps_asec_2025"
    assert prior.population_period == "calendar_year:2024"
    assert prior.dataset_version == "census-cps-asec-2025-public-use-csv@2025-07-28"
    assert prior.zip_sha256.startswith("318845a2")
    assert prior.household.sha256.startswith("b5b7351d")
    assert prior.replicate.record_count == prior.person.record_count == 142_125
    for release in RELEASES.values():
        assert release.replicate_count == 160
        assert release.sdr_factor == Decimal("0.025")
        with pytest.raises(dataclasses.FrozenInstanceError):
            release.source_id = "other"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Builder


def test_builder_writes_long_table_and_manifest(built: tuple[Path, CPSASECRelease]) -> None:
    path, release = built
    manifest = json.loads(path.with_suffix(".manifest.json").read_text())
    table = pq.read_table(path)

    assert manifest["schema_version"] == AGGREGATE_SCHEMA
    assert manifest["release"] == 2026
    assert manifest["source_id"] == SOURCE_ID
    assert manifest["dataset_version"] == BASE.dataset_version
    assert manifest["output_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert manifest["inputs"]["zip"]["sha256"] == release.zip_sha256
    assert manifest["inputs"]["members"]["person"]["record_count"] == 57
    assert manifest["universe"] == {
        "household": "H_HHTYPE == 1 and HSUP_WGT > 0",
        "person": "persons of universe households (PH_SEQ == H_SEQ)",
        "household_count": 55,
        "person_count": 57,
        "persons_outside_universe": 0,
    }
    assert manifest["joins"]["person_replicate"]["row_order_differs"] is True
    assert manifest["replicate_method"]["variance_factor"] == "4/160"
    assert manifest["invariant_checks"]["gestfips_codes"]["count"] == 51
    assert manifest["invariant_checks"]["hsup_wgt_equals_reference_person_marsupwt"][
        "mismatches"
    ] == 0
    assert set(manifest["statistics"]) == {spec.name for spec in STATISTICS}
    assert manifest["statistics"]["SNAP_PERSON_MONTHS"]["point_denominator"] == 1200
    assert manifest["statistics"]["TANF_PERSON_MONTHS"]["point_denominator"] == 1200
    assert manifest["statistics"]["HFDVAL"]["point_denominator"] == 100
    assert {
        name for name, spec in manifest["statistics"].items() if spec["age_grain"]
    } == {"PERSONS", "SSI_RECIPIENTS"}
    assert manifest["diagnostics"]["hfdval_not_allocated_definitions"] == {
        "kept": HFDVAL_NOT_ALLOCATED_DEFINITION,
        "national_point_cents": {
            HFDVAL_NOT_ALLOCATED_DEFINITION: 180_180_025,
            HFDVAL_NOT_ALLOCATED_ALTERNATIVE: 190_180_025,
        },
    }

    statistic_count = len(STATISTICS)
    assert table.num_rows == manifest["row_count"] == (
        statistic_count * len(GEOGRAPHIES) + 2 * len(GEOGRAPHIES) * len(AGE_CODES)
    )
    assert table.column_names[:6] == [
        "entity",
        "statistic",
        "__geography__",
        "age",
        "point",
        "record_count",
    ]
    assert table.column_names[6:] == list(REPLICATE_COLUMNS)
    assert str(table.schema.field("age").type) == "int16"
    assert str(table.schema.field("point").type) == "int64"
    assert all(str(table.schema.field(name).type) == "double" for name in REPLICATE_COLUMNS)


def test_builder_national_rows_equal_sum_of_state_rows(
    built: tuple[Path, CPSASECRelease],
) -> None:
    rows = pq.read_table(built[0]).to_pylist()
    cells: dict[tuple[str, int], dict[str, dict]] = {}
    for row in rows:
        cells.setdefault((row["statistic"], row["age"]), {})[row["__geography__"]] = row
    for (statistic, age), by_geography in cells.items():
        assert set(by_geography) == set(GEOGRAPHIES), (statistic, age)
        states = [by_geography[geoid] for geoid in STATE_GEOIDS]
        national = by_geography[US_GEOID]
        assert national["point"] == sum(row["point"] for row in states)
        assert national["record_count"] == sum(row["record_count"] for row in states)
        for name in REPLICATE_COLUMNS:
            assert national[name] == pytest.approx(
                sum(row[name] for row in states), rel=1e-12, abs=1e-9
            )
    persons = {
        row["age"]: row["point"]
        for row in rows
        if row["statistic"] == "PERSONS" and row["__geography__"] == US_GEOID
    }
    assert persons[-1] == sum(value for age, value in persons.items() if age >= 0)


def test_builder_household_and_person_points_are_exact(
    built: tuple[Path, CPSASECRelease],
) -> None:
    rows = {
        (row["statistic"], row["__geography__"], row["age"]): row
        for row in pq.read_table(built[0]).to_pylist()
    }
    assert rows[("HFDVAL", CALIFORNIA, -1)]["point"] == 1201 * 150_025
    assert rows[("HFDVAL", US_GEOID, -1)]["point"] == (
        1201 * 150_025 + 600 * 80_050 + 300 * 50_000 + 100 * 100_000
    )
    assert rows[("HFDVAL", US_GEOID, -1)]["record_count"] == 4
    assert rows[("HFDVAL_NOT_ALLOCATED", US_GEOID, -1)]["point"] == 1201 * 150_025
    assert rows[("SNAP_PERSON_MONTHS", CALIFORNIA, -1)]["point"] == 36 * 150_025
    assert rows[("HOUSEHOLDS", CALIFORNIA, -1)]["point"] == 100_000 + 150_025
    assert rows[("PERSONS", CALIFORNIA, 80)]["point"] == 200_000
    assert rows[("PERSONS", NEW_YORK, 85)]["point"] == 80_050
    assert rows[("PROPRIETOR_VAL", CALIFORNIA, -1)]["point"] == -1_700 * 150_025
    assert rows[("TANF_PERSON_MONTHS", US_GEOID, -1)]["point"] == (
        12 * 150_025 + 4 * 80_050
    )
    # Household replicates use the reference person's pwwgt, not other members'.
    assert rows[("HFDVAL", CALIFORNIA, -1)]["rep_0"] == pytest.approx(1201 * 1500.25)
    assert rows[("HFDVAL", CALIFORNIA, -1)]["rep_1"] == pytest.approx(1201 * 1500.75)
    # Month-weighted replicates are stored in estimate units (divided by 12).
    assert rows[("SNAP_PERSON_MONTHS", CALIFORNIA, -1)]["rep_0"] == pytest.approx(
        36 * 1500.25 / 12
    )


def test_builder_refuses_inputs_that_differ_from_the_registry(tmp_path: Path) -> None:
    archive = _write_zip(tmp_path / "asecpub26csv.zip", _dataset())
    release = _release_for_zip(archive)

    with pytest.raises(ValueError, match="does not match the release registry"):
        build_cps_asec_aggregates(BASE, archive, tmp_path / "real.parquet")
    wrong_member = dataclasses.replace(
        release, person=dataclasses.replace(release.person, sha256="0" * 64)
    )
    with pytest.raises(ValueError, match="pppub26.csv sha256 .* does not match"):
        build_cps_asec_aggregates(wrong_member, archive, tmp_path / "member.parquet")
    wrong_count = dataclasses.replace(
        release, household=dataclasses.replace(release.household, record_count=1)
    )
    with pytest.raises(ValueError, match="registry expects 1"):
        build_cps_asec_aggregates(wrong_count, archive, tmp_path / "count.parquet")
    assert not list(tmp_path.glob("*.parquet"))


def test_builder_refuses_existing_output(built: tuple[Path, CPSASECRelease]) -> None:
    path, release = built
    with pytest.raises(FileExistsError):
        build_cps_asec_aggregates(release, path.parent / "asecpub26csv.zip", path)


def _mutated(mutate) -> dict[str, list[dict]]:
    dataset = copy.deepcopy(_dataset())
    mutate(dataset)
    return dataset


def _drop_replicate(dataset: dict[str, list[dict]]) -> None:
    orphan = dataset["replicates"].pop()
    dataset["replicates"].append({**orphan, "h_seq": 999})


def _duplicate_replicate(dataset: dict[str, list[dict]]) -> None:
    dataset["replicates"][0] = {**dataset["replicates"][1]}


def _hsup_mismatch(dataset: dict[str, list[dict]]) -> None:
    dataset["households"][-2]["HSUP_WGT"] += 1


def _two_reference_people(dataset: dict[str, list[dict]]) -> None:
    for person in dataset["persons"]:
        if person["PH_SEQ"] == 101 and person["PPPOS"] == 42:
            person["PERRP"] = 40


def _missing_state(dataset: dict[str, list[dict]]) -> None:
    dataset["households"] = [
        household for household in dataset["households"] if household["GESTFIPS"] != 56
    ]
    dataset["persons"] = [person for person in dataset["persons"] if person["PH_SEQ"] != 56]
    dataset["replicates"] = [row for row in dataset["replicates"] if row["h_seq"] != 56]


def _undocumented_code(dataset: dict[str, list[dict]]) -> None:
    dataset["persons"][0]["A_AGE"] = 82


def _pwwgt0_mismatch(dataset: dict[str, list[dict]]) -> None:
    dataset["replicates"][0]["pwwgt0"] += 5


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (_drop_replicate, "not one-to-one"),
        (_duplicate_replicate, r"\(h_seq, PPPOS\) keys are not unique"),
        (_hsup_mismatch, "HSUP_WGT does not equal the reference person's MARSUPWT"),
        (_two_reference_people, "exactly one reference person"),
        (_missing_state, "exactly the 51 GESTFIPS codes"),
        (_undocumented_code, "undocumented A_AGE codes"),
        (_pwwgt0_mismatch, "pwwgt0 does not equal MARSUPWT / 100"),
    ],
)
def test_builder_fails_closed_on_broken_invariants(
    tmp_path: Path, mutate, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _build(tmp_path, _mutated(mutate))
    assert not (tmp_path / "cps_asec_2026.parquet").exists()


# ---------------------------------------------------------------------------
# SDR estimates


def test_household_sdr_values_are_hand_computed(runner: CPSASECRunner) -> None:
    california = _estimate(runner, "household", _query("HFDVAL", CALIFORNIA))
    assert california.estimate == Decimal("1801800.25")
    assert str(california.estimate) == "1801800.25"
    assert california.standard_error == Decimal("1201")
    assert california.margin_of_error_90 == Decimal("1975.645")

    new_york = _estimate(runner, "household", _query("HFDVAL", NEW_YORK))
    assert new_york.estimate == Decimal("630300")
    assert new_york.standard_error == Decimal("600")

    national = _estimate(runner, "household", _query("HFDVAL", US_GEOID))
    assert national.estimate == Decimal("2532100.25")
    assert national.standard_error == Decimal("1801")

    households = _estimate(runner, "household", _query("__ones__", US_GEOID))
    assert households.estimate == Decimal("54800.75")
    assert households.standard_error == Decimal("2")

    snap = _estimate(runner, "household", _query("SNAP_HOUSEHOLDS", NEW_YORK))
    assert snap.estimate == Decimal("1300.5")


def test_month_weighted_statistics_divide_by_1200(runner: CPSASECRunner) -> None:
    california = _estimate(runner, "household", _query("SNAP_PERSON_MONTHS", CALIFORNIA))
    assert california.estimate == Decimal("4500.75")
    assert float(california.standard_error) == pytest.approx(3.0, abs=1e-6)

    national = _estimate(runner, "household", _query("SNAP_PERSON_MONTHS", US_GEOID))
    assert national.estimate == Decimal(6_281_200) / Decimal(1200)

    tanf = _estimate(
        runner,
        "person",
        _query("TANF_PERSON_MONTHS", CALIFORNIA, weight="MARSUPWT"),
    )
    # PAW_TYP 1 (TANF/AFDC) counts; the PAW_TYP 2 (other) person does not.
    assert tanf.estimate == Decimal("1500.25")
    national_tanf = _estimate(
        runner, "person", _query("TANF_PERSON_MONTHS", US_GEOID, weight="MARSUPWT")
    )
    # PAW_TYP 3 (both) counts too.
    assert national_tanf.estimate == Decimal(12 * 150_025 + 4 * 80_050) / Decimal(1200)


def test_person_statistics_use_person_weights(runner: CPSASECRunner) -> None:
    persons = _estimate(runner, "person", _query("__ones__", US_GEOID, weight="MARSUPWT"))
    assert persons.estimate == Decimal("58000.75")
    assert persons.standard_error == Decimal("4.5")

    wages = _estimate(runner, "person", _query("WSAL_VAL", CALIFORNIA, weight="MARSUPWT"))
    assert wages.estimate == Decimal("75012500")
    assert wages.standard_error == Decimal("50000")

    proprietors = _estimate(
        runner, "person", _query("PROPRIETOR_VAL", CALIFORNIA, weight="MARSUPWT")
    )
    assert proprietors.estimate == Decimal("-2550425")

    medicaid = _estimate(
        runner, "person", _query("NOW_MCAID_YES", CALIFORNIA, weight="MARSUPWT")
    )
    assert medicaid.estimate == Decimal("2700.25")
    marketplace = _estimate(runner, "person", _query("MRK_YES", CALIFORNIA, weight="MARSUPWT"))
    assert marketplace.estimate == Decimal("1500.25")

    with pytest.raises(ValueError, match="require the MARSUPWT weight"):
        _estimate(runner, "person", _query("WSAL_VAL", CALIFORNIA, weight="HSUP_WGT"))
    with pytest.raises(ValueError, match="require the HSUP_WGT weight"):
        _estimate(runner, "household", _query("HFDVAL", CALIFORNIA, weight="MARSUPWT"))
    with pytest.raises(ValueError, match="not a CPS ASEC household statistic"):
        _estimate(runner, "household", _query("WSAL_VAL", CALIFORNIA))
    with pytest.raises(ValueError, match="not a CPS ASEC person statistic"):
        _estimate(runner, "person", _query("HFDVAL", CALIFORNIA, weight="MARSUPWT"))


def test_age_constraints_select_age_grain_rows(runner: CPSASECRunner) -> None:
    def persons(geography: str, *constraints: dict):
        return _estimate(
            runner,
            "person",
            _query("PERSONS", geography, weight="MARSUPWT", extra=constraints),
        )

    working_age = persons(CALIFORNIA, _age(">=", 18), _age("<", 65))
    assert working_age.estimate == Decimal("2500.25")
    assert working_age.standard_error == Decimal("1")
    eighty_to_84 = persons(CALIFORNIA, _age("gte", 80), _age("lt", 85))
    assert eighty_to_84.estimate == Decimal("2000")
    assert eighty_to_84.standard_error == Decimal("2")
    oldest = persons(US_GEOID, _age("gte", 85))
    assert oldest.estimate == Decimal("800.5")
    assert oldest.standard_error == Decimal("1")
    everyone = persons(US_GEOID, _age("gte", 0))
    assert everyone.estimate == persons(US_GEOID).estimate == Decimal("58000.75")

    recipients = _estimate(
        runner,
        "person",
        _query("SSI_RECIPIENTS", US_GEOID, weight="MARSUPWT", extra=(_age(">=", 65),)),
    )
    assert recipients.estimate == Decimal("2800.5")
    assert recipients.standard_error == Decimal("3")

    with pytest.raises(ValueError, match="has no age grain"):
        _estimate(
            runner,
            "person",
            _query("WSAL_VAL", CALIFORNIA, weight="MARSUPWT", extra=(_age(">=", 18),)),
        )


@pytest.mark.parametrize(
    "constraints",
    [
        (_age("lt", 82),),
        (_age("gte", 80), _age("lt", 83)),
        (_age("eq", 80),),
        (_age("gte", 90),),
        (_age("gte", 85), _age("lt", 90)),
        (_age("in", [80, 81, 82]),),
    ],
)
def test_age_bounds_that_split_a_top_code_are_refused(
    runner: CPSASECRunner, constraints: tuple[dict, ...]
) -> None:
    with pytest.raises(ValueError, match="splits top-coded A_AGE code"):
        _estimate(
            runner,
            "person",
            _query("PERSONS", CALIFORNIA, weight="MARSUPWT", extra=constraints),
        )


def test_select_age_codes_keeps_whole_codes() -> None:
    assert select_age_codes([_age("gte", 80)]) == (80, 85)
    assert select_age_codes([_age("gte", 65), _age("lt", 80)]) == tuple(range(65, 80))
    assert select_age_codes([_age("in", [80, 81, 82, 83, 84])]) == (80,)
    with pytest.raises(ValueError, match="select no A_AGE codes"):
        select_age_codes([_age("lt", 0)])
    with pytest.raises(ValueError, match="unsupported CPS ASEC age constraint operator"):
        select_age_codes([_age("between", 3)])
    with pytest.raises(ValueError, match="not numeric"):
        select_age_codes([_age("gte", "old")])


@pytest.mark.parametrize(
    "constraints",
    [
        pytest.param((_age("lte", 130),), id="age<=130"),
        pytest.param((_age("lte", 200),), id="age<=200"),
        pytest.param((_age("lte", 130.5),), id="age<=130.5"),
        pytest.param((_age("ne", 131),), id="age!=131"),
        pytest.param((_age("ne", 200),), id="age!=200"),
        pytest.param((_age("gte", 85), _age("lte", 130)), id="85<=age<=130"),
        pytest.param((_age("in", list(range(85, 131))),), id="age-in-85..130"),
        pytest.param((_age("gt", 130),), id="age>130"),
    ],
)
def test_bounds_at_any_age_split_the_open_85_plus_code(
    constraints: tuple[dict, ...],
) -> None:
    # Each is true for some ages >= 85 and false for others, however far above 85.
    with pytest.raises(ValueError, match=r"splits top-coded A_AGE code 85 \(ages 85\+\)"):
        select_age_codes(constraints)


def test_the_open_85_plus_code_is_selected_only_whole() -> None:
    assert select_age_codes([_age("gte", 85)]) == (85,)
    assert select_age_codes([_age("gte", 80)]) == (80, 85)
    assert select_age_codes([_age("lt", 80)]) == tuple(range(80))
    assert select_age_codes([_age("lte", 84)]) == tuple(range(81))
    assert select_age_codes([_age("lt", 85), _age("ne", 300)]) == tuple(range(81))
    for constraints in (
        [_age("gte", 90)],
        [_age("in", [85, 200])],
        [_age("lte", 85.5)],
    ):
        with pytest.raises(ValueError, match="splits top-coded A_AGE code 85"):
            select_age_codes(constraints)


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_age_bounds_must_be_finite(value: float) -> None:
    with pytest.raises(ValueError, match="not a finite number"):
        select_age_codes([_age("lte", value)])


@pytest.mark.parametrize(
    ("query", "message"),
    [
        (_query("HFDVAL", "0400000US72"), "unknown CPS ASEC geography"),
        (_query("HFDVAL", "0500000US06001"), "unknown CPS ASEC geography"),
        (
            AggregateQuery(operation="weighted_sum", value_expression="HFDVAL", weight="HSUP_WGT"),
            "exactly one __geography__",
        ),
        (
            _query("HFDVAL", CALIFORNIA, extra=({"dimension": "__geography__", "value": NEW_YORK},)),
            "exactly one __geography__",
        ),
        (_query("HFDVAL", CALIFORNIA, operation="weighted_mean"), "weighted sums only"),
        (_query("HFDVAL", CALIFORNIA, operation="weighted_count"), "weighted sums only"),
        (_query("HFDVAL", CALIFORNIA, denominator="HOUSEHOLDS"), "denominators"),
        (
            _query("HFDVAL", CALIFORNIA, extra=({"dimension": "snap_status", "value": "yes"},)),
            "unsupported CPS ASEC dimension",
        ),
        (
            _query(
                "HFDVAL",
                CALIFORNIA,
                extra=({"variable": "household_size", "operator": "gte", "value": 2},),
            ),
            "unsupported CPS ASEC constraint variable",
        ),
        (_query("HFDVAL", CALIFORNIA, extra=({"role": "filter"},)), "unsupported CPS ASEC constraint"),
    ],
)
def test_executor_refuses_unsupported_queries(
    runner: CPSASECRunner, query: AggregateQuery, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _estimate(runner, "household", query)


def test_domain_constraints_are_ignored(runner: CPSASECRunner) -> None:
    plain = _estimate(runner, "household", _query("HFDVAL", CALIFORNIA))
    with_domain = _estimate(
        runner,
        "household",
        _query(
            "HFDVAL",
            CALIFORNIA,
            extra=({"domain": "supplemental_nutrition_assistance_program"},),
        ),
    )
    assert with_domain == plain


# ---------------------------------------------------------------------------
# Runner guards


def _rewrite_manifest(path: Path, **changes: object) -> None:
    manifest_path = path.with_suffix(".manifest.json")
    manifest = json.loads(manifest_path.read_text())
    manifest.update(changes)
    manifest_path.write_text(json.dumps(manifest))


@pytest.fixture
def private_copy(built: tuple[Path, CPSASECRelease], tmp_path: Path) -> tuple[Path, CPSASECRelease]:
    path, release = built
    copy_path = tmp_path / path.name
    copy_path.write_bytes(path.read_bytes())
    copy_path.with_suffix(".manifest.json").write_text(
        path.with_suffix(".manifest.json").read_text()
    )
    return copy_path, release


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"schema_version": "evaluation_harness.cps_asec_aggregate.v0"}, "manifest schema"),
        ({"release": 2025}, "is not the requested 2026 release"),
        ({"source_id": "census_cps_asec_2025"}, "source id"),
        ({"dataset_version": "census-cps-asec-2026-public-use-csv@2026-01-01"}, "dataset version"),
        ({"output_sha256": "0" * 64}, "hash does not match"),
        ({"row_count": 1}, "row count does not match"),
        ({"inputs": {"zip": {"sha256": "0" * 64}, "members": {}}}, "inputs do not match"),
    ],
)
def test_runner_verifies_its_manifest(
    private_copy: tuple[Path, CPSASECRelease], changes: dict, message: str
) -> None:
    path, release = private_copy
    _rewrite_manifest(path, **changes)
    with pytest.raises(ValueError, match=message):
        CPSASECRunner(path, release)


@pytest.mark.parametrize(
    ("role", "change"),
    [
        pytest.param("person", {"record_count": 58}, id="person-record-count"),
        pytest.param("replicate", {"record_count": 0}, id="replicate-record-count"),
        pytest.param("household", {"filename": "hhpub25.csv"}, id="household-filename"),
        pytest.param("household", {"columns": 10}, id="extra-member-field"),
    ],
)
def test_runner_refuses_member_records_that_differ_from_the_registry(
    private_copy: tuple[Path, CPSASECRelease], role: str, change: dict
) -> None:
    path, release = private_copy
    inputs = json.loads(path.with_suffix(".manifest.json").read_text())["inputs"]
    member = inputs["members"][role]
    # Only the changed field differs: the member's sha256 still matches.
    assert member["sha256"] == release.members[role].sha256
    assert {**member, **change} != member
    member.update(change)
    _rewrite_manifest(path, inputs=inputs)
    with pytest.raises(ValueError, match="inputs do not match the release registry"):
        CPSASECRunner(path, release)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(
            lambda statistics: statistics["SNAP_PERSON_MONTHS"].update(point_denominator=2400),
            id="snap-persons-denominator-doubled",
        ),
        pytest.param(
            lambda statistics: statistics["PERSONS"].update(age_grain=False),
            id="persons-age-grain",
        ),
        pytest.param(
            lambda statistics: statistics["HFDVAL"].update(definition="HFDVAL"),
            id="hfdval-definition",
        ),
        pytest.param(
            lambda statistics: statistics.pop("TANF_PERSON_MONTHS"),
            id="missing-statistic",
        ),
    ],
)
def test_runner_refuses_statistic_definitions_that_differ_from_the_adapter(
    private_copy: tuple[Path, CPSASECRelease], mutate
) -> None:
    path, release = private_copy
    statistics = json.loads(path.with_suffix(".manifest.json").read_text())["statistics"]
    mutate(statistics)
    _rewrite_manifest(path, statistics=statistics)
    with pytest.raises(ValueError, match="statistic definitions do not match the adapter"):
        CPSASECRunner(path, release)


def test_execution_takes_denominators_from_the_adapter_definitions(
    built: tuple[Path, CPSASECRelease],
) -> None:
    path, release = built
    runner = CPSASECRunner(path, release)
    # input_manifest is a shallow copy, so this reaches the runner's own manifest.
    runner.input_manifest["statistics"]["SNAP_PERSON_MONTHS"]["point_denominator"] = 2400
    snap_persons = _estimate(runner, "household", _query("SNAP_PERSON_MONTHS", CALIFORNIA))
    assert snap_persons.estimate == Decimal("4500.75")


# The inputs blocks of the real 2026 and 2025 sidecars, as the current builder
# wrote them next to the raw aggregates outside the repository.
BUILT_SIDECAR_INPUTS = {
    2026: {
        "members": {
            "household": {
                "filename": "hhpub26.csv",
                "record_count": 88026,
                "sha256": "e5e1ab435f0b5dbdc2ed3cc6ac672b9352e1d0470c8d2cdad16f0b3e1b1b7631",
            },
            "person": {
                "filename": "pppub26.csv",
                "record_count": 134729,
                "sha256": "f78920699bf671cc211cb720ff8c6274392524a22138aedaf9e3954f91ba4334",
            },
            "replicate": {
                "filename": "asec_csv_repwgt_2026.csv",
                "record_count": 134729,
                "sha256": "e445fab5c9ee5274a0a06c7d3b0b1ad22dd7e9279b5033b3430e305ac4abf0ad",
            },
        },
        "zip": {
            "filename": "asecpub26csv.zip",
            "sha256": "fe819d0d2fc4470c282e76c247b8aa8b6054811619730307e9f2fe6186707d93",
        },
    },
    2025: {
        "members": {
            "household": {
                "filename": "hhpub25.csv",
                "record_count": 88932,
                "sha256": "b5b7351d5d4e5d79ff189f1d90096b16b2d4749671c14328ec6474cfe83ce116",
            },
            "person": {
                "filename": "pppub25.csv",
                "record_count": 142125,
                "sha256": "06921fe83fc66c907e6c7b86b82255dc70458ee7d76258fc48297cb34f0c06b5",
            },
            "replicate": {
                "filename": "asec_csv_repwgt_2025.csv",
                "record_count": 142125,
                "sha256": "109034f7c5231a2fa239106335b3a98ff2a9d990720480e0a199c31c12844730",
            },
        },
        "zip": {
            "filename": "asecpub25csv.zip",
            "sha256": "318845a2b5e0034eb2973898de1738f4df0025727de38499e7669cb9c0deef0b",
        },
    },
}


@pytest.mark.parametrize("year", sorted(BUILT_SIDECAR_INPUTS))
def test_runner_accepts_sidecars_as_the_builder_writes_them(
    private_copy: tuple[Path, CPSASECRelease], year: int
) -> None:
    path, _ = private_copy
    release = RELEASES[year]
    _rewrite_manifest(
        path,
        release=year,
        source_id=release.source_id,
        dataset_version=release.dataset_version,
        survey_year=release.survey_year,
        income_year=release.income_year,
        population_period=release.population_period,
        inputs=BUILT_SIDECAR_INPUTS[year],
    )
    manifest = CPSASECRunner(path, year).input_manifest
    assert manifest["inputs"] == BUILT_SIDECAR_INPUTS[year]
    assert manifest["statistics"] == {spec.name: spec.to_manifest() for spec in STATISTICS}


def test_runner_refuses_another_release(built: tuple[Path, CPSASECRelease]) -> None:
    path, _ = built
    with pytest.raises(ValueError, match="is not the requested 2025 release"):
        CPSASECRunner(path, 2025)
    with pytest.raises(ValueError, match="inputs do not match"):
        CPSASECRunner(path, 2026)  # the real registry hashes, not the synthetic zip's
    with pytest.raises(ValueError, match="no registered CPS ASEC release"):
        CPSASECRunner(path, 2024)


def test_runner_refuses_tampered_parquet(private_copy: tuple[Path, CPSASECRelease]) -> None:
    path, release = private_copy
    payload = bytearray(path.read_bytes())
    payload[-20] ^= 0xFF
    path.write_bytes(bytes(payload))
    with pytest.raises(ValueError, match="hash does not match"):
        CPSASECRunner(path, release)


GRID_KEY_COLUMNS = ("entity", "statistic", "__geography__", "age")


def _grid_keys(table: pa.Table) -> list[tuple]:
    return list(zip(*(table[name].to_pylist() for name in GRID_KEY_COLUMNS), strict=True))


def test_builder_writes_exactly_the_adapter_grid(
    built: tuple[Path, CPSASECRelease],
) -> None:
    path, release = built
    keys = _grid_keys(pq.read_table(path, columns=list(GRID_KEY_COLUMNS)))
    assert tuple(keys) == aggregate_grid()
    # 19 all-ages statistics x 52 geographies, plus 2 age-grain statistics x 52
    # geographies x (all ages + 82 A_AGE codes): the row_count that both real
    # sidecars (2025 and 2026) record.
    assert len(aggregate_grid()) == 19 * 52 + 2 * 52 * 83 == 9620
    assert CPSASECRunner(path, release).input_manifest["row_count"] == 9620


def _key_index(table: pa.Table, statistic: str, geography: str, age: int = -1) -> int:
    keys = list(
        zip(
            table["statistic"].to_pylist(),
            table["__geography__"].to_pylist(),
            table["age"].to_pylist(),
            strict=True,
        )
    )
    return keys.index((statistic, geography, age))


def _drop_national_wages(table: pa.Table) -> pa.Table:
    national = _key_index(table, "WSAL_VAL", US_GEOID)
    return table.take([row for row in range(table.num_rows) if row != national])


def _repeat_california_wages(table: pa.Table) -> pa.Table:
    national = _key_index(table, "WSAL_VAL", US_GEOID)
    california = _key_index(table, "WSAL_VAL", CALIFORNIA)
    return table.take(
        [california if row == national else row for row in range(table.num_rows)]
    )


def _move_national_wages_off_grid(table: pa.Table) -> pa.Table:
    national = _key_index(table, "WSAL_VAL", US_GEOID)
    geographies = table["__geography__"].to_pylist()
    geographies[national] = "0400000US72"
    position = table.schema.get_field_index("__geography__")
    field = table.schema.field(position)
    return table.set_column(position, field, pa.array(geographies, type=field.type))


def _drop_age_column(table: pa.Table) -> pa.Table:
    return table.drop_columns(["age"])


NATIONAL_WAGES_KEY = ("person", "WSAL_VAL", US_GEOID, -1)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        pytest.param(
            _drop_national_wages,
            re.escape("has 9619 rows; the adapter's statistic grid has 9620"),
            id="missing-row",
        ),
        pytest.param(
            _repeat_california_wages,
            re.escape(f"statistic grid: 1 missing {[NATIONAL_WAGES_KEY]}, 0 unexpected []"),
            id="repeated-row",
        ),
        pytest.param(
            _move_national_wages_off_grid,
            re.escape(
                f"statistic grid: 1 missing {[NATIONAL_WAGES_KEY]}, 1 unexpected "
                f"{[('person', 'WSAL_VAL', '0400000US72', -1)]}"
            ),
            id="off-grid-row",
        ),
        pytest.param(_drop_age_column, "missing columns: age", id="missing-key-column"),
    ],
)
def test_runner_refuses_an_aggregate_off_the_adapter_grid(
    private_copy: tuple[Path, CPSASECRelease], mutate, message: str
) -> None:
    path, release = private_copy
    table = mutate(pq.read_table(path))
    pq.write_table(table, path)
    # The sidecar agrees with the damaged table (hash and row count), so only
    # the adapter's own grid can show the damage.
    _rewrite_manifest(
        path,
        output_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        row_count=table.num_rows,
    )
    assert pq.ParquetFile(path).metadata.num_rows == table.num_rows
    with pytest.raises(ValueError, match=message):
        CPSASECRunner(path, release)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"source_id": "census_acs_pums_2024"}, "cannot execute"),
        ({"population_period": "calendar_year:2024"}, "pinned to native calendar_year:2025"),
        ({"policy_period": "calendar_year:2025"}, "pinned to native"),
        ({"geography_method": "state_fips"}, "asec_state_or_country"),
        ({"entity": "spm_unit"}, "person and household"),
        ({"required_variables": ("__geography__", "HFDVAL", "HFOODNO")}, "cannot supply: HFOODNO"),
    ],
)
def test_prepare_rejects_undeclared_execution_surfaces(
    runner: CPSASECRunner, overrides: dict, message: str
) -> None:
    arguments = dict(overrides)
    entity = arguments.pop("entity", "household")
    with pytest.raises(ValueError, match=message):
        runner.prepare(_group(entity, **arguments))


def test_prepare_returns_one_entity(runner: CPSASECRunner) -> None:
    household = runner.prepare(
        _group("household", required_variables=("__geography__", "HSUP_WGT", "HFDVAL"))
    )
    person = runner.prepare(
        _group("person", required_variables=("__geography__", "MARSUPWT", "age"))
    )
    assert household.entity == "household" and household.weight == "HSUP_WGT"
    assert person.entity == "person" and person.weight == "MARSUPWT"
    assert set(household.statistics) == {
        spec.name for spec in STATISTICS if spec.entity == "household"
    }
    assert len(household.points) == 5 * len(GEOGRAPHIES)
    assert household.geographies == frozenset(GEOGRAPHIES)
    assert household.model_version is None
    assert household.dataset_version == BASE.dataset_version
    assert np.asarray(household.replicates).shape == (len(household.points), 161)


# ---------------------------------------------------------------------------
# Planner and executor


def _source() -> EvaluationSourceManifest:
    return EvaluationSourceManifest(
        source_id=SOURCE_ID,
        source_type=SourceType.AGGREGATE_DATASET,
        dataset_version=BASE.dataset_version,
        model_version=None,
        jurisdictions=frozenset({"US"}),
        population_period=TypedPeriod.parse("calendar_year:2025"),
        policy_period=None,
        native_fact_periods=frozenset({"calendar_year:2025"}),
        advanced_fact_periods=frozenset(),
        geographies=frozenset({"country", "state"}),
        entities=frozenset({"person", "household"}),
        weights={"person": "MARSUPWT", "household": "HSUP_WGT"},
        geography_methods={
            "country": "asec_state_or_country",
            "state": "asec_state_or_country",
        },
        available=True,
        geography_id_prefixes={"country": (US_GEOID,), "state": STATE_GEOIDS},
    )


def _mappings() -> MappingRegistry:
    return MappingRegistry.from_data(
        {
            "mapping_release": "census-cps-asec-2026-test",
            "mappings": [
                {
                    "mapping_id": "snap-benefits",
                    "chronicle_selector": {
                        "sources": ["usda_snap"],
                        "measures": ["usda_snap.monthly_benefits"],
                        "units": ["usd"],
                        "entities": ["government"],
                    },
                    "execution": "direct",
                    "source_expression": "HFDVAL",
                    "operation": "weighted_sum",
                    "execution_entity": "household",
                    "supported_constraint_domains": [
                        "supplemental_nutrition_assistance_program"
                    ],
                    "calibration_exposure": "external_validation",
                },
                {
                    "mapping_id": "pep-population",
                    "chronicle_selector": {
                        "sources": ["census_pep"],
                        "measures": ["census_pep.resident_population"],
                        "units": ["count"],
                        "entities": ["person"],
                    },
                    "execution": "direct",
                    "source_expression": "__ones__",
                    "operation": "weighted_sum",
                    "required_variables": ["age"],
                    "mapping_quality": "approximate",
                    "supported_constraint_domains": ["resident_population"],
                    "supported_constraint_variables": ["age"],
                    "calibration_exposure": "used_in_imputation_or_reweighting",
                },
            ],
        }
    )


def _fact(
    key: str,
    source: str,
    measure: str,
    unit: str,
    entity: str,
    geography: str,
    domain: str,
    *constraints: dict,
) -> FactContract:
    return FactContract(
        fact_key=key,
        source=source,
        jurisdiction="US",
        period=TypedPeriod.parse("calendar_year:2025"),
        geography_level="country" if geography == US_GEOID else "state",
        geography_id=geography,
        entity=entity,
        measure=measure,
        unit=unit,
        value=Decimal("1"),
        dimensions={},
        universe_constraints=({"domain": domain}, *constraints),
        provenance_class="administrative",
    )


def _snap_fact(key: str, geography: str) -> FactContract:
    return _fact(
        key,
        "usda_snap",
        "usda_snap.monthly_benefits",
        "usd",
        "government",
        geography,
        "supplemental_nutrition_assistance_program",
    )


def _pep_fact(key: str, geography: str, *constraints: dict) -> FactContract:
    return _fact(
        key,
        "census_pep",
        "census_pep.resident_population",
        "count",
        "person",
        geography,
        "resident_population",
        *constraints,
    )


def _classify(facts: list[FactContract]):
    planner = CapabilityPlanner(_mappings(), snapshot_id="chronicle-test")
    return [planner.classify(fact, _source()) for fact in facts]


def test_execute_runs_household_and_person_groups_with_uncertainty(
    runner: CPSASECRunner,
) -> None:
    capabilities = _classify(
        [
            _snap_fact("snap-us", US_GEOID),
            _snap_fact("snap-ca", CALIFORNIA),
            _pep_fact("pep-ca-80-84", CALIFORNIA, _age(">=", 80), _age("<", 85)),
            _pep_fact("pep-us-85-plus", US_GEOID, _age(">=", 85)),
        ]
    )
    groups = build_run_groups(capabilities)
    assert {group.entity for group in groups} == {"household", "person"}

    results = {result.fact_key: result for result in execute_cps_asec(groups, capabilities, runner)}

    assert results["snap-us"].estimate == Decimal("2532100.25")
    assert results["snap-us"].standard_error == Decimal("1801")
    assert results["snap-us"].margin_of_error_90 == Decimal("2962.645")
    assert results["snap-ca"].estimate == Decimal("1801800.25")
    assert results["pep-ca-80-84"].estimate == Decimal("2000")
    assert results["pep-us-85-plus"].estimate == Decimal("800.5")
    for result in results.values():
        assert result.standard_error is not None and result.standard_error > 0
        assert result.margin_of_error_90 == result.standard_error * Decimal("1.645")
        assert result.model_version is None
        assert result.dataset_version == BASE.dataset_version
        assert result.source_id == SOURCE_ID


def test_execute_refuses_a_fact_that_splits_the_85_plus_code(
    runner: CPSASECRunner,
) -> None:
    capabilities = _classify([_pep_fact("pep-85-89", CALIFORNIA, _age(">=", 85), _age("<", 90))])
    with pytest.raises(ValueError, match="splits top-coded A_AGE code 85"):
        execute_cps_asec(build_run_groups(capabilities), capabilities, runner)


def test_summary_script_reports_every_statistic(built: tuple[Path, CPSASECRelease]) -> None:
    script = Path(__file__).parents[1] / "scripts" / "build_cps_asec_aggregates.py"
    spec = importlib.util.spec_from_file_location("build_cps_asec_aggregates", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)

    summary = module.summarize_aggregates(*built)

    assert set(summary["national"]) == {spec.name for spec in STATISTICS}
    assert summary["national"]["HFDVAL"]["estimate"] == "2532100.25"
    assert summary["national"]["HFDVAL"]["standard_error"] == pytest.approx(1801)
    assert summary["national"]["HFDVAL"]["record_count"] == 4
    assert summary["national"]["PERSONS"]["record_count"] == 57
    assert set(summary["state_snap"]["HFDVAL"]) == set(STATE_GEOIDS)
    assert summary["state_snap"]["HFDVAL"][CALIFORNIA]["estimate"] == "1801800.25"


def test_builder_output_is_deterministic(
    built: tuple[Path, CPSASECRelease], tmp_path: Path
) -> None:
    path, release = built
    again = tmp_path / path.name
    manifest = build_cps_asec_aggregates(release, path.parent / "asecpub26csv.zip", again)
    assert again.read_bytes() == path.read_bytes()
    assert manifest == json.loads(path.with_suffix(".manifest.json").read_text())
