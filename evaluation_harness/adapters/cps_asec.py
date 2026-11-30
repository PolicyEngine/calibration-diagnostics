"""Raw CPS ASEC public-use aggregates and their replicate-weight executor.

The builder streams the Census public-use CSV members (household, person and
person replicate-weight files) straight out of the release zip, joins them on
their documented keys, and reduces them to a long table of exact
geography-by-statistic sums.  The executor answers additive harness queries from
that table and attaches successive-difference-replication (SDR) uncertainty
with the 160 Census replicate weights (cpsmar26 Appendix G, Formula 2).
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from ..contracts import AggregateQuery, CapabilityResult
from ..execution import EvaluationResult, RunGroup, validate_results


AGGREGATE_SCHEMA = "evaluation_harness.cps_asec_aggregate.v1"
GEOGRAPHY_METHOD = "asec_state_or_country"
US_GEOID = "0100000US"
# GESTFIPS has no territories: the 50 states plus the District of Columbia.
STATE_FIPS_CODES = (
    1, 2, 4, 5, 6, 8, 9, 10, 11, 12, 13, 15, 16, 17, 18, 19, 20, 21, 22, 23,
    24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42,
    44, 45, 46, 47, 48, 49, 50, 51, 53, 54, 55, 56,
)
STATE_GEOIDS = tuple(f"0400000US{code:02d}" for code in STATE_FIPS_CODES)
GEOGRAPHIES = (US_GEOID, *STATE_GEOIDS)
ALL_AGES = -1
# A_AGE: single years 0..79, 80 = ages 80-84, 85 = ages 85 and over.
AGE_CODES = (*range(81), 85)
AGE_CODE_INTERVALS: dict[int, tuple[int, int | None]] = {
    **{code: (code, code) for code in range(80)},
    80: (80, 84),
    85: (85, None),
}
REPLICATE_COUNT = 160
REPLICATE_COLUMNS = tuple(f"rep_{index}" for index in range(REPLICATE_COUNT + 1))
REPLICATE_WEIGHT_NAMES = tuple(f"pwwgt{index}" for index in range(REPLICATE_COUNT + 1))
SDR_FACTOR = Decimal(4) / Decimal(REPLICATE_COUNT)
MOE90_Z = Decimal("1.645")
ENTITY_WEIGHTS = {"person": "MARSUPWT", "household": "HSUP_WGT"}
ENTITY_ONES = {"person": "PERSONS", "household": "HOUSEHOLDS"}
REFERENCE_PERSON_CODES = (40, 41)
KEY_COLUMNS = ("entity", "statistic", "__geography__", "age")
POINT_COLUMN = "point"
RECORD_COUNT_COLUMN = "record_count"
AGGREGATE_COLUMNS = (*KEY_COLUMNS, POINT_COLUMN, RECORD_COUNT_COLUMN, *REPLICATE_COLUMNS)
PERSON_KEY_SCALE = 1000
# pwwgt0 equals MARSUPWT / 100 up to cent rounding of the published weight.
WEIGHT_ROUNDING_TOLERANCE = 0.01
REPLICATE_RELATIVE_TOLERANCE = 1e-9
REPLICATE_ABSOLUTE_TOLERANCE = 1e-6


@dataclass(frozen=True)
class CPSASECMember:
    filename: str
    sha256: str
    record_count: int

    def to_manifest(self) -> dict[str, object]:
        return {
            "filename": self.filename,
            "sha256": self.sha256,
            "record_count": self.record_count,
        }


@dataclass(frozen=True)
class CPSASECRelease:
    """One checksum-pinned CPS ASEC public-use CSV release."""

    survey_year: int
    income_year: int
    source_id: str
    dataset_version: str
    zip_filename: str
    zip_sha256: str
    household: CPSASECMember
    person: CPSASECMember
    replicate: CPSASECMember
    replicate_count: int = REPLICATE_COUNT
    sdr_factor: Decimal = SDR_FACTOR

    def __post_init__(self) -> None:
        if self.income_year != self.survey_year - 1:
            raise ValueError("CPS ASEC income year must precede the survey year")
        if self.replicate_count != REPLICATE_COUNT:
            raise ValueError("CPS ASEC releases carry exactly 160 replicate weights")
        if self.sdr_factor != Decimal(4) / Decimal(self.replicate_count):
            raise ValueError("CPS ASEC SDR factor must be 4 / replicate count")

    @property
    def population_period(self) -> str:
        return f"calendar_year:{self.income_year}"

    @property
    def members(self) -> dict[str, CPSASECMember]:
        return {
            "household": self.household,
            "person": self.person,
            "replicate": self.replicate,
        }

    def to_manifest(self) -> dict[str, object]:
        return {
            "survey_year": self.survey_year,
            "income_year": self.income_year,
            "source_id": self.source_id,
            "dataset_version": self.dataset_version,
            "population_period": self.population_period,
            "zip": {"filename": self.zip_filename, "sha256": self.zip_sha256},
            "members": {
                role: member.to_manifest() for role, member in self.members.items()
            },
            "replicate_count": self.replicate_count,
            "sdr_factor": f"4/{self.replicate_count}",
        }


RELEASES: dict[int, CPSASECRelease] = {
    2026: CPSASECRelease(
        survey_year=2026,
        income_year=2025,
        source_id="census_cps_asec_2026",
        dataset_version="census-cps-asec-2026-public-use-csv@2026-07-27",
        zip_filename="asecpub26csv.zip",
        zip_sha256="fe819d0d2fc4470c282e76c247b8aa8b6054811619730307e9f2fe6186707d93",
        household=CPSASECMember(
            filename="hhpub26.csv",
            sha256="e5e1ab435f0b5dbdc2ed3cc6ac672b9352e1d0470c8d2cdad16f0b3e1b1b7631",
            record_count=88_026,
        ),
        person=CPSASECMember(
            filename="pppub26.csv",
            sha256="f78920699bf671cc211cb720ff8c6274392524a22138aedaf9e3954f91ba4334",
            record_count=134_729,
        ),
        replicate=CPSASECMember(
            filename="asec_csv_repwgt_2026.csv",
            sha256="e445fab5c9ee5274a0a06c7d3b0b1ad22dd7e9279b5033b3430e305ac4abf0ad",
            record_count=134_729,
        ),
    ),
    2025: CPSASECRelease(
        survey_year=2025,
        income_year=2024,
        source_id="census_cps_asec_2025",
        dataset_version="census-cps-asec-2025-public-use-csv@2025-07-28",
        zip_filename="asecpub25csv.zip",
        zip_sha256="318845a2b5e0034eb2973898de1738f4df0025727de38499e7669cb9c0deef0b",
        household=CPSASECMember(
            filename="hhpub25.csv",
            sha256="b5b7351d5d4e5d79ff189f1d90096b16b2d4749671c14328ec6474cfe83ce116",
            record_count=88_932,
        ),
        person=CPSASECMember(
            filename="pppub25.csv",
            sha256="06921fe83fc66c907e6c7b86b82255dc70458ee7d76258fc48297cb34f0c06b5",
            record_count=142_125,
        ),
        replicate=CPSASECMember(
            filename="asec_csv_repwgt_2025.csv",
            sha256="109034f7c5231a2fa239106335b3a98ff2a9d990720480e0a199c31c12844730",
            record_count=142_125,
        ),
    ),
}


def release_for(release: CPSASECRelease | int) -> CPSASECRelease:
    if isinstance(release, CPSASECRelease):
        return release
    if isinstance(release, bool) or not isinstance(release, int):
        raise TypeError("CPS ASEC release must be a CPSASECRelease or a survey year")
    if release not in RELEASES:
        raise ValueError(
            f"no registered CPS ASEC release for survey year {release}; "
            f"known: {sorted(RELEASES)}"
        )
    return RELEASES[release]


# ---------------------------------------------------------------------------
# Statistics


Columns = Mapping[str, np.ndarray]


@dataclass(frozen=True)
class StatisticSpec:
    name: str
    entity: str
    definition: str
    input_variables: tuple[str, ...]
    point_denominator: int
    age_grain: bool
    estimate_unit: str
    value: Callable[[Columns], np.ndarray] = field(repr=False, compare=False)

    def to_manifest(self) -> dict[str, object]:
        replicate_weights = (
            "reference person's pwwgt0..pwwgt160 (PERRP in {40, 41})"
            if self.entity == "household"
            else "person's pwwgt0..pwwgt160"
        )
        return {
            "entity": self.entity,
            "definition": self.definition,
            "input_variables": list(self.input_variables),
            "point_denominator": self.point_denominator,
            "age_grain": self.age_grain,
            "weight": ENTITY_WEIGHTS[self.entity],
            "replicate_weights": replicate_weights,
            "estimate_unit": self.estimate_unit,
            "replicate_scale": f"100/{self.point_denominator}",
        }


def _ones(columns: Columns, key: str) -> np.ndarray:
    return np.ones(len(columns[key]), dtype=np.int64)


def _flag(condition: np.ndarray) -> np.ndarray:
    return condition.astype(np.int64)


def _snap(columns: Columns) -> np.ndarray:
    return columns["HFOODSP"] == 1


def _identity(name: str) -> Callable[[Columns], np.ndarray]:
    return lambda columns: columns[name].astype(np.int64, copy=False)


def _person_amount(name: str) -> "StatisticSpec":
    return StatisticSpec(
        name=name,
        entity="person",
        definition=f"{name} (annual amount, income year)",
        input_variables=(name,),
        point_denominator=100,
        age_grain=False,
        estimate_unit="usd",
        value=_identity(name),
    )


def _person_yes(name: str, variable: str, definition: str) -> "StatisticSpec":
    return StatisticSpec(
        name=name,
        entity="person",
        definition=definition,
        input_variables=(variable,),
        point_denominator=100,
        age_grain=False,
        estimate_unit="count",
        value=lambda columns: _flag(columns[variable] == 1),
    )


HFDVAL_NOT_ALLOCATED_DEFINITION = "HFOODSP == 1 and I_HFDVAL == 0 and I_HFOODS == 0"
HFDVAL_NOT_ALLOCATED_ALTERNATIVE = "HFOODSP == 1 and I_HFDVAL == 0"


STATISTICS: tuple[StatisticSpec, ...] = (
    StatisticSpec(
        name="HOUSEHOLDS",
        entity="household",
        definition="1 per interviewed household",
        input_variables=(),
        point_denominator=100,
        age_grain=False,
        estimate_unit="count",
        value=lambda columns: _ones(columns, "H_SEQ"),
    ),
    StatisticSpec(
        name="SNAP_HOUSEHOLDS",
        entity="household",
        definition="HFOODSP == 1 (anyone in the household got SNAP in the income year)",
        input_variables=("HFOODSP",),
        point_denominator=100,
        age_grain=False,
        estimate_unit="count",
        value=lambda columns: _flag(_snap(columns)),
    ),
    StatisticSpec(
        name="HFDVAL",
        entity="household",
        definition="HFDVAL if HFOODSP == 1 else 0 (annual SNAP dollars)",
        input_variables=("HFOODSP", "HFDVAL"),
        point_denominator=100,
        age_grain=False,
        estimate_unit="usd",
        value=lambda columns: np.where(_snap(columns), columns["HFDVAL"], 0),
    ),
    StatisticSpec(
        name="HFDVAL_NOT_ALLOCATED",
        entity="household",
        definition=(
            f"HFDVAL if {HFDVAL_NOT_ALLOCATED_DEFINITION} else 0 "
            "(SNAP dollars with neither receipt nor amount allocated)"
        ),
        input_variables=("HFOODSP", "HFDVAL", "I_HFDVAL", "I_HFOODS"),
        point_denominator=100,
        age_grain=False,
        estimate_unit="usd",
        value=lambda columns: np.where(
            _snap(columns)
            & (columns["I_HFDVAL"] == 0)
            & (columns["I_HFOODS"] == 0),
            columns["HFDVAL"],
            0,
        ),
    ),
    StatisticSpec(
        name="SNAP_PERSON_MONTHS",
        entity="household",
        definition=(
            "HFOODNO * HFOODMO if HFOODSP == 1 else 0; the estimate divides by "
            "1200 (weight decimals and 12 months), giving average monthly persons "
            "(HFOODNO is top-coded at 9)"
        ),
        input_variables=("HFOODSP", "HFOODNO", "HFOODMO"),
        point_denominator=1200,
        age_grain=False,
        estimate_unit="average_monthly_count",
        value=lambda columns: np.where(
            _snap(columns), columns["HFOODNO"] * columns["HFOODMO"], 0
        ),
    ),
    StatisticSpec(
        name="PERSONS",
        entity="person",
        definition="1 per person in an interviewed household",
        input_variables=("A_AGE",),
        point_denominator=100,
        age_grain=True,
        estimate_unit="count",
        value=lambda columns: _ones(columns, "PH_SEQ"),
    ),
    *(
        _person_amount(name)
        for name in (
            "SS_VAL",
            "UC_VAL",
            "VET_VAL",
            "INT_VAL",
            "DIV_VAL",
            "WSAL_VAL",
            "SEMP_VAL",
            "FRSE_VAL",
        )
    ),
    StatisticSpec(
        name="PROPRIETOR_VAL",
        entity="person",
        definition="SEMP_VAL + FRSE_VAL (nonfarm plus farm self-employment earnings)",
        input_variables=("SEMP_VAL", "FRSE_VAL"),
        point_denominator=100,
        age_grain=False,
        estimate_unit="usd",
        value=lambda columns: columns["SEMP_VAL"] + columns["FRSE_VAL"],
    ),
    StatisticSpec(
        name="SSI_RECIPIENTS",
        entity="person",
        definition="SSI_VAL > 0 (received SSI at any time in the income year)",
        input_variables=("SSI_VAL", "A_AGE"),
        point_denominator=100,
        age_grain=True,
        estimate_unit="count",
        value=lambda columns: _flag(columns["SSI_VAL"] > 0),
    ),
    _person_yes("NOW_CAID_YES", "NOW_CAID", "NOW_CAID == 1 (current Medicaid at interview)"),
    _person_yes(
        "NOW_MCAID_YES",
        "NOW_MCAID",
        "NOW_MCAID == 1 (current Medicaid, PCHIP or other means-tested coverage)",
    ),
    _person_yes("NOW_PCHIP_YES", "NOW_PCHIP", "NOW_PCHIP == 1 (current PCHIP coverage)"),
    _person_yes(
        "MRK_YES",
        "MRK",
        "MRK == 1 (any Marketplace coverage at any time in the income year)",
    ),
    # What this measures: average monthly persons aged 15+ receiving any cash
    # public assistance, among people whose edited survey records indicate
    # TANF receipt in the income year, including allocations (I_PAWTYP and
    # I_PAWMO are not filtered).
    # PAW_MON counts months of any public assistance (2026 ASEC public-use data
    # dictionary, asec2026_ddl_pub_full.pdf, PDF p. 60) and PAW_TYP 3 means
    # TANF/AFDC and another program (same file, PDF p. 58); the
    # file has no TANF-only month count, so these are cash-assistance months:
    # for code 3 the months of only general assistance, refugee cash or other
    # programs count as well.  The
    # PAW universe is persons 15+ (not adults), and the ACF benchmark counts
    # families in a fiscal year.  The "adult TANF payees" wording in the
    # definition below is therefore not what it measures, but to_manifest()
    # serializes that string and the runner checks the built sidecars against
    # it, so it stays; mappings.yaml and the docs carry the corrected label.
    StatisticSpec(
        name="TANF_PERSON_MONTHS",
        entity="person",
        definition=(
            "PAW_MON if PAW_TYP in {1 TANF/AFDC, 3 both} else 0; the estimate "
            "divides by 1200, giving average monthly adult TANF payees"
        ),
        input_variables=("PAW_TYP", "PAW_MON"),
        point_denominator=1200,
        age_grain=False,
        estimate_unit="average_monthly_count",
        value=lambda columns: np.where(
            np.isin(columns["PAW_TYP"], (1, 3)), columns["PAW_MON"], 0
        ),
    ),
)
STATISTICS_BY_NAME = {spec.name: spec for spec in STATISTICS}


def aggregate_grid() -> tuple[tuple[str, str, str, int], ...]:
    """Every (entity, statistic, geography, age) row the builder writes, in order.

    Derived from STATISTICS, GEOGRAPHIES and AGE_CODES alone, so the runner can
    check an aggregate's completeness without trusting its sidecar: each
    statistic has one all-ages row per geography, and each age-grain statistic
    also has one row per geography and A_AGE code (see _statistic_rows).
    """

    keys: list[tuple[str, str, str, int]] = []
    for spec in STATISTICS:
        keys.extend((spec.entity, spec.name, geoid, ALL_AGES) for geoid in GEOGRAPHIES)
        if spec.age_grain:
            keys.extend(
                (spec.entity, spec.name, geoid, code)
                for geoid in GEOGRAPHIES
                for code in AGE_CODES
            )
    return tuple(keys)


HOUSEHOLD_COLUMNS = (
    "H_SEQ",
    "H_HHTYPE",
    "HSUP_WGT",
    "GESTFIPS",
    "HFOODSP",
    "HFDVAL",
    "HFOODNO",
    "HFOODMO",
    "I_HFDVAL",
    "I_HFOODS",
)
PERSON_COLUMNS = (
    "PH_SEQ",
    "PPPOS",
    "PERRP",
    "A_AGE",
    "MARSUPWT",
    "SS_VAL",
    "UC_VAL",
    "VET_VAL",
    "INT_VAL",
    "DIV_VAL",
    "WSAL_VAL",
    "SEMP_VAL",
    "FRSE_VAL",
    "SSI_VAL",
    "NOW_CAID",
    "NOW_MCAID",
    "NOW_PCHIP",
    "MRK",
    "PAW_TYP",
    "PAW_MON",
)
REPLICATE_KEY_COLUMNS = ("PPPOS", "h_seq")
# Documented value sets (cpsmar26 data dictionary); anything else fails closed.
HOUSEHOLD_CODES: dict[str, tuple[int, ...]] = {
    "H_HHTYPE": (1, 2, 3),
    "HFOODSP": (0, 1, 2),
    "HFOODNO": tuple(range(10)),
    "HFOODMO": tuple(range(13)),
    "I_HFDVAL": (0, 1, 2),
    "I_HFOODS": (0, 1),
}
PERSON_CODES: dict[str, tuple[int, ...]] = {
    "A_AGE": AGE_CODES,
    "PERRP": tuple(range(40, 60)),
    "NOW_CAID": (1, 2),
    "NOW_MCAID": (1, 2),
    "NOW_PCHIP": (1, 2),
    "MRK": (0, 1, 2),
    "PAW_TYP": (0, 1, 2, 3),
    "PAW_MON": tuple(range(13)),
}


# ---------------------------------------------------------------------------
# Input reading


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _member_sha256(archive: zipfile.ZipFile, filename: str) -> str:
    digest = hashlib.sha256()
    with archive.open(filename) as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_member(
    archive: zipfile.ZipFile,
    filename: str,
    columns: Iterable[str],
    types: Mapping[str, pa.DataType],
) -> pa.Table:
    names = list(columns)
    with archive.open(filename) as stream:
        try:
            table = pacsv.read_csv(
                pa.input_stream(stream),
                read_options=pacsv.ReadOptions(block_size=16 * 1024 * 1024),
                convert_options=pacsv.ConvertOptions(
                    include_columns=names,
                    column_types=dict(types),
                ),
            )
        except (pa.ArrowInvalid, pa.ArrowKeyError, KeyError) as error:
            raise ValueError(
                f"CPS ASEC member {filename} cannot be read with columns {names}: {error}"
            ) from error
    for name in names:
        if table[name].null_count:
            raise ValueError(f"CPS ASEC member {filename} has missing {name} values")
    return table


def _numpy_columns(table: pa.Table, names: Iterable[str]) -> dict[str, np.ndarray]:
    return {
        name: table[name].to_numpy().astype(np.int64, copy=False) for name in names
    }


def _check_codes(
    columns: Columns, codes: Mapping[str, tuple[int, ...]], label: str
) -> None:
    for name, allowed in codes.items():
        unexpected = np.setdiff1d(np.unique(columns[name]), np.asarray(allowed))
        if unexpected.size:
            raise ValueError(
                f"CPS ASEC {label} file has undocumented {name} codes: "
                f"{unexpected.tolist()}"
            )


def _verify_inputs(release: CPSASECRelease, zip_path: Path) -> None:
    actual = _sha256(zip_path)
    if actual != release.zip_sha256:
        raise ValueError(
            f"CPS ASEC zip {zip_path.name} sha256 {actual} does not match the "
            f"release registry {release.zip_sha256}"
        )
    with zipfile.ZipFile(zip_path) as archive:
        names = set(archive.namelist())
        for role, member in release.members.items():
            if member.filename not in names:
                raise ValueError(
                    f"CPS ASEC zip {zip_path.name} has no {role} member {member.filename}"
                )
            digest = _member_sha256(archive, member.filename)
            if digest != member.sha256:
                raise ValueError(
                    f"CPS ASEC member {member.filename} sha256 {digest} does not "
                    f"match the release registry {member.sha256}"
                )


def _record_count(table: pa.Table, member: CPSASECMember) -> int:
    if table.num_rows != member.record_count:
        raise ValueError(
            f"CPS ASEC member {member.filename} has {table.num_rows} records; "
            f"the release registry expects {member.record_count}"
        )
    return table.num_rows


def _person_keys(sequence: np.ndarray, position: np.ndarray, label: str) -> np.ndarray:
    if np.any(sequence < 0) or np.any(position < 0) or np.any(position >= PERSON_KEY_SCALE):
        raise ValueError(f"CPS ASEC {label} has person keys outside the supported range")
    return sequence * PERSON_KEY_SCALE + position


# ---------------------------------------------------------------------------
# Grouped sums


class _Grouping:
    """Sort once, then sum any record-aligned array into fixed groups."""

    def __init__(self, groups: np.ndarray, group_count: int) -> None:
        self.groups = groups
        self.group_count = group_count
        self.order = np.argsort(groups, kind="stable")
        ordered = groups[self.order]
        if ordered.size:
            self.starts = np.flatnonzero(np.r_[True, ordered[1:] != ordered[:-1]])
            self.present = ordered[self.starts]
        else:
            self.starts = np.zeros(0, dtype=np.int64)
            self.present = np.zeros(0, dtype=np.int64)

    def sum(self, values: np.ndarray) -> np.ndarray:
        result = np.zeros((self.group_count, *values.shape[1:]), dtype=values.dtype)
        if self.starts.size:
            result[self.present] = np.add.reduceat(
                values[self.order], self.starts, axis=0
            )
        return result

    def count_nonzero(self, values: np.ndarray) -> np.ndarray:
        return np.bincount(
            self.groups[values != 0], minlength=self.group_count
        ).astype(np.int64)


def _replicates_close(left: np.ndarray, right: np.ndarray) -> tuple[bool, float]:
    difference = np.abs(left - right)
    scale = np.maximum(np.abs(left), np.abs(right))
    allowed = REPLICATE_ABSOLUTE_TOLERANCE + REPLICATE_RELATIVE_TOLERANCE * scale
    return bool(np.all(difference <= allowed)), float(difference.max(initial=0.0))


@dataclass
class _EntityRecords:
    entity: str
    columns: dict[str, np.ndarray]
    point_weights: np.ndarray
    replicate_weights: np.ndarray
    state_index: np.ndarray
    age_index: np.ndarray | None


def _statistic_rows(
    spec: StatisticSpec,
    records: _EntityRecords,
    checks: dict[str, dict[str, object]],
) -> list[tuple[str, int, int, int, np.ndarray]]:
    values = np.asarray(spec.value(records.columns), dtype=np.int64)
    weights = records.point_weights
    bound = float(np.sum(np.abs(values).astype(np.float64) * weights.astype(np.float64)))
    if bound >= 2.0**62:
        raise ValueError(f"CPS ASEC statistic {spec.name} would overflow int64 points")
    points = values * weights
    scale = 100.0 / spec.point_denominator
    replicate_values = records.replicate_weights * (values.astype(np.float64) * scale)[:, None]

    state_count = len(STATE_FIPS_CODES)
    by_state = _Grouping(records.state_index, state_count)
    state_points = by_state.sum(points)
    state_replicates = by_state.sum(replicate_values)
    state_counts = by_state.count_nonzero(values)
    national_point = int(points.sum())
    national_replicates = replicate_values.sum(axis=0)
    national_count = int(np.count_nonzero(values))

    if int(state_points.sum()) != national_point:
        raise ValueError(f"CPS ASEC {spec.name} state points do not sum to the national point")
    close, max_difference = _replicates_close(state_replicates.sum(axis=0), national_replicates)
    if not close:
        raise ValueError(
            f"CPS ASEC {spec.name} state replicates do not sum to the national replicates"
        )
    checks["national_equals_sum_of_states"][spec.name] = {
        "point_exact": True,
        "replicate_max_abs_difference": max_difference,
    }

    rows: list[tuple[str, int, int, int, np.ndarray]] = [
        (US_GEOID, ALL_AGES, national_point, national_count, national_replicates)
    ]
    for state, geoid in enumerate(STATE_GEOIDS):
        rows.append(
            (
                geoid,
                ALL_AGES,
                int(state_points[state]),
                int(state_counts[state]),
                state_replicates[state],
            )
        )
    if not spec.age_grain:
        return rows

    if records.age_index is None:
        raise ValueError(f"CPS ASEC {spec.name} needs ages its entity does not carry")
    age_count = len(AGE_CODES)
    by_age = _Grouping(records.age_index, age_count)
    by_state_age = _Grouping(records.state_index * age_count + records.age_index, state_count * age_count)
    age_points = by_age.sum(points)
    age_replicates = by_age.sum(replicate_values)
    age_counts = by_age.count_nonzero(values)
    cell_points = by_state_age.sum(points).reshape(state_count, age_count)
    cell_replicates = by_state_age.sum(replicate_values).reshape(
        state_count, age_count, len(REPLICATE_COLUMNS)
    )
    cell_counts = by_state_age.count_nonzero(values).reshape(state_count, age_count)
    if not np.array_equal(cell_points.sum(axis=0), age_points):
        raise ValueError(f"CPS ASEC {spec.name} state age points do not sum to national")
    if int(age_points.sum()) != national_point or not np.array_equal(
        cell_points.sum(axis=1), state_points
    ):
        raise ValueError(f"CPS ASEC {spec.name} age rows do not sum to all-ages rows")
    close_states, _ = _replicates_close(cell_replicates.sum(axis=0), age_replicates)
    close_ages, _ = _replicates_close(age_replicates.sum(axis=0), national_replicates)
    if not (close_states and close_ages):
        raise ValueError(f"CPS ASEC {spec.name} age replicates do not sum consistently")
    checks["all_ages_equals_sum_of_age_rows"][spec.name] = {"point_exact": True}

    for age, code in enumerate(AGE_CODES):
        rows.append((US_GEOID, code, int(age_points[age]), int(age_counts[age]), age_replicates[age]))
    for state, geoid in enumerate(STATE_GEOIDS):
        for age, code in enumerate(AGE_CODES):
            rows.append(
                (
                    geoid,
                    code,
                    int(cell_points[state, age]),
                    int(cell_counts[state, age]),
                    cell_replicates[state, age],
                )
            )
    return rows


# ---------------------------------------------------------------------------
# Builder


def build_cps_asec_aggregates(
    release: CPSASECRelease | int,
    zip_path: str | Path,
    out_path: str | Path,
) -> dict[str, object]:
    """Reduce one checksum-pinned CPS ASEC release to exact SDR-ready sums."""

    release = release_for(release)
    archive_path = Path(zip_path)
    output = Path(out_path)
    manifest_path = output.with_suffix(".manifest.json")
    if not archive_path.is_file():
        raise FileNotFoundError(f"CPS ASEC input zip does not exist: {archive_path}")
    if output.exists() or manifest_path.exists():
        raise FileExistsError(f"CPS ASEC aggregate output already exists: {output}")

    _verify_inputs(release, archive_path)
    int64 = pa.int64()
    with zipfile.ZipFile(archive_path) as archive:
        household_table = _read_member(
            archive,
            release.household.filename,
            HOUSEHOLD_COLUMNS,
            {name: int64 for name in HOUSEHOLD_COLUMNS},
        )
        person_table = _read_member(
            archive,
            release.person.filename,
            PERSON_COLUMNS,
            {name: int64 for name in PERSON_COLUMNS},
        )
        replicate_table = _read_member(
            archive,
            release.replicate.filename,
            (*REPLICATE_KEY_COLUMNS, *REPLICATE_WEIGHT_NAMES),
            {
                **{name: int64 for name in REPLICATE_KEY_COLUMNS},
                **{name: pa.float64() for name in REPLICATE_WEIGHT_NAMES},
            },
        )
    household_records = _record_count(household_table, release.household)
    person_records = _record_count(person_table, release.person)
    replicate_records = _record_count(replicate_table, release.replicate)

    households = _numpy_columns(household_table, HOUSEHOLD_COLUMNS)
    persons = _numpy_columns(person_table, PERSON_COLUMNS)
    replicate_keys = _numpy_columns(replicate_table, REPLICATE_KEY_COLUMNS)
    replicate_weights = np.empty(
        (replicate_records, len(REPLICATE_WEIGHT_NAMES)), dtype=np.float64
    )
    for index, name in enumerate(REPLICATE_WEIGHT_NAMES):
        replicate_weights[:, index] = replicate_table[name].to_numpy()
    del household_table, person_table, replicate_table

    _check_codes(households, {"H_HHTYPE": HOUSEHOLD_CODES["H_HHTYPE"]}, "household")
    _check_codes(persons, PERSON_CODES, "person")

    # Person <-> replicate join on (PH_SEQ, PPPOS) <-> (h_seq, PPPOS); never by row order.
    person_keys = _person_keys(persons["PH_SEQ"], persons["PPPOS"], "person file")
    replicate_person_keys = _person_keys(
        replicate_keys["h_seq"], replicate_keys["PPPOS"], "replicate file"
    )
    if np.unique(person_keys).size != person_keys.size:
        raise ValueError("CPS ASEC person file (PH_SEQ, PPPOS) keys are not unique")
    if np.unique(replicate_person_keys).size != replicate_person_keys.size:
        raise ValueError("CPS ASEC replicate file (h_seq, PPPOS) keys are not unique")
    if person_keys.size != replicate_person_keys.size:
        raise ValueError(
            "CPS ASEC person to replicate join is not one-to-one: "
            f"{person_keys.size} persons, {replicate_person_keys.size} replicate rows"
        )
    replicate_order = np.argsort(replicate_person_keys, kind="stable")
    sorted_replicate_keys = replicate_person_keys[replicate_order]
    positions = np.searchsorted(sorted_replicate_keys, person_keys)
    positions = np.minimum(positions, sorted_replicate_keys.size - 1)
    matched = sorted_replicate_keys[positions] == person_keys
    if not np.all(matched):
        raise ValueError(
            "CPS ASEC person to replicate join is not one-to-one: "
            f"{int(np.count_nonzero(~matched))} persons have no replicate row"
        )
    replicate_weights = replicate_weights[replicate_order[positions]]
    row_order_differs = bool(np.any(replicate_order[positions] != np.arange(person_keys.size)))
    weight_difference = np.abs(persons["MARSUPWT"] / 100.0 - replicate_weights[:, 0])
    max_weight_difference = float(weight_difference.max(initial=0.0))
    if max_weight_difference > WEIGHT_ROUNDING_TOLERANCE:
        raise ValueError(
            "CPS ASEC pwwgt0 does not equal MARSUPWT / 100: max difference "
            f"{max_weight_difference}"
        )

    # Household universe and person -> household join on PH_SEQ -> H_SEQ.
    if np.unique(households["H_SEQ"]).size != households["H_SEQ"].size:
        raise ValueError("CPS ASEC household file H_SEQ values are not unique")
    household_order = np.argsort(households["H_SEQ"], kind="stable")
    sorted_sequences = households["H_SEQ"][household_order]
    household_positions = np.minimum(
        np.searchsorted(sorted_sequences, persons["PH_SEQ"]), sorted_sequences.size - 1
    )
    if not np.all(sorted_sequences[household_positions] == persons["PH_SEQ"]):
        raise ValueError("CPS ASEC person file has PH_SEQ values with no household record")
    person_household = household_order[household_positions]
    universe = (households["H_HHTYPE"] == 1) & (households["HSUP_WGT"] > 0)
    universe_index = np.full(households["H_SEQ"].size, -1, dtype=np.int64)
    universe_index[universe] = np.arange(int(np.count_nonzero(universe)))
    universe_households = {name: values[universe] for name, values in households.items()}
    household_count = int(np.count_nonzero(universe))
    _check_codes(universe_households, HOUSEHOLD_CODES, "household")
    if np.any(universe_households["HFDVAL"] < 0):
        raise ValueError("CPS ASEC household file has negative HFDVAL values")

    person_universe_index = universe_index[person_household]
    in_universe = person_universe_index >= 0
    persons_outside_universe = int(np.count_nonzero(~in_universe))
    persons = {name: values[in_universe] for name, values in persons.items()}
    replicate_weights = replicate_weights[in_universe]
    person_universe_index = person_universe_index[in_universe]
    person_count = int(person_universe_index.size)

    # Household replicate weights come from the reference person.
    reference = np.isin(persons["PERRP"], REFERENCE_PERSON_CODES)
    reference_counts = np.bincount(
        person_universe_index[reference], minlength=household_count
    )
    if np.any(reference_counts != 1):
        raise ValueError(
            "CPS ASEC households must have exactly one reference person "
            f"(PERRP in {{40, 41}}): {int(np.count_nonzero(reference_counts != 1))} do not"
        )
    reference_person = np.empty(household_count, dtype=np.int64)
    reference_person[person_universe_index[reference]] = np.flatnonzero(reference)
    hsup_mismatches = int(
        np.count_nonzero(
            universe_households["HSUP_WGT"] != persons["MARSUPWT"][reference_person]
        )
    )
    if hsup_mismatches:
        raise ValueError(
            "CPS ASEC HSUP_WGT does not equal the reference person's MARSUPWT on "
            f"{hsup_mismatches} households"
        )
    household_replicates = replicate_weights[reference_person]
    household_weight_difference = float(
        np.abs(
            universe_households["HSUP_WGT"] / 100.0 - household_replicates[:, 0]
        ).max(initial=0.0)
    )

    # State via PH_SEQ -> H_SEQ -> GESTFIPS: exactly the 51 state/DC codes.
    observed_states = np.unique(universe_households["GESTFIPS"])
    if observed_states.tolist() != list(STATE_FIPS_CODES):
        raise ValueError(
            "CPS ASEC household universe must carry exactly the 51 GESTFIPS codes "
            f"(50 states and DC); found {observed_states.size}: {observed_states.tolist()}"
        )
    household_state = np.searchsorted(
        np.asarray(STATE_FIPS_CODES), universe_households["GESTFIPS"]
    )
    person_state = household_state[person_universe_index]
    age_lookup = np.full(max(AGE_CODES) + 1, -1, dtype=np.int64)
    age_lookup[list(AGE_CODES)] = np.arange(len(AGE_CODES))
    person_age = age_lookup[persons["A_AGE"]]

    entity_records = {
        "household": _EntityRecords(
            entity="household",
            columns=universe_households,
            point_weights=universe_households["HSUP_WGT"],
            replicate_weights=household_replicates,
            state_index=household_state,
            age_index=None,
        ),
        "person": _EntityRecords(
            entity="person",
            columns=persons,
            point_weights=persons["MARSUPWT"],
            replicate_weights=replicate_weights,
            state_index=person_state,
            age_index=person_age,
        ),
    }
    checks: dict[str, dict[str, object]] = {
        "national_equals_sum_of_states": {},
        "all_ages_equals_sum_of_age_rows": {},
    }
    entities: list[str] = []
    statistics: list[str] = []
    geographies: list[str] = []
    ages: list[int] = []
    points: list[int] = []
    record_counts: list[int] = []
    replicate_rows: list[np.ndarray] = []
    for spec in STATISTICS:
        for geoid, age, point, count, replicates in _statistic_rows(
            spec, entity_records[spec.entity], checks
        ):
            entities.append(spec.entity)
            statistics.append(spec.name)
            geographies.append(geoid)
            ages.append(age)
            points.append(point)
            record_counts.append(count)
            replicate_rows.append(replicates)
    replicate_matrix = np.vstack(replicate_rows)

    snap = universe_households["HFOODSP"] == 1
    not_allocated_points = {
        definition: int(
            np.sum(
                np.where(mask, universe_households["HFDVAL"], 0)
                * universe_households["HSUP_WGT"]
            )
        )
        for definition, mask in {
            HFDVAL_NOT_ALLOCATED_DEFINITION: snap
            & (universe_households["I_HFDVAL"] == 0)
            & (universe_households["I_HFOODS"] == 0),
            HFDVAL_NOT_ALLOCATED_ALTERNATIVE: snap
            & (universe_households["I_HFDVAL"] == 0),
        }.items()
    }

    table = pa.table(
        {
            "entity": pa.array(entities, type=pa.string()),
            "statistic": pa.array(statistics, type=pa.string()),
            "__geography__": pa.array(geographies, type=pa.string()),
            "age": pa.array(ages, type=pa.int16()),
            POINT_COLUMN: pa.array(points, type=pa.int64()),
            RECORD_COUNT_COLUMN: pa.array(record_counts, type=pa.int64()),
            **{
                name: pa.array(replicate_matrix[:, index], type=pa.float64())
                for index, name in enumerate(REPLICATE_COLUMNS)
            },
        }
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(
        table,
        output,
        compression="zstd",
        use_dictionary=["entity", "statistic", "__geography__"],
    )

    manifest: dict[str, object] = {
        "schema_version": AGGREGATE_SCHEMA,
        "release": release.survey_year,
        "source_id": release.source_id,
        "dataset_version": release.dataset_version,
        "survey_year": release.survey_year,
        "income_year": release.income_year,
        "population_period": release.population_period,
        "inputs": {
            "zip": {"filename": archive_path.name, "sha256": release.zip_sha256},
            "members": {
                "household": {
                    **release.household.to_manifest(),
                    "record_count": household_records,
                },
                "person": {**release.person.to_manifest(), "record_count": person_records},
                "replicate": {
                    **release.replicate.to_manifest(),
                    "record_count": replicate_records,
                },
            },
        },
        "universe": {
            "household": "H_HHTYPE == 1 and HSUP_WGT > 0",
            "person": "persons of universe households (PH_SEQ == H_SEQ)",
            "household_count": household_count,
            "person_count": person_count,
            "persons_outside_universe": persons_outside_universe,
        },
        "joins": {
            "person_replicate": {
                "keys": "(PH_SEQ, PPPOS) <-> (h_seq, PPPOS)",
                "validated": "one_to_one",
                "matched_rows": person_records,
                "row_order_differs": row_order_differs,
            },
            "state": "PH_SEQ -> H_SEQ -> GESTFIPS",
            "household_replicates": (
                "reference person's pwwgt0..pwwgt160, PERRP in {40, 41}, "
                "exactly one per household"
            ),
        },
        "geographies": list(GEOGRAPHIES),
        "age_codes": list(AGE_CODES),
        "age_code_intervals": {
            str(code): [low, high] for code, (low, high) in AGE_CODE_INTERVALS.items()
        },
        "all_ages_code": ALL_AGES,
        "columns": list(AGGREGATE_COLUMNS),
        "point_column": {
            "name": POINT_COLUMN,
            "definition": (
                "exact integer sum of value * full weight (MARSUPWT or HSUP_WGT, "
                "two implied decimals); estimate = point / point_denominator"
            ),
        },
        "record_count_column": {
            "name": RECORD_COUNT_COLUMN,
            "definition": "unweighted records with a nonzero value in the cell",
        },
        "statistics": {spec.name: spec.to_manifest() for spec in STATISTICS},
        "replicate_method": {
            "method": "successive_difference_replication",
            "replicate_count": REPLICATE_COUNT,
            "variance_factor": f"4/{REPLICATE_COUNT}",
            "theta_0": "rep_0 (pwwgt0, the Census full-sample replicate weight)",
            "columns": list(REPLICATE_COLUMNS),
            "column_definition": (
                "rep_r = sum(value * pwwgt_r) * 100 / point_denominator, in "
                "estimate units"
            ),
            "variance": "4/160 * sum_r (theta_r - theta_0)^2, r = 1..160",
            "margin_of_error_90": "1.645 * standard error",
            "reference": "cpsmar26 Appendix G Source and Accuracy Statement, Formula (2)",
        },
        "invariant_checks": {
            "person_replicate_join_one_to_one": {
                "persons": person_records,
                "replicate_rows": replicate_records,
                "passed": True,
            },
            "reference_person_one_per_household": {
                "households": household_count,
                "passed": True,
            },
            "hsup_wgt_equals_reference_person_marsupwt": {
                "households_checked": household_count,
                "mismatches": hsup_mismatches,
                "passed": True,
            },
            "gestfips_codes": {
                "count": int(observed_states.size),
                "codes": observed_states.tolist(),
                "passed": True,
            },
            "pwwgt0_equals_marsupwt_div_100": {
                "max_abs_difference": max_weight_difference,
                "tolerance": WEIGHT_ROUNDING_TOLERANCE,
                "passed": True,
            },
            "hsup_wgt_div_100_vs_reference_pwwgt0": {
                "max_abs_difference": household_weight_difference,
            },
            **checks,
        },
        "diagnostics": {
            "hfdval_not_allocated_definitions": {
                "kept": HFDVAL_NOT_ALLOCATED_DEFINITION,
                "national_point_cents": not_allocated_points,
            },
            "hfdval_max": int(universe_households["HFDVAL"].max(initial=0)),
            "hfoodno_topcode_9_households": int(
                np.count_nonzero(snap & (universe_households["HFOODNO"] == 9))
            ),
            "negative_replicate_weight_cells": int(np.count_nonzero(replicate_weights < 0)),
        },
        "row_count": table.num_rows,
        "output_filename": output.name,
        "output_sha256": _sha256(output),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


# ---------------------------------------------------------------------------
# Runner and executor


@dataclass(frozen=True)
class SDREstimate:
    estimate: Decimal
    standard_error: Decimal
    margin_of_error_90: Decimal


@dataclass(frozen=True)
class CPSASECPrepared:
    """One entity's aggregate rows, ready for SDR queries."""

    source_id: str
    entity: str
    weight: str
    dataset_version: str
    model_version: None
    statistics: Mapping[str, Mapping[str, Any]]
    geographies: frozenset[str]
    row_index: Mapping[tuple[str, str, int], int] = field(repr=False)
    points: np.ndarray = field(repr=False)
    record_counts: np.ndarray = field(repr=False)
    replicates: np.ndarray = field(repr=False)


