"""scripts/verify_cps_asec_adapter.py on a synthetic release, and its committed results."""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import io
import json
import shutil
import zipfile
from collections import Counter
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import pytest

from evaluation_harness.adapters.cps_asec import (
    HFDVAL_NOT_ALLOCATED_DEFINITION,
    HOUSEHOLD_COLUMNS,
    MOE90_Z,
    PERSON_COLUMNS,
    RELEASES,
    STATE_FIPS_CODES,
    STATE_GEOIDS,
    US_GEOID,
    CPSASECMember,
    CPSASECRelease,
    build_cps_asec_aggregates,
)
from evaluation_harness.contracts import FactContract, TypedPeriod
from evaluation_harness.cps_asec_alignments import FNS_BENEFITS_MEASURE
from evaluation_harness.integration import _load_facts, load_integration_overview
from evaluation_harness.mappings import MappingRegistry
from scripts import verify_cps_asec_adapter
from scripts.run_full_chronicle_evaluation import EVALUATION_EXCLUDED_GEOGRAPHY_IDS
from scripts.verify_cps_asec_adapter import (
    COVERAGE_SCHEMA,
    EXCLUDED_FACT_KEY,
    EXPECTED_2025,
    EXPECTED_2026,
    FNS_FIXTURE as VERIFIER_FNS_FIXTURE,
    MAPPING_NOTES,
    REASON_TEXT,
    RESULTS_SCHEMA,
    RUN_EXCLUDED_GEOGRAPHY_IDS,
    TERRITORY_FACT_ENTITY,
    TERRITORY_FACT_LEVEL,
    TERRITORY_FACT_UNIT,
    SnapExpectation,
    SurveyExpectation,
    VerificationFailure,
    build_coverage_report,
    check_fns_fixture_manifest,
    check_verification_fixture_manifest,
    load_fact_directory,
    main,
    verify_release_2026,
    verify_survey_side,
    write_results_block,
)


ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "integrations" / "census_cps_asec_2026"
FNS_FIXTURE = INTEGRATION / "fns_monthly_fixture" / "facts.jsonl"
RESULTS = json.loads((INTEGRATION / "verification_results.json").read_text())
COVERAGE_PATH = INTEGRATION / "coverage_report.json"
PIN = "chronicle-7917ea815df710fb20db076b"
MONTHS = tuple(f"2025-{month:02d}" for month in range(1, 13))
SSI_UNDER_18 = "ledger.aggregate_fact.v2:71d904cf7405557c6af27ee7"
CHECKS_2026 = {
    "fixture_facts_executable",
    "fixture_facts_are_january_anchors",
    "january_facts_are_declared_anchors",
    "anchors_cover_nation_and_51_states",
    "anchors_executable",
    "anchors_scored_only_where_the_mapping_is_exact",
    "other_months_executable_and_unscored",
    "national_estimate_to_the_cent",
    "national_benchmark_exact",
    "national_share_to_a_tenth_of_a_point",
    "state_estimates_sum_to_national_in_cents",
    "fixture_state_estimates_to_the_cent",
    "territory_difference_is_guam_and_virgin_islands",
    "every_snap_anchor_has_positive_se_and_moe90",
    "national_se_within_a_dollar",
    "not_allocated_estimate_to_the_cent",
    "not_allocated_share_to_a_tenth_of_a_point",
}
FIXTURE_STATES = (
    "0400000US06",
    "0400000US36",
    "0400000US48",
    "0400000US42",
    "0400000US37",
    "0400000US22",
    "0400000US35",
    "0400000US11",
    "0400000US56",
)
STATE_INDEX = {geography: position for position, geography in enumerate(STATE_GEOIDS)}

# ---------------------------------------------------------------------------
# Synthetic release
#
# One SNAP household per state (index i = 0..50 in GESTFIPS order): 1,000
# households (HSUP_WGT 100,000 with two implied decimals) reporting
# HFDVAL = 100 * (i + 1); the amount is allocated when i % 3 == 0. Each
# household's reference person carries replicate weights 1,000 + 0.5 for
# replicates 1-120 and 1,000 - 0.5 for 121-160, so every replicate total
# differs from X_0 by 0.5 * sum(HFDVAL) = 66,300 and the national SE is
# sqrt(4/160 * 160 * 66,300^2) = 132,600. The deltas do not cancel (their
# mean is 33,150), so deviations about the replicate mean give 114,834.97,
# a 4/159 factor 133,016.33 and a dropped replicate 132,184.98; each fails
# the $1 check.
#
# FNS: each state pays 25,000 * (i + 1) a month, so its calendar year is
# 300,000 * (i + 1) and the 51 states sum to 397,800,000. The US Summary row
# adds 1,000 a month for the territories, which the benchmark leaves out.

SIGNS = (0, *(1 if replicate <= 120 else -1 for replicate in range(1, 161)))
WEIGHT = 100_000
DELTA = 0.5
TERRITORY_MONTHLY = Decimal(1_000)
PERSON_DEFAULTS = {name: 0 for name in PERSON_COLUMNS} | {
    "NOW_CAID": 2,
    "NOW_MCAID": 2,
    "NOW_PCHIP": 2,
    "MRK": 2,
}
SYNTHETIC_2026 = SnapExpectation(
    national_estimate=Decimal("132600000"),
    national_benchmark=Decimal("397800000"),
    share_percent=Decimal("33.3"),
    national_standard_error=Decimal("132600"),
    not_allocated_share_percent=Decimal("22.6"),
    # The 34 states with i % 3 != 0: 1,000 households * 100 * (1,326 - 425).
    not_allocated_estimate=Decimal("90100000"),
    territory_difference=12 * TERRITORY_MONTHLY,
    state_estimates={
        geography: Decimal(100_000 * (STATE_INDEX[geography] + 1)) for geography in FIXTURE_STATES
    },
    state_estimates_source="synthetic: 1,000 households reporting 100 * (i + 1)",
)
SYNTHETIC_2025 = SurveyExpectation(
    national_estimate=Decimal("132600000"),
    national_standard_error=Decimal("132600"),
    cited_fns_benchmark=Decimal("397800000"),
    cited_fns_benchmark_basis="synthetic calendar-year total",
)


def _dataset(persons: dict[int, dict] | None = None) -> dict[str, list[dict]]:
    """The synthetic records; ``persons`` overrides person fields by state index."""

    dataset: dict[str, list[dict]] = {"households": [], "persons": [], "replicates": []}
    for index, state in enumerate(STATE_FIPS_CODES):
        sequence = index + 1
        dataset["households"].append(
            {
                "H_IDNUM": 9_000 + sequence,
                "H_SEQ": sequence,
                "H_HHTYPE": 1,
                "HSUP_WGT": WEIGHT,
                "GESTFIPS": state,
                "HFOODSP": 1,
                "HFDVAL": 100 * sequence,
                "HFOODNO": 2,
                "HFOODMO": 12,
                "I_HFDVAL": 1 if index % 3 == 0 else 0,
                "I_HFOODS": 0,
            }
        )
        dataset["persons"].append(
            {
                "PERIDNUM": sequence * 100 + 41,
                **PERSON_DEFAULTS,
                "PH_SEQ": sequence,
                "PPPOS": 41,
                "PERRP": 40,
                "A_AGE": 40,
                "MARSUPWT": WEIGHT,
                **(persons or {}).get(index, {}),
            }
        )
        full = WEIGHT / 100
        dataset["replicates"].append(
            {
                "PPPOS": 41,
                "h_seq": sequence,
                **{f"pwwgt{index}": full + SIGNS[index] * DELTA for index in range(161)},
            }
        )
    return dataset


