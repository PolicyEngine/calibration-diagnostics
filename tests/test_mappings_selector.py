"""The Chronicle selector's optional period restriction."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from evaluation_harness.contracts import FactContract, TypedPeriod
from evaluation_harness.mappings import MappingRegistry


ROOT = Path(__file__).parents[1]


def enrollment(period: str) -> FactContract:
    return FactContract(
        fact_key=f"cms:{period}",
        source="cms_medicaid",
        jurisdiction="US",
        period=TypedPeriod.parse(period),
        geography_level="state",
        geography_id="0400000US01",
        entity="person",
        measure="cms_medicaid.total_medicaid_enrollment",
        unit="count",
        value=Decimal("1000"),
        dimensions={},
        universe_constraints=({"domain": "medicaid_chip_enrollment"},),
        provenance_class="administrative",
    )


def registry(**selector_changes) -> MappingRegistry:
    return MappingRegistry.from_data(
        {
            "mapping_release": "selector-test-v1",
            "mappings": [
                {
                    "mapping_id": "medicaid",
                    "chronicle_selector": {
                        "sources": ["cms_medicaid"],
                        "measures": ["cms_medicaid.total_medicaid_enrollment"],
                        "units": ["count"],
                        "entities": ["person"],
                        **selector_changes,
                    },
                    "execution": "direct",
                    "source_expression": "NOW_CAID_YES",
                    "operation": "weighted_sum",
                    "mapping_quality": "approximate",
                    "calibration_exposure": "external_validation",
                }
            ],
        }
    )


def test_selector_periods_restrict_the_facts_a_mapping_matches() -> None:
    december = enrollment("month:2025-12")
    calendar = enrollment("calendar_year:2025")
    restricted = registry(periods=["month:2025-12"])
    unrestricted = registry()

    assert restricted.match(december).mapping_id == "medicaid"
    assert restricted.match(calendar) is None
    assert restricted.match(enrollment("month:2025-11")) is None
    # Without periods, the default, every period matches as before.
    assert unrestricted.mappings[0].selector.periods == frozenset()
    assert unrestricted.match(december).mapping_id == "medicaid"
    assert unrestricted.match(calendar).mapping_id == "medicaid"


def test_selector_periods_round_trip_and_are_omitted_when_unset() -> None:
    restricted = registry(periods=["month:2025-12", "calendar_year:2024"])
    data = restricted.to_data()

    assert data["mappings"][0]["chronicle_selector"]["periods"] == [
        "calendar_year:2024",
        "month:2025-12",
    ]
    assert MappingRegistry.from_data(data) == restricted
    assert "periods" not in registry().to_data()["mappings"][0]["chronicle_selector"]


@pytest.mark.parametrize(
    "periods",
    [
        ["2025-12"],  # no kind
        ["month:2025-13"],  # no such month
        ["month:2025-1"],  # not canonical
        "month:2025-12",  # a string, not a list
    ],
)
def test_selector_periods_must_be_canonical_typed_periods(periods) -> None:
    with pytest.raises(ValueError):
        registry(periods=periods)


def test_every_integration_registry_loads_and_only_cps_asec_cms_restricts_periods() -> None:
    restricted: dict[str, frozenset[str]] = {}
    paths = sorted((ROOT / "integrations").glob("*/mappings.yaml"))
    assert {path.parent.name for path in paths} >= {
        "census_acs_pums",
        "census_cps_asec_2026",
        "microcosm_policyengine_us",
        "taxcalc_cps",
        "yale_reconstruction",
    }
    for path in paths:
        loaded = MappingRegistry.from_yaml(path)
        for mapping in loaded.mappings:
            if mapping.selector.periods:
                restricted[mapping.mapping_id] = mapping.selector.periods
            else:
                # Unrestricted rules serialize as before, so the review plan
                # signatures of the other integrations do not change.
                assert "periods" not in mapping.to_data()["chronicle_selector"]

    assert restricted == {
        "census-cps-asec-medicaid-total": frozenset({"month:2025-12"}),
        "census-cps-asec-medicaid-chip-total": frozenset({"month:2025-12"}),
        "census-cps-asec-chip-total": frozenset({"month:2025-12"}),
    }