def _numeric(value: Any, constraint: Mapping[str, Any]) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"CPS ASEC age constraint value is not numeric: {constraint!r}")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError(
            f"CPS ASEC age constraint value is not numeric: {constraint!r}"
        ) from error
    if not number.is_finite():
        raise ValueError(
            f"CPS ASEC age constraint value is not a finite number: {constraint!r}"
        )
    return number


AGE_OPERATOR_ALIASES = {"==": "eq", "!=": "ne", ">": "gt", ">=": "gte", "<": "lt", "<=": "lte"}


def _age_predicate(
    constraint: Mapping[str, Any],
) -> tuple[Callable[[int], bool], frozenset[Decimal]]:
    """Return a constraint's test and the numbers it compares ages against."""

    operator = constraint.get("operator")
    operator = AGE_OPERATOR_ALIASES.get(operator, operator)
    value = constraint.get("value")
    if operator == "in":
        if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
            raise ValueError(f"CPS ASEC age 'in' constraint needs a list: {constraint!r}")
        members = frozenset(_numeric(item, constraint) for item in value)
        return (lambda age: Decimal(age) in members), members
    bound = _numeric(value, constraint)
    operations: dict[str, Callable[[int], bool]] = {
        "eq": lambda age: Decimal(age) == bound,
        "ne": lambda age: Decimal(age) != bound,
        "gt": lambda age: Decimal(age) > bound,
        "gte": lambda age: Decimal(age) >= bound,
        "lt": lambda age: Decimal(age) < bound,
        "lte": lambda age: Decimal(age) <= bound,
    }
    if operator not in operations:
        raise ValueError(f"unsupported CPS ASEC age constraint operator: {operator!r}")
    return operations[operator], frozenset({bound})