def _csv(rows: list[dict], columns: list[str]) -> str:
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def _build(
    directory: Path, template: CPSASECRelease, persons: dict[int, dict] | None = None
) -> tuple[Path, CPSASECRelease]:
    dataset = _dataset(persons)
    members = {
        template.household.filename: _csv(
            dataset["households"], ["H_IDNUM", *HOUSEHOLD_COLUMNS]
        ),
        template.person.filename: _csv(dataset["persons"], ["PERIDNUM", *PERSON_COLUMNS]),
        template.replicate.filename: _csv(
            dataset["replicates"], ["PPPOS", "h_seq", *(f"pwwgt{i}" for i in range(161))]
        ),
    }
    archive = directory / template.zip_filename
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as stream:
        for filename, text in members.items():
            stream.writestr(filename, text)

    def member(role: CPSASECMember) -> CPSASECMember:
        payload = members[role.filename].encode()
        return CPSASECMember(
            filename=role.filename,
            sha256=hashlib.sha256(payload).hexdigest(),
            record_count=payload.count(b"\n") - 1,
        )

    release = dataclasses.replace(
        template,
        zip_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        household=member(template.household),
        person=member(template.person),
        replicate=member(template.replicate),
    )
    output = directory / f"cps_asec_{template.survey_year}.parquet"
    build_cps_asec_aggregates(release, archive, output)
    return output, release


def _write_facts(path: Path, facts) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(fact.to_json() + "\n" for fact in facts))
    return path


