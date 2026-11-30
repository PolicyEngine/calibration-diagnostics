"""Build checksum-pinned SDR aggregates from a raw CPS ASEC public-use CSV zip."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from evaluation_harness.adapters.cps_asec import (
    ENTITY_WEIGHTS,
    RELEASES,
    STATE_GEOIDS,
    US_GEOID,
    CPSASECRelease,
    CPSASECRunner,
    build_cps_asec_aggregates,
    estimate_with_sdr,
    release_for,
)
from evaluation_harness.contracts import AggregateQuery
from evaluation_harness.execution import RunGroup

SNAP_STATISTICS = (
    "SNAP_HOUSEHOLDS",
    "HFDVAL",
    "HFDVAL_NOT_ALLOCATED",
    "SNAP_PERSON_MONTHS",
)


def _cell(runner: CPSASECRunner, entity: str, statistic: str, geography: str) -> dict:
    release = runner.release
    prepared = runner.prepare(
        RunGroup(
            source_id=release.source_id,
            population_period=release.population_period,
            policy_period=None,
            geography_method="asec_state_or_country",
            entity=entity,
            fact_keys=(),
            required_variables=("__geography__", ENTITY_WEIGHTS[entity]),
        )
    )
    estimate = estimate_with_sdr(
        AggregateQuery(
            operation="weighted_sum",
            value_expression=statistic,
            weight=ENTITY_WEIGHTS[entity],
            constraints=({"dimension": "__geography__", "value": geography},),
        ),
        prepared,
    )
    row = prepared.row_index[(statistic, geography, -1)]
    return {
        "estimate": str(estimate.estimate),
        "standard_error": float(estimate.standard_error),
        "margin_of_error_90": float(estimate.margin_of_error_90),
        "point": int(prepared.points[row]),
        "record_count": int(prepared.record_counts[row]),
    }


def summarize_aggregates(
    aggregate_path: str | Path, release: CPSASECRelease | int
) -> dict:
    """National estimate, SE, MOE90 and unweighted count for every statistic."""

    runner = CPSASECRunner(aggregate_path, release_for(release))
    manifest = runner.input_manifest
    statistics = manifest["statistics"]
    return {
        "aggregate": Path(aggregate_path).name,
        "output_sha256": manifest["output_sha256"],
        "release": manifest["release"],
        "source_id": manifest["source_id"],
        "dataset_version": manifest["dataset_version"],
        "population_period": manifest["population_period"],
        "universe": manifest["universe"],
        "national": {
            name: {
                "entity": spec["entity"],
                "estimate_unit": spec["estimate_unit"],
                **_cell(runner, spec["entity"], name, US_GEOID),
            }
            for name, spec in statistics.items()
        },
        "state_snap": {
            name: {
                geography: _cell(runner, "household", name, geography)
                for geography in STATE_GEOIDS
            }
            for name in SNAP_STATISTICS
        },
        "diagnostics": manifest["diagnostics"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, type=int, choices=sorted(RELEASES))
    parser.add_argument("--zip", required=True, type=Path, dest="zip_path")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--summary",
        type=Path,
        help="also write national and state SNAP estimates with SDR uncertainty",
    )
    arguments = parser.parse_args()
    manifest = build_cps_asec_aggregates(
        arguments.release, arguments.zip_path, arguments.out
    )
    if arguments.summary is not None:
        summary = summarize_aggregates(arguments.out, arguments.release)
        arguments.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(
        json.dumps(
            {
                key: manifest[key]
                for key in (
                    "source_id",
                    "dataset_version",
                    "row_count",
                    "output_filename",
                    "output_sha256",
                    "universe",
                )
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