def _open_code_ages(low: int, boundaries: Iterable[Decimal]) -> tuple[int, ...]:
    """Integer ages >= low that decide a conjunction for every age >= low.

    Each supported test (==, !=, <, <=, >, >=, in) can differ between
    consecutive integer ages a and a + 1 only when one of its numbers b lies in
    [a, a + 1], and then both a and a + 1 are among floor(b) - 1, floor(b) and
    floor(b) + 1.  So a conjunction that takes both truth values at ages >= low
    takes both on the returned ages.  low itself gives the value when no number
    is near or above it, and floor(b) + 1 is an age beyond each number.
    """

    ages = {low}
    for boundary in boundaries:
        floor = int(boundary.to_integral_value(rounding=ROUND_FLOOR))
        ages.update(age for age in range(floor - 1, floor + 2) if age >= low)
    return tuple(sorted(ages))


def select_age_codes(constraints: Iterable[Mapping[str, Any]]) -> tuple[int, ...]:
    """Return the A_AGE codes wholly inside the conjunction of age constraints.

    A code is selected only when the conjunction has one truth value for every
    integer age the code covers: each single year 0..79, every age 80..84 for
    the closed 80-84 code, and every integer age >= 85 for the open 85+ code.
    Closed codes are tested age by age.  The open code is tested at 85 and at
    every integer age >= 85 within one of a number the constraints compare
    against, which finds every age where a supported test can change value
    (see _open_code_ages).  Raises when any code is split (for example a bound
    inside 80-84, age >= 90, age <= 130 or age != 131), or when no code is
    selected.
    """

    parsed = [_age_predicate(constraint) for constraint in constraints]
    predicates = [predicate for predicate, _ in parsed]
    boundaries = [number for _, numbers in parsed for number in numbers]
    selected: list[int] = []
    for code in AGE_CODES:
        low, high = AGE_CODE_INTERVALS[code]
        ages = _open_code_ages(low, boundaries) if high is None else range(low, high + 1)
        outcomes = {
            all(predicate(age) for predicate in predicates)
            for age in ages
        }
        if outcomes == {True, False}:
            label = f"{low}+" if high is None else f"{low}-{high}"
            raise ValueError(
                f"CPS ASEC age constraint splits top-coded A_AGE code {code} "
                f"(ages {label})"
            )
        if True in outcomes:
            selected.append(code)
    if not selected:
        raise ValueError("CPS ASEC age constraints select no A_AGE codes")
    return tuple(selected)