def _write_fns_facts(path: Path, facts) -> Path:
    """FNS monthly facts and the manifest.json the verifier requires beside them."""

    _write_facts(path, facts)
    path.with_name("manifest.json").write_text(
        json.dumps(
            {
                "fact_count": len(_load_facts(path)),
                "normalized_facts_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    )
    return path


SYNTHETIC_FACTS_ORIGIN = {
    "in_pinned_snapshot": False,
    "reason": "synthetic values of the ten verification facts",
}


def _write_fixture_manifest(facts_path: Path, **overrides) -> Path:
    """A snapshot_manifest.json that records the fixture's hash, fact count and pin."""

    manifest = {
        "fact_count": len(_load_facts(facts_path)),
        "facts_origin": SYNTHETIC_FACTS_ORIGIN,
        "normalized_facts_sha256": hashlib.sha256(facts_path.read_bytes()).hexdigest(),
        "snapshot_id": PIN,
        **overrides,
    }
    path = facts_path.with_name("snapshot_manifest.json")
    path.write_text(json.dumps(manifest))
    return path


def _synthetic_monthly() -> list[FactContract]:
    index = {geography: position for position, geography in enumerate(STATE_GEOIDS)}
    states_total = Decimal(25_000) * sum(range(1, 52))
    return [
        replace(
            fact,
            value=(
                states_total + TERRITORY_MONTHLY
                if fact.geography_id == US_GEOID
                else Decimal(25_000 * (index[fact.geography_id] + 1))
            ),
        )
        for fact in _load_facts(FNS_FIXTURE)
    ]


@dataclass(frozen=True)
class Synthetic:
    aggregate: Path
    release: CPSASECRelease
    fns: Path
    integration: Path
    monthly: tuple[FactContract, ...]


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory: pytest.TempPathFactory) -> Synthetic:
    directory = tmp_path_factory.mktemp("cps_asec_verify")
    aggregate, release = _build(directory, RELEASES[2026])
    monthly = tuple(_synthetic_monthly())
    fns = _write_fns_facts(directory / "fns" / "facts.jsonl", monthly)

    # A copy of the integration whose ten verification facts carry the
    # synthetic values, so they stay rows of the synthetic FNS fixture.
    integration = directory / "integration"
    integration.mkdir()
    shutil.copy(INTEGRATION / "overview.yaml", integration / "overview.yaml")
    shutil.copy(INTEGRATION / "mappings.yaml", integration / "mappings.yaml")
    real = load_integration_overview(INTEGRATION / "overview.yaml")
    by_key = {fact.fact_key: fact for fact in monthly}
    fixture_facts = _write_facts(
        integration / "chronicle_snapshot_fixture" / "facts.jsonl",
        [by_key[fact.fact_key] for fact in real.verification_facts],
    )
    _write_fixture_manifest(fixture_facts)
    return Synthetic(aggregate, release, fns, integration, monthly)


@pytest.fixture(scope="module")
def synthetic_2025(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, CPSASECRelease]:
    return _build(tmp_path_factory.mktemp("cps_asec_verify_2025"), RELEASES[2025])


def _verify(synthetic: Synthetic, **overrides):
    arguments = {
        "release": synthetic.release,
        "fns_facts_path": synthetic.fns,
        "integration_dir": synthetic.integration,
        "expected": SYNTHETIC_2026,
    }
    arguments.update(overrides)
    aggregate = arguments.pop("aggregate", synthetic.aggregate)
    return verify_release_2026(aggregate, **arguments)


def _percent(numerator: Decimal, denominator: Decimal) -> Decimal:
    return (numerator / denominator * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_EVEN)


# ---------------------------------------------------------------------------
# Default mode


def test_default_mode_passes_on_the_synthetic_release(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    block = _verify(synthetic)
    national = block["national"]
    rows = {row["geography_id"]: row for row in block["rows"]}

    assert block["all_passed"] is True
    assert {check["check"] for check in block["checks"]} == CHECKS_2026
    assert all(check["passed"] for check in block["checks"])
    assert national["estimate"] == Decimal("132600000")
    assert national["benchmark_value"] == Decimal("397800000")
    assert national["share_percent"] == Decimal("33.3")
    assert abs(national["standard_error"] - Decimal("132600")) <= Decimal("0.01")
    assert national["margin_of_error_90"] == national["standard_error"] * MOE90_Z
    assert Decimal(str(national["territory_difference"])) == 12 * TERRITORY_MONTHLY
    assert Decimal(str(national["us_summary_calendar_year_total"])) == Decimal("397812000")
    assert block["not_allocated"]["estimate"] == Decimal("90100000")
    assert block["not_allocated"]["share_of_benchmark_percent"] == Decimal("22.6")
    assert block["not_allocated"]["share_of_estimate_percent"] == Decimal("67.9")
    assert block["state_sums"]["estimate_cents"] == 13_260_000_000
    assert block["state_sums"]["benchmark"] == Decimal("397800000")
    assert block["integration_chronicle_snapshot_id"] == PIN
    assert "chronicle_snapshot_id" not in block
    # Only the checked claim, and the manifest that holds the rest, by hash;
    # the manifest's unchecked "reason" is not copied.
    manifest = synthetic.integration / "chronicle_snapshot_fixture" / "snapshot_manifest.json"
    assert block["facts_origin"] == {
        "in_pinned_snapshot": False,
        "manifest": "snapshot_manifest.json",
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
    }
    assert block["inputs"]["fns_monthly_manifest_sha256"] == hashlib.sha256(
        synthetic.fns.with_name("manifest.json").read_bytes()
    ).hexdigest()
    assert block["expected_state_estimates"]["values"] == SYNTHETIC_2026.state_estimates
    assert block["alignment_diagnostics"]["alignment_count"] == 624
    # Alignment declarations: one anchor per FNS group. Whether a cell is
    # scored also needs an exact mapping, which SNAP benefits no longer is.
    assert block["alignment_diagnostics"]["score_eligible_alignments"] == 52
    assert len(rows) == 52
    assert sum(row["in_verification_fixture"] for row in rows.values()) == 10
    # After the 2026-11-30 definitional audit the SNAP benefits mapping is
    # approximate (interview state vs issuing state; Guam or USVI SNAP of people
    # in a state by the interview, inferred), so every anchor is executed and
    # none is scored.
    assert not any(row["score_eligible"] for row in rows.values())
    for index, geography in enumerate(STATE_GEOIDS):
        assert rows[geography]["estimate"] == Decimal(100_000 * (index + 1))
        assert rows[geography]["benchmark_value"] == Decimal(300_000 * (index + 1))
        assert rows[geography]["benchmark_period"] == "calendar_year:2025"
        assert rows[geography]["score_eligible"] is False

    path = tmp_path / "verification_results.json"
    write_results_block(path, "release_2026", block)
    payload = json.loads(path.read_text())
    assert payload["schema_version"] == RESULTS_SCHEMA
    assert Decimal(payload["release_2026"]["national"]["estimate"]) == Decimal("132600000")
    write_results_block(path, "release_2025", {"marker": True})
    assert set(json.loads(path.read_text())) == {
        "schema_version",
        "integration_id",
        "release_2025",
        "release_2026",
    }


def test_the_standard_error_is_checked_to_the_dollar(synthetic: Synthetic) -> None:
    _verify(synthetic, expected=replace(SYNTHETIC_2026, national_standard_error=Decimal("132600.99")))
    _verify(synthetic, expected=replace(SYNTHETIC_2026, national_standard_error=Decimal("132599.01")))
    for wrong in ("132601.01", "132598.99"):
        with pytest.raises(VerificationFailure, match="national_se_within_a_dollar"):
            _verify(
                synthetic,
                expected=replace(SYNTHETIC_2026, national_standard_error=Decimal(wrong)),
            )


def test_common_replicate_mistakes_move_the_synthetic_se_by_more_than_a_dollar(
    synthetic: Synthetic,
) -> None:
    import math

    import pyarrow.parquet as pq

    table = pq.read_table(synthetic.aggregate).to_pylist()
    row = next(
        item
        for item in table
        if item["statistic"] == "HFDVAL" and item["__geography__"] == US_GEOID and item["age"] == -1
    )
    # Replicate sums are in the statistic's units (dollars here), as the adapter reads them.
    replicates = [Decimal(str(float(row[f"rep_{index}"]))) for index in range(161)]
    deltas = [value - replicates[0] for value in replicates[1:]]
    assert sorted(set(deltas)) == [Decimal(-66300), Decimal(66300)]
    mean = sum(deltas, Decimal(0)) / 160
    assert mean == Decimal(33150)

    def se(squares: Decimal, factor: Decimal) -> float:
        return math.sqrt(float(factor * squares))

    correct = se(sum(delta**2 for delta in deltas), Decimal(4) / 160)
    about_the_mean = se(sum((delta - mean) ** 2 for delta in deltas), Decimal(4) / 160)
    factor_159 = se(sum(delta**2 for delta in deltas), Decimal(4) / 159)
    dropped_last = se(sum(delta**2 for delta in deltas[:-1]), Decimal(4) / 160)

    assert correct == 132600
    assert round(about_the_mean, 2) == 114834.97
    assert round(factor_159, 2) == 133016.33
    assert round(dropped_last, 2) == 132184.98
    for wrong in (about_the_mean, factor_159, dropped_last):
        assert abs(Decimal(str(wrong)) - SYNTHETIC_2026.national_standard_error) > 1
    # The adapter's SE, through the verifier, is the correct one.
    block = _verify(synthetic)
    assert abs(block["national"]["standard_error"] - Decimal(132600)) <= Decimal("0.000001")


@pytest.mark.parametrize(
    "field, value, check",
    [
        ("national_estimate", Decimal("132600000.01"), "national_estimate_to_the_cent"),
        ("national_estimate", Decimal("132599999.99"), "national_estimate_to_the_cent"),
        ("national_benchmark", Decimal("397800001"), "national_benchmark_exact"),
        ("share_percent", Decimal("33.4"), "national_share_to_a_tenth_of_a_point"),
        ("not_allocated_share_percent", Decimal("22.7"), "not_allocated_share_to_a_tenth_of_a_point"),
        # One cent either way leaves the rounded share at 22.6%.
        ("not_allocated_estimate", Decimal("90100000.01"), "not_allocated_estimate_to_the_cent"),
        ("not_allocated_estimate", Decimal("90099999.99"), "not_allocated_estimate_to_the_cent"),
        ("territory_difference", Decimal("12001"), "territory_difference_is_guam_and_virgin_islands"),
        (
            "state_estimates",
            {**SYNTHETIC_2026.state_estimates, "0400000US06": Decimal("500000.01")},
            "fixture_state_estimates_to_the_cent",
        ),
        (
            "state_estimates",
            {key: value for key, value in SYNTHETIC_2026.state_estimates.items() if key != "0400000US56"},
            "fixture_state_estimates_to_the_cent",
        ),
    ],
)
def test_default_mode_fails_on_a_wrong_number(
    synthetic: Synthetic, field: str, value: Decimal, check: str
) -> None:
    with pytest.raises(VerificationFailure, match=check):
        _verify(synthetic, expected=replace(SYNTHETIC_2026, **{field: value}))


@pytest.mark.parametrize(
    "geography_id",
    [
        "0400000US06",  # a verification fact's state
        "0400000US01",  # a state outside the ten facts
    ],
)
def test_a_missing_month_fails_closed(
    synthetic: Synthetic, tmp_path: Path, geography_id: str
) -> None:
    facts = [
        fact
        for fact in synthetic.monthly
        if not (fact.geography_id == geography_id and fact.period.value == "2025-07")
    ]
    path = _write_fns_facts(tmp_path / "facts.jsonl", facts)

    # The state's group, and so the national group, has no alignment, so the
    # national verification fact (and California's) is not executable. Score
    # eligibility is no longer asked of the approximate SNAP benefit cells.
    with pytest.raises(VerificationFailure, match="verification facts must all be executable: "):
        _verify(synthetic, fns_facts_path=path)


def test_a_verification_fact_must_match_the_fns_fixture(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    real = load_integration_overview(INTEGRATION / "overview.yaml")
    changed = {real.verification_facts[0].fact_key}
    facts = [
        replace(fact, value=fact.value + 1) if fact.fact_key in changed else fact
        for fact in synthetic.monthly
    ]
    path = _write_fns_facts(tmp_path / "facts.jsonl", facts)

    with pytest.raises(VerificationFailure, match="differs from the FNS fixture"):
        _verify(synthetic, fns_facts_path=path)


def test_a_verification_fact_must_be_its_groups_january_anchor(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    # Swap the national January verification fact for its February twin. The
    # twin is a row of the FNS fixture, executes, and is unscored like every
    # SNAP benefit cell, so only the anchor check can refuse it.
    january = TypedPeriod(kind="month", value="2025-01")
    february = TypedPeriod(kind="month", value="2025-02")
    by_slot = {
        (fact.geography_id, fact.measure, fact.period): fact for fact in synthetic.monthly
    }
    national_january = by_slot[(US_GEOID, FNS_BENEFITS_MEASURE, january)]
    national_february = by_slot[(US_GEOID, FNS_BENEFITS_MEASURE, february)]
    integration = tmp_path / "integration"
    shutil.copytree(synthetic.integration, integration)
    facts_path = integration / "chronicle_snapshot_fixture" / "facts.jsonl"
    facts = _load_facts(facts_path)
    assert national_january.fact_key in {fact.fact_key for fact in facts}
    _write_facts(
        facts_path,
        [
            national_february if fact.fact_key == national_january.fact_key else fact
            for fact in facts
        ],
    )
    _write_fixture_manifest(facts_path)

    with pytest.raises(VerificationFailure, match="fixture_facts_are_january_anchors"):
        _verify(synthetic, integration_dir=integration)


@pytest.mark.parametrize("january", [False, True], ids=["february_instead", "both"])
def test_january_alone_must_be_the_declared_anchor(
    synthetic: Synthetic, monkeypatch: pytest.MonkeyPatch, january: bool
) -> None:
    # Declare the national February fact an anchor, in January's place or beside
    # it. Every estimate, benchmark and period is unchanged and nothing is
    # scored, so only the declaration check refuses the plan.
    real = verify_cps_asec_adapter.cps_asec_source_plan
    moved: list[str] = []

    def february_anchor(*args, **kwargs):
        plan, aligned = real(*args, **kwargs)
        national = {
            row.source_fact_key
            for row in aligned
            if row.metadata.get("geography_id") == US_GEOID
            and row.metadata.get("measure") == FNS_BENEFITS_MEASURE
        }
        period = {"month:2025-01": january, "month:2025-02": True}
        declarations = []
        for declaration in plan.alignments:
            key = declaration.source_period.canonical
            if declaration.fact_key in national and key in period:
                declaration = replace(declaration, score_eligible=period[key])
                moved.append(key)
            declarations.append(declaration)
        return replace(plan, alignments=tuple(declarations)), aligned

    _verify(synthetic)
    monkeypatch.setattr(verify_cps_asec_adapter, "cps_asec_source_plan", february_anchor)

    with pytest.raises(VerificationFailure) as failure:
        _verify(synthetic)
    assert str(failure.value).count('"check": ') == 1
    assert '"check": "january_facts_are_declared_anchors"' in str(failure.value)
    assert sorted(set(moved)) == ["month:2025-01", "month:2025-02"]


def _offsetting_july(monthly) -> list[FactContract]:
    """Alabama's July up 1,000 and Alaska's down 1,000: every checked total holds."""

    shift = {"0400000US01": Decimal(1_000), "0400000US02": Decimal(-1_000)}
    return [
        replace(fact, value=fact.value + shift[fact.geography_id])
        if fact.geography_id in shift and fact.period.value == "2025-07"
        else fact
        for fact in monthly
    ]


def test_an_fns_facts_file_without_a_manifest_fails(synthetic: Synthetic, tmp_path: Path) -> None:
    # Neither state is a verification fact's, and the 51-state national
    # benchmark, the nine fixture states and every estimate are unchanged, so
    # only the manifest requirement refuses the file.
    alternate = _write_facts(tmp_path / "alternate" / "facts.jsonl", _offsetting_july(synthetic.monthly))
    assert not alternate.with_name("manifest.json").exists()

    # main() passes --fns-facts straight through as fns_facts_path.
    with pytest.raises(VerificationFailure, match="FNS facts manifest .* is missing"):
        _verify(synthetic, fns_facts_path=alternate)

    # A manifest declares the input; it does not review it. With one, the file
    # runs, and the result names it by its hash, which differs from the
    # committed fixture's.
    _write_fns_facts(alternate, _load_facts(alternate))
    block = _verify(synthetic, fns_facts_path=alternate)
    assert block["inputs"]["fns_monthly_fixture_sha256"] == hashlib.sha256(
        alternate.read_bytes()
    ).hexdigest() != hashlib.sha256(synthetic.fns.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"facts_origin": {**SYNTHETIC_FACTS_ORIGIN, "in_pinned_snapshot": True}}, "records True"),
        ({"facts_origin": {"reason": "no pin claim"}}, "records None"),
        ({"facts_origin": {**SYNTHETIC_FACTS_ORIGIN, "in_pinned_snapshot": 0}}, "records 0"),
        ({"facts_origin": {**SYNTHETIC_FACTS_ORIGIN, "in_pinned_snapshot": "false"}}, "records 'false'"),
        ({"facts_origin": None}, "records None"),
        ({"snapshot_id": "chronicle-another-snapshot"}, "names snapshot 'chronicle-another-snapshot'"),
    ],
    ids=["in_pinned_snapshot_true", "no_claim", "zero", "string_false", "no_facts_origin", "other_snapshot"],
)
def test_the_verification_fixture_manifest_must_not_claim_the_pinned_snapshot(
    synthetic: Synthetic, tmp_path: Path, overrides: dict, message: str
) -> None:
    # The fixture's bytes and count are unchanged, so the hash check passes;
    # only the provenance check refuses the manifest.
    integration = tmp_path / "integration"
    shutil.copytree(synthetic.integration, integration)
    _write_fixture_manifest(integration / "chronicle_snapshot_fixture" / "facts.jsonl", **overrides)

    with pytest.raises(VerificationFailure, match=message):
        _verify(synthetic, integration_dir=integration)


def test_an_aggregate_that_does_not_match_its_manifest_fails(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    aggregate = tmp_path / synthetic.aggregate.name
    shutil.copy(synthetic.aggregate, aggregate)
    manifest = json.loads(synthetic.aggregate.with_suffix(".manifest.json").read_text())
    manifest["output_sha256"] = "0" * 64
    aggregate.with_suffix(".manifest.json").write_text(json.dumps(manifest))

    with pytest.raises(VerificationFailure, match="does not match its manifest"):
        _verify(synthetic, aggregate=aggregate)


@pytest.mark.parametrize(
    "overrides",
    [{"normalized_facts_sha256": "0" * 64}, {"fact_count": 9}, {"fact_count": 11}],
    ids=["wrong_hash", "nine_facts", "eleven_facts"],
)
def test_the_verification_fixture_must_match_its_manifest(
    synthetic: Synthetic, tmp_path: Path, overrides: dict
) -> None:
    integration = tmp_path / "integration"
    shutil.copytree(synthetic.integration, integration)
    _write_fixture_manifest(integration / "chronicle_snapshot_fixture" / "facts.jsonl", **overrides)

    with pytest.raises(
        VerificationFailure, match="verification fixture facts.jsonl .* does not match its manifest"
    ):
        _verify(synthetic, integration_dir=integration)


def test_the_verification_fixture_manifest_must_exist_and_describe_the_overview_facts(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    integration = tmp_path / "integration"
    shutil.copytree(synthetic.integration, integration)
    fixture = integration / "chronicle_snapshot_fixture"
    manifest = fixture / "snapshot_manifest.json"
    manifest.unlink()

    with pytest.raises(VerificationFailure, match="fixture or its manifest is missing"):
        _verify(synthetic, integration_dir=integration)

    # The overview reads its ten facts from reviewed/, while the fixture beside
    # the manifest holds ten other facts (the February rows) whose hash and
    # count the manifest records correctly.
    shutil.copytree(fixture, integration / "reviewed")
    overview = integration / "overview.yaml"
    overview.write_text(
        overview.read_text().replace(
            "verification_facts_file: chronicle_snapshot_fixture/facts.jsonl",
            "verification_facts_file: reviewed/facts.jsonl",
        )
    )
    assert "verification_facts_file: reviewed/facts.jsonl" in overview.read_text()
    geographies = {
        fact.geography_id for fact in _load_facts(integration / "reviewed" / "facts.jsonl")
    }
    february = [
        fact
        for fact in synthetic.monthly
        if fact.geography_id in geographies and fact.period.value == "2025-02"
    ]
    assert len(february) == 10
    _write_fixture_manifest(_write_facts(fixture / "facts.jsonl", february))

    with pytest.raises(VerificationFailure, match="verification facts are not the facts in"):
        _verify(synthetic, integration_dir=integration)


def test_all_facts_mode_refuses_the_2025_release() -> None:
    with pytest.raises(SystemExit, match="2026 release only"):
        main(["--aggregates", "unused.parquet", "--release", "2025", "--all-facts", "unused"])


# ---------------------------------------------------------------------------
# --release 2025: survey side


def test_survey_side_passes_and_cites_the_fns_total(
    synthetic_2025: tuple[Path, CPSASECRelease],
) -> None:
    aggregate, release = synthetic_2025
    block = verify_survey_side(aggregate, release=release, expected=SYNTHETIC_2025)

    assert block["all_passed"] is True
    assert block["release"] == 2025
    assert block["source_id"] == "census_cps_asec_2025"
    assert block["population_period"] == "calendar_year:2024"
    assert block["national"]["estimate"] == Decimal("132600000")
    assert block["cited_fns_benchmark"]["in_chronicle"] is False
    assert block["cited_fns_benchmark"]["share_percent"] == Decimal("33.3")
    assert block["state_sums"]["estimate_cents"] == block["state_sums"]["national_estimate_cents"]
    assert len(block["rows"]) == 52


def test_survey_side_fails_on_a_wrong_estimate(
    synthetic_2025: tuple[Path, CPSASECRelease],
) -> None:
    aggregate, release = synthetic_2025
    with pytest.raises(VerificationFailure, match="national_estimate_to_the_cent"):
        verify_survey_side(
            aggregate,
            release=release,
            expected=replace(SYNTHETIC_2025, national_estimate=Decimal("132600000.01")),
        )


def test_survey_side_refuses_an_aggregate_of_another_release(synthetic: Synthetic) -> None:
    with pytest.raises(ValueError, match="release"):
        verify_survey_side(synthetic.aggregate, release=RELEASES[2025], expected=SYNTHETIC_2025)


# ---------------------------------------------------------------------------
# --all-facts


def _fact(key: str, source: str, measure: str, period: str, geography_id: str, **fields):
    values = {
        "fact_key": key,
        "source": source,
        "jurisdiction": "US",
        "period": TypedPeriod.parse(period),
        "geography_level": "country" if geography_id == US_GEOID else "state",
        "geography_id": geography_id,
        "entity": "person",
        "measure": measure,
        "unit": "count",
        "value": Decimal(1000),
        "dimensions": {},
        "universe_constraints": (),
        "provenance_class": "administrative",
        "assertion": "observation",
        "aggregation": {"method": "sum"},
    }
    values.update(fields)
    return FactContract(**values)


def _age(operator: str, value: int) -> dict:
    return {"operator": operator, "role": "filter", "unit": "years", "value": value, "variable": "age"}


PERSONS = "usda_snap.monthly_participating_persons"
HOUSEHOLDS = "usda_snap.monthly_participating_households"


def _snap_measure(monthly, measure: str, entity: str, state_value: int, territory_extra: int):
    """The benefit facts recast as another FNS measure, with its own keys and values."""

    return [
        replace(
            fact,
            fact_key=f"{fact.fact_key}:{measure}",
            measure=measure,
            entity=entity,
            unit="count",
            value=Decimal(
                state_value * 51 + territory_extra if fact.geography_id == US_GEOID else state_value
            ),
        )
        for fact in monthly
    ]


def _territory_benefits(monthly, *, guam: int = 600, virgin_islands: int = 400):
    """Guam and US Virgin Islands benefit facts that sum to the US Summary's extra 1,000 a month."""

    return [
        replace(
            fact,
            fact_key=f"synthetic:{name}:{fact.period.value}",
            geography_level="state",
            geography_id=geography_id,
            value=Decimal(value),
        )
        for name, geography_id, value in (
            ("guam", "0400000US66", guam),
            ("virgin-islands", "0400000US78", virgin_islands),
        )
        for fact in monthly
        if fact.geography_id == US_GEOID
    ]


def _all_facts_directory(directory: Path, monthly, *, drop_key: str | None = None, **territory) -> Path:
    """Benefits, persons and households for twelve months, plus the two territories."""

    snap = [
        *monthly,
        *_snap_measure(monthly, PERSONS, "person", 2_000, 10),
        *_snap_measure(monthly, HOUSEHOLDS, "household", 1_000, 5),
    ]
    _write_facts(directory / "fns.jsonl", [fact for fact in snap if fact.fact_key != drop_key])
    _write_facts(directory / "territories.jsonl", _territory_benefits(monthly, **territory))
    return directory


def test_all_facts_mode_classifies_executes_and_summarizes(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    directory = _all_facts_directory(tmp_path / "facts", synthetic.monthly)
    others = [
        _fact(
            "synthetic:puerto-rico-medicaid",
            "cms_medicaid",
            "cms_medicaid.total_medicaid_enrollment",
            "month:2025-12",
            "0400000US72",
            universe_constraints=({"domain": "medicaid_chip_enrollment"},),
        ),
        _fact(
            SSI_UNDER_18,
            "ssa",
            "ssa.ssi_federal_payment_recipient_count",
            "month:2025-12",
            US_GEOID,
            universe_constraints=({"domain": "social_security_and_ssi_payments"}, _age("<", 18)),
        ),
    ]
    _write_facts(directory / "others.jsonl", others)

    payload, markdown = build_coverage_report(
        directory,
        synthetic.aggregate,
        release=synthetic.release,
        integration_dir=synthetic.integration,
        provenance={"notes": ["Synthetic facts."]},
    )
    summary = payload["summary"]
    diagnostics = payload["alignment_diagnostics"]
    columns = payload["fact_rows"]["columns"]
    rows = [dict(zip(columns, row)) for row in payload["fact_rows"]["rows"]]
    mappings = {row["mapping_id"]: row for row in payload["mappings"]}
    uncovered = {
        (row["source"], row["reason"]): row["facts"]
        for row in payload["uncovered_by_source_and_reason"]
    }

    assert payload["schema_version"] == COVERAGE_SCHEMA
    assert summary["input_fact_count"] == 3 * 624 + 24 + 2
    assert summary["excluded_territory_fact_count"] == 24
    assert summary["classified_fact_count"] == 3 * 624 + 2
    assert summary["executable_cells"] == summary["executed_results"] == 2 * 624
    # 52 January anchors are declared for each FNS measure. After the 2026-11-30
    # definitional audit no mapping is exact: benefits (interview state vs
    # issuing state; Guam or USVI SNAP of people in a state by the interview,
    # inferred) and persons (full-month coverage) are
    # approximate, executed and never scored, and no mapping covers
    # households. So no cell is score-eligible; the 52 benefit anchors still
    # execute.
    assert diagnostics["declared_anchor_count"] == 156
    assert diagnostics["score_eligible_cell_count"] == summary["score_eligible_cells"] == 0
    assert diagnostics["snap_anchor_count"] == 52
    assert diagnostics["territory_difference"] == {
        "us_summary_less_51_state_benchmark": "12000",
        "guam_and_virgin_islands_monthly_benefits": "12000",
        "territory_fact_count": 24,
    }
    assert summary["uncovered_facts"] == 624 + 2
    assert uncovered == {
        ("cms_medicaid", "geography_vintage_not_supported"): 1,
        ("ssa", EXCLUDED_FACT_KEY): 1,
        ("usda_snap", "mapping_not_found"): 624,
    }
    # The eleven unscored months of each group are listed under their anchor;
    # no anchor is scored.
    assert len(rows) == 104
    assert all(len(row["repeat_months"]) == 11 for row in rows)
    assert all(row["period"] == "month:2025-01" for row in rows)
    assert Counter((row["mapping_id"], row["score_eligible"], row["reason"]) for row in rows) == {
        ("census-cps-asec-snap-benefits", False, "unscored: approximate mapping"): 52,
        ("census-cps-asec-snap-persons", False, "unscored: approximate mapping"): 52,
    }
    assert not {row["geography_id"] for row in rows} & RUN_EXCLUDED_GEOGRAPHY_IDS
    benefits = mappings["census-cps-asec-snap-benefits"]
    assert benefits["mapping_quality"] == "approximate"
    assert benefits["note"] == MAPPING_NOTES["census-cps-asec-snap-benefits"]
    assert (benefits["executable_cells"], benefits["score_eligible_cells"]) == (624, 0)
    # The headline is still the national January anchor, now unscored.
    assert len(benefits["headline"]) == 1
    assert benefits["headline"][0]["basis"] == "national cell"
    assert benefits["headline"][0]["score_eligible"] is False
    assert Decimal(benefits["headline"][0]["estimate"]) == Decimal("132600000")
    assert Decimal(benefits["headline"][0]["benchmark"]) == Decimal("397800000")
    assert benefits["headline"][0]["ratio"] == "0.333333"
    assert benefits["headline"][0]["unadjusted_period_comparison"] is False
    persons = mappings["census-cps-asec-snap-persons"]
    assert persons["mapping_quality"] == "approximate"
    assert (persons["executable_cells"], persons["score_eligible_cells"]) == (624, 0)
    # Its headline is the January anchor alone, not the anchor and its eleven
    # repeat months: 1,000 households of two people for twelve months, per state.
    assert len(persons["headline"]) == 1
    assert persons["headline"][0]["period"] == "month:2025-01"
    assert persons["headline"][0]["benchmark_period"] == "calendar_year:2025"
    assert persons["headline"][0]["score_eligible"] is False
    assert Decimal(persons["headline"][0]["estimate"]) == Decimal(102_000)
    assert Decimal(persons["headline"][0]["benchmark"]) == Decimal(102_000)
    assert mappings["census-cps-asec-tanf-families"]["executable_cells"] == 0
    assert sum(row["score_eligible_cells"] for row in mappings.values()) == 0
    assert "| Executable | 1,248 |" in markdown
    assert "| Score-eligible | 0 |" in markdown
    assert "- Synthetic facts." in markdown


def test_all_facts_mode_fails_closed_without_one_snap_persons_month(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    texas_july = next(
        fact.fact_key
        for fact in synthetic.monthly
        if fact.geography_id == "0400000US48" and fact.period.value == "2025-07"
    )
    directory = _all_facts_directory(
        tmp_path / "facts", synthetic.monthly, drop_key=f"{texas_july}:{PERSONS}"
    )

    with pytest.raises(
        VerificationFailure,
        match=r"monthly_participating_persons: 2 of 52 geographies have none: "
        r"0100000US \(0 scoreable of 1 facts\), 0400000US48",
    ):
        build_coverage_report(
            directory,
            synthetic.aggregate,
            release=synthetic.release,
            integration_dir=synthetic.integration,
        )


def test_all_facts_mode_checks_the_territory_difference_against_the_facts(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    directory = _all_facts_directory(tmp_path / "facts", synthetic.monthly, guam=601)

    with pytest.raises(VerificationFailure, match="Guam and US Virgin Islands .* sum to 12012"):
        build_coverage_report(
            directory,
            synthetic.aggregate,
            release=synthetic.release,
            integration_dir=synthetic.integration,
        )


GUAM = "0400000US66"
VIRGIN_ISLANDS = "0400000US78"
OUT_OF_SLICE = {
    "guam_july_with_a_dimension": {"dimensions": {"issuance": "disaster"}},
    "guam_july_in_another_universe": {"universe_constraints": ({"domain": "other"},)},
    "guam_july_from_another_source": {"source": "other_source"},
    # The national benchmark's unit, entity and level (round 2): the same
    # number as a count, a household row or a country-level row is no dollar
    # total of a state agency's issuance.
    "guam_july_in_another_unit": {"unit": "count"},
    "guam_july_for_another_entity": {"entity": "household"},
    "guam_july_at_another_level": {"geography_level": "country"},
}


def _flawed_territories(monthly, case: str) -> list[FactContract]:
    """Territory benefit facts with one flaw in their series; all still sum to 12,000."""

    territories = _territory_benefits(monthly)

    def guam(month: str) -> FactContract:
        return next(
            fact
            for fact in territories
            if fact.geography_id == GUAM and fact.period.value == f"2025-{month}"
        )

    january, july, august = guam("01"), guam("07"), guam("08")
    if case == "virgin_islands_missing":
        return [
            fact
            for fact in _territory_benefits(monthly, guam=1_000)
            if fact.geography_id != VIRGIN_ISLANDS
        ]
    if case == "guam_july_missing":
        return [
            replace(fact, value=fact.value + july.value) if fact.fact_key == august.fact_key else fact
            for fact in territories
            if fact.fact_key != july.fact_key
        ]
    if case == "guam_january_twice":
        half = january.value / 2
        return [
            *(fact for fact in territories if fact.fact_key != january.fact_key),
            replace(january, value=half),
            replace(january, fact_key=f"{january.fact_key}:second-half", value=half),
        ]
    return [
        replace(fact, **OUT_OF_SLICE[case]) if fact.fact_key == july.fact_key else fact
        for fact in territories
    ]


@pytest.mark.parametrize(
    "case, detail",
    [
        ("no_territory_series", "found 0; missing: 0400000US66 2025-01, "),
        ("virgin_islands_missing", "found 12; missing: 0400000US78 2025-01, "),
        ("guam_july_missing", "found 23; missing: 0400000US66 2025-07; duplicated: none"),
        ("guam_january_twice", "found 25; missing: none; duplicated: 0400000US66 2025-01;"),
        *(
            (case, "found 23; missing: 0400000US66 2025-07; duplicated: none")
            for case in OUT_OF_SLICE
        ),
    ],
)
def test_all_facts_mode_needs_one_territory_benefit_fact_per_month(
    synthetic: Synthetic, tmp_path: Path, case: str, detail: str
) -> None:
    monthly = synthetic.monthly
    if case == "no_territory_series":
        # The 51-state sum in the US Summary slot and no territory facts.
        monthly = tuple(
            replace(fact, value=fact.value - TERRITORY_MONTHLY) if fact.geography_id == US_GEOID else fact
            for fact in monthly
        )
        territories: list[FactContract] = []
    else:
        territories = _flawed_territories(monthly, case)
    # Every case reconciles in dollars (0 == 0, or 12,000 == 12,000 summing any
    # territory benefit fact of 2025), so only the per-month check refuses it.
    assert sum((fact.value for fact in territories), Decimal(0)) == (
        0 if case == "no_territory_series" else 12 * TERRITORY_MONTHLY
    )
    directory = _all_facts_directory(tmp_path / "facts", monthly)
    _write_facts(directory / "territories.jsonl", territories)

    with pytest.raises(
        VerificationFailure,
        match=f"the territory check needs one FNS total benefit fact .*{detail}",
    ):
        build_coverage_report(
            directory,
            synthetic.aggregate,
            release=synthetic.release,
            integration_dir=synthetic.integration,
        )


def test_all_facts_mode_refuses_duplicate_fact_keys(synthetic: Synthetic, tmp_path: Path) -> None:
    directory = tmp_path / "facts"
    _write_facts(directory / "a.jsonl", synthetic.monthly[:1])
    _write_facts(directory / "b.jsonl", synthetic.monthly[:1])

    with pytest.raises(ValueError, match="is in both a.jsonl and b.jsonl"):
        load_fact_directory(directory)
    with pytest.raises(FileNotFoundError):
        load_fact_directory(tmp_path / "empty")


def test_all_facts_mode_fails_when_an_age_bound_splits_a_top_code(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    directory = _all_facts_directory(tmp_path / "facts", synthetic.monthly)
    _write_facts(
        directory / "pep.jsonl",
        [
            _fact(
                "synthetic:pep-82-plus",
                "census_pep",
                "census_pep.resident_population",
                "calendar_year:2025",
                US_GEOID,
                provenance_class="census",
                universe_constraints=({"domain": "resident_population"}, _age(">=", 82)),
            )
        ],
    )

    # The source plan refuses the slice before execution (round 2); either
    # way the refusal is select_age_codes' and a VerificationFailure.
    with pytest.raises(VerificationFailure, match="splits top-coded A_AGE code 80"):
        build_coverage_report(
            directory,
            synthetic.aggregate,
            release=synthetic.release,
            integration_dir=synthetic.integration,
        )


TANF = "hhs_acf_tanf.average_monthly_tanf_total_families"


def test_a_state_only_headline_compares_point_totals_not_rounded_estimates(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    # TANF_PERSON_MONTHS divides each point total by 1,200. Alabama's one
    # person (weight 100,000 with two implied decimals) reports TANF for 2
    # months and Alaska's for 5 (PAW_TYP 1 and 3); everyone else has none. At
    # Decimal's 28 digits 200,000 / 1,200 = 166.6666666666666666666666667 and
    # 500,000 / 1,200 = 416.6666666666666666666666667, which sum exactly to
    # 583.3333333333333333333333334, while the national 700,000 / 1,200 is
    # 583.3333333333333333333333333. The point totals agree exactly.
    directory = tmp_path / "aggregate"
    directory.mkdir()
    aggregate, release = _build(
        directory,
        RELEASES[2026],
        persons={0: {"PAW_TYP": 1, "PAW_MON": 2}, 1: {"PAW_TYP": 3, "PAW_MON": 5}},
    )
    facts = _all_facts_directory(tmp_path / "facts", synthetic.monthly)
    # All 51 states and DC, and no national fact: the headline is the states' sum.
    _write_facts(
        facts / "tanf.jsonl",
        [
            _fact(
                f"synthetic:tanf:{geography}",
                "hhs_acf_tanf",
                TANF,
                "fiscal_year:2025",
                geography,
                entity="family",
                universe_constraints=({"domain": "tanf_caseload"},),
                aggregation={"method": "mean"},
            )
            for geography in STATE_GEOIDS
        ],
    )

    payload, _ = build_coverage_report(
        facts, aggregate, release=release, integration_dir=synthetic.integration
    )

    columns = payload["fact_rows"]["columns"]
    rows = [dict(zip(columns, row)) for row in payload["fact_rows"]["rows"]]
    tanf_rows = [row for row in rows if row["measure"] == TANF]
    tanf = next(
        row for row in payload["mappings"] if row["mapping_id"] == "census-cps-asec-tanf-families"
    )
    national = Decimal(700_000) / Decimal(1_200)
    states = sum((Decimal(row["estimate"]) for row in tanf_rows), Decimal(0))
    # The case the old check failed on: the rounded state estimates miss the
    # national estimate by one unit in the last place.
    assert len(tanf_rows) == 51
    assert states - national == Decimal("1E-25")
    assert tanf["executable_cells"] == 51
    assert len(tanf["headline"]) == 1
    headline = tanf["headline"][0]
    assert headline["basis"] == "sum of 51 state cells"
    assert headline["period"] == "fiscal_year:2025"
    assert headline["benchmark_period"] == "calendar_year:2025"
    assert headline["unadjusted_period_comparison"] is True
    assert headline["score_eligible"] is False
    assert Decimal(headline["estimate"]) == national
    assert Decimal(headline["benchmark"]) == 51 * Decimal(1000)


def test_the_fns_fixture_must_match_its_manifest(tmp_path: Path) -> None:
    fixture = tmp_path / "fns_monthly_fixture"
    fixture.mkdir()
    facts_path = fixture / "facts.jsonl"
    shutil.copy(FNS_FIXTURE, facts_path)
    shutil.copy(FNS_FIXTURE.with_name("manifest.json"), fixture / "manifest.json")
    monthly = _load_facts(facts_path)

    manifest = check_fns_fixture_manifest(facts_path, len(monthly))
    assert manifest["fact_count"] == 624
    assert check_fns_fixture_manifest(VERIFIER_FNS_FIXTURE, 624)["fact_count"] == 624
    with pytest.raises(VerificationFailure, match="does not match its manifest"):
        check_fns_fixture_manifest(facts_path, 623)

    # Swap two Alabama months: the state totals hold, the hash does not.
    alabama = [fact for fact in monthly if fact.geography_id == "0400000US01"]
    february, march = alabama[1], alabama[2]
    swapped = {
        february.fact_key: replace(february, value=march.value),
        march.fact_key: replace(march, value=february.value),
    }
    _write_facts(facts_path, [swapped.get(fact.fact_key, fact) for fact in monthly])
    with pytest.raises(VerificationFailure, match="does not match its manifest"):
        check_fns_fixture_manifest(facts_path, len(monthly))

    # Any other FNS facts file needs one too (round 2): a file with no
    # manifest beside it is refused, not used as given.
    loose = tmp_path / "loose" / "facts.jsonl"
    _write_facts(loose, monthly)
    with pytest.raises(VerificationFailure, match="FNS facts manifest .* is missing"):
        check_fns_fixture_manifest(loose, len(monthly))


def test_the_verifier_writes_only_when_asked(
    synthetic: Synthetic, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scripts.verify_cps_asec_adapter as verifier

    committed = tmp_path / "committed.json"
    monkeypatch.setattr(verifier, "RESULTS_PATH", committed)
    monkeypatch.setattr(
        verifier, "verify_release_2026", lambda aggregate, **_: _verify(synthetic)
    )
    arguments = ["--aggregates", str(synthetic.aggregate)]

    main(arguments)
    assert not committed.exists()

    elsewhere = tmp_path / "elsewhere.json"
    main([*arguments, "--results", str(elsewhere)])
    assert set(json.loads(elsewhere.read_text())) == {"schema_version", "integration_id", "release_2026"}
    assert not committed.exists()

    main([*arguments, "--write"])
    assert json.loads(committed.read_text())["release_2026"]["all_passed"] is True


# ---------------------------------------------------------------------------
# Committed results


def test_committed_2026_results_are_consistent() -> None:
    block = RESULTS["release_2026"]
    inputs = block["inputs"]
    release = RELEASES[2026]
    overview = load_integration_overview(INTEGRATION / "overview.yaml")
    monthly = _load_facts(FNS_FIXTURE)

    assert RESULTS["schema_version"] == RESULTS_SCHEMA
    assert RESULTS["integration_id"] == "census_cps_asec_2026"
    assert block["all_passed"] is True
    assert {check["check"] for check in block["checks"]} == CHECKS_2026
    assert all(check["passed"] for check in block["checks"])
    assert block["integration_chronicle_snapshot_id"] == PIN
    assert "chronicle_snapshot_id" not in block
    manifest_path = INTEGRATION / "chronicle_snapshot_fixture" / "snapshot_manifest.json"
    fixture_manifest = json.loads(manifest_path.read_text())
    # The committed ten-fact fixture passes the default mode's manifest check,
    # pin and in_pinned_snapshot included.
    assert check_verification_fixture_manifest(
        INTEGRATION, overview.verification_facts, snapshot_id=overview.chronicle_snapshot_id
    ) == fixture_manifest
    assert fixture_manifest["fact_count"] == len(overview.verification_facts) == 10
    assert fixture_manifest["facts_origin"]["in_pinned_snapshot"] is False
    # The result keeps only the checked claim and names the manifest by hash.
    assert block["facts_origin"] == {
        "in_pinned_snapshot": False,
        "manifest": "integrations/census_cps_asec_2026/chronicle_snapshot_fixture/snapshot_manifest.json",
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
    }
    assert block["source_id"] == release.source_id
    assert block["dataset_version"] == release.dataset_version
    assert block["population_period"] == release.population_period

    # The aggregate is the pinned release's.
    assert inputs["aggregate_sha256"] == inputs["manifest_output_sha256"]
    assert inputs["inputs"]["zip"]["sha256"] == release.zip_sha256
    for role, member in release.members.items():
        assert inputs["inputs"]["members"][role]["sha256"] == member.sha256
        assert inputs["inputs"]["members"][role]["record_count"] == member.record_count
    assert inputs["fns_monthly_fixture"] == "integrations/census_cps_asec_2026/fns_monthly_fixture/facts.jsonl"
    assert inputs["fns_monthly_fixture_sha256"] == hashlib.sha256(FNS_FIXTURE.read_bytes()).hexdigest()
    assert inputs["fns_monthly_manifest_sha256"] == hashlib.sha256(
        FNS_FIXTURE.with_name("manifest.json").read_bytes()
    ).hexdigest()
    assert inputs["fns_monthly_fact_count"] == 624
    assert inputs["verification_fact_count"] == 10

    national = block["national"]
    estimate = Decimal(national["estimate"])
    benchmark = Decimal(national["benchmark_value"])
    assert estimate == EXPECTED_2026.national_estimate
    assert benchmark == EXPECTED_2026.national_benchmark
    assert Decimal(national["share_percent"]) == EXPECTED_2026.share_percent == _percent(estimate, benchmark)
    assert Decimal(national["us_summary_calendar_year_total"]) - benchmark == Decimal(
        national["territory_difference"]
    )
    assert Decimal(national["territory_difference"]) == EXPECTED_2026.territory_difference
    assert abs(Decimal(national["standard_error"]) - EXPECTED_2026.national_standard_error) <= 1

    rows = {row["geography_id"]: row for row in block["rows"]}
    assert set(rows) == {US_GEOID, *STATE_GEOIDS}
    assert {row["fact_key"] for row in block["rows"] if row["in_verification_fixture"]} == {
        fact.fact_key for fact in overview.verification_facts
    }
    expected_states = block["expected_state_estimates"]
    assert {key: Decimal(value) for key, value in expected_states["values"].items()} == dict(
        EXPECTED_2026.state_estimates
    )
    assert "agg_recompute.py" in expected_states["source"]
    for geography in FIXTURE_STATES:
        assert Decimal(rows[geography]["estimate"]) == EXPECTED_2026.state_estimates[geography]
    states = [rows[geography] for geography in STATE_GEOIDS]
    assert sum(Decimal(row["estimate"]) for row in states) == estimate
    assert sum(Decimal(row["benchmark_value"]) for row in states) == benchmark
    assert block["state_sums"]["estimate_cents"] == block["state_sums"]["national_estimate_cents"]
    assert block["state_sums"]["national_estimate_cents"] == int(estimate * 100)
    for geography, row in rows.items():
        months = [fact.value for fact in monthly if fact.geography_id == geography]
        assert len(months) == 12
        if geography != US_GEOID:
            assert Decimal(row["benchmark_value"]) == sum(months, Decimal(0))
        assert row["observed_period"] == "month:2025-01"
        assert row["benchmark_period"] == "calendar_year:2025"
        # SNAP benefits are approximate after the 2026-11-30 audit: none is scored.
        assert row["score_eligible"] is False
        assert Decimal(row["standard_error"]) > 0
        assert Decimal(row["margin_of_error_90"]) == Decimal(row["standard_error"]) * MOE90_Z
        assert Decimal(row["share_percent"]) == _percent(
            Decimal(row["estimate"]), Decimal(row["benchmark_value"])
        )

    not_allocated = block["not_allocated"]
    assert HFDVAL_NOT_ALLOCATED_DEFINITION in not_allocated["definition"]
    assert Decimal(not_allocated["estimate"]) == EXPECTED_2026.not_allocated_estimate
    assert EXPECTED_2026.not_allocated_estimate == Decimal("30112042983.44")
    assert Decimal(not_allocated["share_of_benchmark_percent"]) == EXPECTED_2026.not_allocated_share_percent
    assert _percent(Decimal(not_allocated["estimate"]), benchmark) == EXPECTED_2026.not_allocated_share_percent


def test_committed_2025_results_are_consistent() -> None:
    block = RESULTS["release_2025"]
    release = RELEASES[2025]
    estimate = Decimal(block["national"]["estimate"])
    cited = block["cited_fns_benchmark"]

    assert block["all_passed"] is True
    assert all(check["passed"] for check in block["checks"])
    assert block["source_id"] == release.source_id
    assert block["inputs"]["inputs"]["zip"]["sha256"] == release.zip_sha256
    assert block["inputs"]["aggregate_sha256"] == block["inputs"]["manifest_output_sha256"]
    assert estimate == EXPECTED_2025.national_estimate
    assert abs(Decimal(block["national"]["standard_error"]) - EXPECTED_2025.national_standard_error) <= 1
    assert Decimal(cited["value"]) == EXPECTED_2025.cited_fns_benchmark
    assert cited["in_chronicle"] is False
    assert Decimal(cited["share_percent"]) == _percent(estimate, EXPECTED_2025.cited_fns_benchmark)
    assert Decimal(cited["share_percent"]) == Decimal("46.8")
    assert block["state_sums"]["estimate_cents"] == block["state_sums"]["national_estimate_cents"]
    assert len(block["rows"]) == 52
    for row in block["rows"]:
        assert Decimal(row["standard_error"]) > 0
        assert Decimal(row["margin_of_error_90"]) == Decimal(row["standard_error"]) * MOE90_Z


def test_committed_coverage_report_is_small_and_consistent() -> None:
    assert COVERAGE_PATH.stat().st_size < 1_000_000
    payload = json.loads(COVERAGE_PATH.read_text())
    summary = payload["summary"]
    columns = payload["fact_rows"]["columns"]
    rows = [dict(zip(columns, row)) for row in payload["fact_rows"]["rows"]]
    repeats = [key for row in rows for key in row["repeat_months"]]
    executable_statuses = {"evaluable_direct", "evaluable_projected", "approximate_mapping"}

    assert payload["schema_version"] == COVERAGE_SCHEMA
    assert payload["chronicle_snapshot_id_of_integration"] == PIN
    assert payload["scope"]["excluded_geography_ids"] == sorted(RUN_EXCLUDED_GEOGRAPHY_IDS)
    assert summary["input_fact_count"] == (
        summary["non_us_fact_count"]
        + summary["excluded_territory_fact_count"]
        + summary["classified_fact_count"]
    )
    assert summary["classified_fact_count"] == summary["executable_cells"] + summary["uncovered_facts"]
    assert sum(summary["by_status"].values()) == summary["classified_fact_count"]
    assert summary["executable_cells"] == sum(
        count for status, count in summary["by_status"].items() if status in executable_statuses
    )
    assert summary["executed_results"] == summary["executable_cells"]
    assert len(rows) + len(repeats) == summary["executable_cells"]
    assert len(set(repeats)) == len(repeats)
    assert not set(repeats) & {row["fact_key"] for row in rows}
    assert sum(row["score_eligible"] for row in rows) == summary["score_eligible_cells"]
    assert sum(row["executable_cells"] for row in payload["mappings"]) == summary["executable_cells"]
    assert sum(row["score_eligible_cells"] for row in payload["mappings"]) == summary["score_eligible_cells"]
    # Each mapping's reason is the verifier's current one, in the JSON and in
    # the markdown rendered from it: a note changed without regenerating the
    # report (both files, --write) fails here.
    markdown = COVERAGE_PATH.with_suffix(".md").read_text()
    for row in payload["mappings"]:
        note = MAPPING_NOTES[row["mapping_id"]]
        assert row["note"] == note
        assert f"| {row['mapping_quality'].capitalize()}: {note} |" in markdown
    assert sum(row["facts"] for row in payload["uncovered_by_source_and_reason"]) == summary["uncovered_facts"]
    assert sum(row["facts"] for row in payload["uncovered_by_measure_and_reason"]) == summary["uncovered_facts"]
    assert set(summary["zero_estimate_cells"]) <= {row["fact_key"] for row in rows}
    assert summary["results_with_positive_se"] + len(summary["zero_estimate_cells"]) == (
        summary["executed_results"]
    )
    for row in payload["uncovered_by_source_and_reason"]:
        assert row["meaning"] == REASON_TEXT[row["reason"]]
    for row in rows:
        assert row["geography_id"] not in RUN_EXCLUDED_GEOGRAPHY_IDS
        estimate = Decimal(row["estimate"])
        benchmark = Decimal(row["benchmark"])
        standard_error = Decimal(row["standard_error"])
        # A positive SE can round to 0.00 here (the national 0-4 and 5-9
        # population cells); the summary counts positive SEs before rounding.
        assert standard_error >= 0
        assert abs(Decimal(row["margin_of_error_90"]) - standard_error * MOE90_Z) <= Decimal("0.02")
        if row["fact_key"] in summary["zero_estimate_cells"]:
            assert estimate == 0 and standard_error == 0
        if benchmark:
            assert Decimal(row["ratio"]) == (estimate / benchmark).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_EVEN
            )

    # The same aggregate as the default mode, and the same SNAP headline.
    national = RESULTS["release_2026"]["national"]
    assert payload["inputs"]["aggregate"]["aggregate_sha256"] == (
        RESULTS["release_2026"]["inputs"]["aggregate_sha256"]
    )
    benefits = next(
        row for row in payload["mappings"] if row["mapping_id"] == "census-cps-asec-snap-benefits"
    )
    assert Decimal(benefits["headline"][0]["estimate"]) == Decimal(national["estimate"])
    assert Decimal(benefits["headline"][0]["benchmark"]) == Decimal(national["benchmark_value"])
    assert not any("/Users/" in json.dumps(value) for value in payload["input_provenance"].values())


def test_verifier_constants_match_the_run_and_the_mappings() -> None:
    registry = MappingRegistry.from_yaml(INTEGRATION / "mappings.yaml")

    assert RUN_EXCLUDED_GEOGRAPHY_IDS == EVALUATION_EXCLUDED_GEOGRAPHY_IDS
    assert set(MAPPING_NOTES) == {mapping.mapping_id for mapping in registry.mappings}
    assert EXCLUDED_FACT_KEY in REASON_TEXT

    # The territory slice is the national benchmark's: the unit and entity the
    # SNAP benefits mapping selects, and the unit, entity and level of the 51
    # state and DC facts the benchmark sums.
    assert (TERRITORY_FACT_UNIT, TERRITORY_FACT_ENTITY, TERRITORY_FACT_LEVEL) == (
        "usd",
        "government",
        "state",
    )
    benefits = [
        mapping for mapping in registry.mappings if FNS_BENEFITS_MEASURE in mapping.selector.measures
    ]
    assert benefits
    for mapping in benefits:
        assert mapping.selector.units == {TERRITORY_FACT_UNIT}
        assert mapping.selector.entities == {TERRITORY_FACT_ENTITY}
    states = [fact for fact in _load_facts(FNS_FIXTURE) if fact.geography_id != US_GEOID]
    assert len(states) == 51 * 12
    assert {(fact.unit, fact.entity, fact.geography_level) for fact in states} == {
        (TERRITORY_FACT_UNIT, TERRITORY_FACT_ENTITY, TERRITORY_FACT_LEVEL)
    }