def estimate_with_sdr(query: AggregateQuery, prepared: CPSASECPrepared) -> SDREstimate:
    """Evaluate one additive query and its 160 successive-difference replicates."""

    if query.operation != "weighted_sum":
        raise ValueError("CPS ASEC SDR execution supports weighted sums only")
    if query.denominator_expression is not None:
        raise ValueError("CPS ASEC SDR execution does not support denominators")
    if query.weight != prepared.weight:
        raise ValueError(
            f"CPS ASEC {prepared.entity} queries require the {prepared.weight} weight, "
            f"not {query.weight!r}"
        )
    statistic = (
        ENTITY_ONES[prepared.entity]
        if query.value_expression == "__ones__"
        else query.value_expression
    )
    spec = prepared.statistics.get(statistic)
    if spec is None:
        raise ValueError(
            f"{statistic!r} is not a CPS ASEC {prepared.entity} statistic"
        )

    geographies: list[str] = []
    age_constraints: list[Mapping[str, Any]] = []
    for constraint in query.constraints:
        if not isinstance(constraint, Mapping):
            raise ValueError(f"unsupported CPS ASEC constraint: {constraint!r}")
        if "domain" in constraint:
            continue  # the planner has already gated universe domains
        if "dimension" in constraint:
            if constraint["dimension"] != "__geography__":
                raise ValueError(
                    f"unsupported CPS ASEC dimension: {constraint['dimension']!r}"
                )
            geographies.append(constraint.get("value"))
            continue
        if "variable" in constraint:
            if constraint["variable"] != "age":
                raise ValueError(
                    f"unsupported CPS ASEC constraint variable: {constraint['variable']!r}"
                )
            age_constraints.append(constraint)
            continue
        raise ValueError(f"unsupported CPS ASEC constraint: {constraint!r}")
    if len(geographies) != 1:
        raise ValueError("CPS ASEC queries need exactly one __geography__ equality")
    geography = geographies[0]
    if not isinstance(geography, str) or geography not in prepared.geographies:
        raise ValueError(f"unknown CPS ASEC geography: {geography!r}")

    if age_constraints:
        if not spec["age_grain"]:
            raise ValueError(f"CPS ASEC statistic {statistic} has no age grain")
        ages = select_age_codes(age_constraints)
    else:
        ages = (ALL_AGES,)
    rows = []
    for age in ages:
        key = (statistic, geography, age)
        if key not in prepared.row_index:
            raise ValueError(f"CPS ASEC aggregate has no row for {key}")
        rows.append(prepared.row_index[key])

    point_total = sum(int(prepared.points[row]) for row in rows)
    estimate = Decimal(point_total) / Decimal(int(spec["point_denominator"]))
    thetas = prepared.replicates[rows].sum(axis=0)
    theta_0 = Decimal(str(float(thetas[0])))
    variance = SDR_FACTOR * sum(
        ((Decimal(str(float(theta))) - theta_0) ** 2 for theta in thetas[1:]),
        start=Decimal(0),
    )
    standard_error = variance.sqrt()
    return SDREstimate(
        estimate=estimate,
        standard_error=standard_error,
        margin_of_error_90=standard_error * MOE90_Z,
    )


class CPSASECRunner:
    """Expose checksum-verified raw CPS ASEC aggregates to the shared harness."""

    def __init__(self, aggregate_path: str | Path, release: CPSASECRelease | int) -> None:
        self.release = release_for(release)
        self.aggregate_path = Path(aggregate_path)
        self.manifest_path = self.aggregate_path.with_suffix(".manifest.json")
        self._manifest = self._load_manifest()
        self._prepared: dict[str, CPSASECPrepared] = {}

    def _load_manifest(self) -> dict[str, Any]:
        if not self.aggregate_path.is_file():
            raise FileNotFoundError(
                f"CPS ASEC aggregate file does not exist: {self.aggregate_path}"
            )
        if not self.manifest_path.is_file():
            raise FileNotFoundError(
                f"CPS ASEC aggregate manifest does not exist: {self.manifest_path}"
            )
        manifest = json.loads(self.manifest_path.read_text())
        if manifest.get("schema_version") != AGGREGATE_SCHEMA:
            raise ValueError("unsupported CPS ASEC aggregate manifest schema")
        if manifest.get("release") != self.release.survey_year:
            raise ValueError(
                f"CPS ASEC aggregate release {manifest.get('release')!r} is not "
                f"the requested {self.release.survey_year} release"
            )
        if manifest.get("source_id") != self.release.source_id:
            raise ValueError("CPS ASEC aggregate source id does not match the release")
        if manifest.get("dataset_version") != self.release.dataset_version:
            raise ValueError("CPS ASEC aggregate dataset version is not the pinned release")
        inputs = manifest.get("inputs") or {}
        zip_input = inputs.get("zip") or {}
        # The builder writes each member's registry record (filename, sha256,
        # record_count) after checking the count it read against it, so a
        # difference in any field means another release or another builder.
        pinned_members = {
            role: member.to_manifest() for role, member in self.release.members.items()
        }
        if (
            zip_input.get("sha256") != self.release.zip_sha256
            or inputs.get("members") != pinned_members
        ):
            raise ValueError("CPS ASEC aggregate inputs do not match the release registry")
        # Estimates divide points by each statistic's point_denominator, and the
        # builder scaled the replicate columns by it: a sidecar whose definitions
        # differ from STATISTICS describes some other table.
        if manifest.get("statistics") != {
            spec.name: spec.to_manifest() for spec in STATISTICS
        }:
            raise ValueError(
                "CPS ASEC aggregate statistic definitions do not match the adapter"
            )
        if manifest.get("output_sha256") != _sha256(self.aggregate_path):
            raise ValueError("CPS ASEC aggregate hash does not match its manifest")
        parquet = pq.ParquetFile(self.aggregate_path)
        row_count = parquet.metadata.num_rows
        if row_count != manifest.get("row_count"):
            raise ValueError("CPS ASEC aggregate row count does not match its manifest")
        # Matching the sidecar only shows the table is the one the sidecar
        # describes.  The builder always writes the fixed aggregate_grid(), so
        # check the table against the adapter's own definitions as well: a
        # dropped, repeated or substituted row fails here, before a query
        # reaches it.
        grid = aggregate_grid()
        if row_count != len(grid):
            raise ValueError(
                f"CPS ASEC aggregate has {row_count} rows; the adapter's statistic "
                f"grid has {len(grid)}"
            )
        missing_columns = sorted(set(KEY_COLUMNS) - set(parquet.schema_arrow.names))
        if missing_columns:
            raise ValueError(
                "CPS ASEC aggregate is missing columns: " + ", ".join(missing_columns)
            )
        keys = parquet.read(columns=list(KEY_COLUMNS))
        found = set(zip(*(keys[name].to_pylist() for name in KEY_COLUMNS), strict=True))
        expected = set(grid)
        # With row_count == len(grid), equal key sets also rule out repeated rows.
        if found != expected:
            missing = sorted(expected - found, key=repr)
            unexpected = sorted(found - expected, key=repr)
            raise ValueError(
                "CPS ASEC aggregate rows do not match the adapter's statistic grid: "
                f"{len(missing)} missing {missing[:3]}, "
                f"{len(unexpected)} unexpected {unexpected[:3]}"
            )
        return manifest

    @property
    def input_manifest(self) -> dict[str, Any]:
        return dict(self._manifest)

    def _load(self, entity: str) -> CPSASECPrepared:
        if entity in self._prepared:
            return self._prepared[entity]
        table = pq.read_table(self.aggregate_path)
        if table.num_rows != self._manifest.get("row_count"):
            raise ValueError("CPS ASEC aggregate row count does not match its manifest")
        missing = sorted(set(AGGREGATE_COLUMNS) - set(table.column_names))
        if missing:
            raise ValueError(
                "CPS ASEC aggregate is missing columns: " + ", ".join(missing)
            )
        entities = np.asarray(table["entity"].to_pylist(), dtype=object)
        selected = np.flatnonzero(entities == entity)
        statistics = table["statistic"].to_pylist()
        geographies = table["__geography__"].to_pylist()
        ages = table["age"].to_numpy()
        row_index: dict[tuple[str, str, int], int] = {}
        for position, row in enumerate(selected):
            key = (statistics[row], geographies[row], int(ages[row]))
            if key in row_index:
                raise ValueError(f"CPS ASEC aggregate repeats the row {key}")
            row_index[key] = position
        points = table[POINT_COLUMN].to_numpy()[selected]
        record_counts = table[RECORD_COUNT_COLUMN].to_numpy()[selected]
        replicates = np.column_stack(
            [table[name].to_numpy()[selected] for name in REPLICATE_COLUMNS]
        )
        # Execution takes denominators and age grains from the adapter's own
        # definitions, which _load_manifest has checked the sidecar against.
        specs = {
            spec.name: spec.to_manifest() for spec in STATISTICS if spec.entity == entity
        }
        prepared = CPSASECPrepared(
            source_id=self.release.source_id,
            entity=entity,
            weight=ENTITY_WEIGHTS[entity],
            dataset_version=self.release.dataset_version,
            model_version=None,
            statistics=specs,
            geographies=frozenset(geographies[row] for row in selected),
            row_index=row_index,
            points=points,
            record_counts=record_counts,
            replicates=replicates,
        )
        self._prepared[entity] = prepared
        return prepared

    def prepare(self, group: RunGroup) -> CPSASECPrepared:
        if group.source_id != self.release.source_id:
            raise ValueError(f"CPS ASEC runner cannot execute {group.source_id!r}")
        if (
            group.population_period != self.release.population_period
            or group.policy_period is not None
        ):
            raise ValueError(
                f"CPS ASEC runner is pinned to native {self.release.population_period} data"
            )
        if group.geography_method != GEOGRAPHY_METHOD:
            raise ValueError(
                f"CPS ASEC runner supports only {GEOGRAPHY_METHOD} geography"
            )
        if group.entity not in ENTITY_WEIGHTS:
            raise ValueError("CPS ASEC runner exposes only the person and household entities")
        prepared = self._load(group.entity)
        allowed = {
            "__geography__",
            "age",
            prepared.weight,
            *prepared.statistics,
        }
        unknown = sorted(set(group.required_variables) - allowed)
        if unknown:
            raise ValueError(
                f"CPS ASEC {group.entity} aggregate cannot supply: " + ", ".join(unknown)
            )
        return prepared


def execute_cps_asec(
    groups: Iterable[RunGroup],
    capabilities: Iterable[CapabilityResult],
    runner: CPSASECRunner,
) -> tuple[EvaluationResult, ...]:
    """Execute CPS ASEC cells while retaining replicate-weight diagnostics."""

    capability_values = tuple(capabilities)
    by_cell = {
        (capability.source_id, capability.fact_key): capability
        for capability in capability_values
    }
    results: list[EvaluationResult] = []
    for group in groups:
        prepared = runner.prepare(group)
        for fact_key in group.fact_keys:
            capability = by_cell[(group.source_id, fact_key)]
            if capability.query is None:
                raise ValueError(
                    f"CPS ASEC execution received an unsupported fact {fact_key}"
                )
            diagnostic = estimate_with_sdr(capability.query, prepared)
            results.append(
                EvaluationResult.from_capability(
                    capability,
                    estimate=diagnostic.estimate,
                    dataset_version=prepared.dataset_version,
                    model_version=prepared.model_version,
                    standard_error=diagnostic.standard_error,
                    margin_of_error_90=diagnostic.margin_of_error_90,
                )
            )
    validate_results(capability_values, results)
    return tuple(results)
