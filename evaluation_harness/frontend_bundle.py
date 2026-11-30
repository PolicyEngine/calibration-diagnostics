from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from .adapters.precomputed_checkpoint import (
    PUBLISHED_TOTALS_KIND,
    silc_income_year_for_system_year,
    validate_comparison,
    validate_presentation,
)
from .contracts import CalibrationExposure, PeriodTreatment
from .full_run import (
    exclude_facts_with_geography_ids,
    load_snapshot_facts,
    scope_facts_to_jurisdictions,
)
from .publisher import RUN_SCHEMA
from .scoring import ScoreObservation, build_group_score


FRONTEND_BUNDLE_SCHEMA = "cross_dataset.frontend_bundle.v1"
WITHIN_BOUNDS_RELATIVE_ERROR = Decimal("0.10")
FAR_OUTSIDE_BOUNDS_RELATIVE_ERROR = Decimal("0.25")
# Mirrors the web reader's partition descriptor rules (frontend/lib/cross-dataset/
# artifact.ts) so a bundle that passes here is one the dashboard will accept.
_PARTITION_PATH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
_SHA256_HEX = re.compile(r"^[a-f0-9]{64}$")

DEFAULT_SOURCE_LABELS = {
    "census_acs_pums_2024": "Raw ACS PUMS",
    # Deprecated artifact identifier: evaluation bundle v1 retains the former
    # source ID while the UI labels it Microcosm.
    "populace_us_policyengine_us_2024": "Microcosm + PolicyEngine-US",
    "taxcalc_public_cps_2024": "Public CPS + Tax-Calculator",
    "yale_reconstruction_2024": (
        "Yale Tax-Data + Tax-Simulator (reconstruction)"
    ),
    "microcosm_be_v04_axiom": "Microcosm-BE v0.4 × Axiom rules engine",
    "microcosm_be_v04_euromod": "Microcosm-BE v0.4 × EUROMOD BE_2025",
    "euromod_be2025_jrc_silc": (
        "EUROMOD BE_2025 on EU-SILC (JRC country report 2025)"
    ),
}


_MICROCOSM_SOURCE_ID_MARKERS = ("populace", "microcosm")


def is_microcosm_source_id(source_id: str) -> bool:
    """Whether a source ID names a Microcosm build.

    Microcosm sources define the shared calibration sample; every other
    source (for example a standalone EUROMOD-on-EU-SILC checkpoint) is
    compared without one.  Deprecated artifact identifier: US bundles still
    name the Microcosm source ``populace_*``.
    """

    lowered = source_id.lower()
    return any(marker in lowered for marker in _MICROCOSM_SOURCE_ID_MARKERS)


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _document(value: dict[str, Any]) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"invalid JSON in {path.name} line {line_number}") from error
        if not isinstance(row, dict):
            raise ValueError(f"non-object row in {path.name} line {line_number}")
        rows.append(row)
    return rows


def _verify_run_artifact(run_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest = json.loads((run_path / "run_manifest.json").read_text())
    if manifest.get("schema_version") != RUN_SCHEMA:
        raise ValueError(f"unsupported evaluation run schema: {manifest.get('schema_version')!r}")
    files = {
        "capabilities.jsonl": "capabilities_sha256",
        "estimates.jsonl": "estimates_sha256",
        "alignments.jsonl": "alignments_sha256",
        "scores.jsonl": "scores_sha256",
        "summary.json": "summary_sha256",
    }
    for filename, hash_field in files.items():
        path = run_path / filename
        if not path.is_file():
            raise ValueError(f"evaluation run is missing {filename}")
        actual = _sha256(path.read_bytes())
        if actual != manifest.get(hash_field):
            raise ValueError(f"evaluation run hash mismatch for {filename}")
    summary = json.loads((run_path / "summary.json").read_text())
    if summary.get("matrix_complete") is not True:
        raise ValueError("evaluation run capability matrix is incomplete")
    return manifest, summary


def _facts_in_run_scope(
    facts: tuple[Any, ...], run_summary: dict[str, Any]
) -> tuple[Any, ...]:
    scope = run_summary.get("evaluation_scope")
    if scope is None:
        return facts
    if not isinstance(scope, dict):
        raise ValueError("evaluation run has a malformed evaluation_scope")
    jurisdictions = scope.get("jurisdictions")
    if (
        not isinstance(jurisdictions, list)
        or not jurisdictions
        or any(not isinstance(value, str) or not value for value in jurisdictions)
    ):
        raise ValueError("evaluation run has no explicit jurisdiction scope")
    if scope.get("source_snapshot_fact_count") != len(facts):
        raise ValueError("evaluation scope source fact count does not match snapshot")
    jurisdiction_scoped = scope_facts_to_jurisdictions(facts, jurisdictions)
    excluded_geography_ids = scope.get("excluded_geography_ids", [])
    if (
        not isinstance(excluded_geography_ids, list)
        or any(
            not isinstance(value, str) or not value
            for value in excluded_geography_ids
        )
    ):
        raise ValueError("evaluation run has malformed excluded geography IDs")
    scoped = exclude_facts_with_geography_ids(
        jurisdiction_scoped, excluded_geography_ids
    )
    excluded_geography_count = len(jurisdiction_scoped) - len(scoped)
    declared_geography_count = scope.get("excluded_geography_fact_count")
    if (
        declared_geography_count is not None
        and declared_geography_count != excluded_geography_count
    ):
        raise ValueError(
            "evaluation scope excluded geography fact count does not reconcile"
        )
    declared_non_us_count = scope.get("excluded_non_us_fact_count")
    if (
        declared_non_us_count is not None
        and declared_non_us_count != len(facts) - len(jurisdiction_scoped)
    ):
        raise ValueError(
            "evaluation scope excluded non-US fact count does not reconcile"
        )
    if scope.get("included_fact_count") != len(scoped):
        raise ValueError("evaluation scope included fact count does not reconcile")
    if scope.get("excluded_fact_count") != len(facts) - len(scoped):
        raise ValueError("evaluation scope excluded fact count does not reconcile")
    return scoped


def _canonical_period(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get("kind"), str) and isinstance(
        value.get("value"), str
    ):
        return f"{value['kind']}:{value['value']}"
    raise ValueError(f"malformed typed period: {value!r}")


def _source_versions(
    rows: Iterable[dict[str, Any]], source_id: str
) -> tuple[str | None, str | None]:
    source_rows = [row for row in rows if row.get("source_id") == source_id]
    datasets = sorted(
        {str(row["dataset_version"]) for row in source_rows if row.get("dataset_version")}
    )
    models = sorted(
        {str(row["model_version"]) for row in source_rows if row.get("model_version")}
    )
    if len(datasets) > 1 or len(models) > 1:
        raise ValueError(f"source {source_id} has multiple dataset/model versions")
    return (datasets[0] if datasets else None, models[0] if models else None)


def _source_cell(
    capability: dict[str, Any],
    result: dict[str, Any] | None,
    score: dict[str, Any] | None,
    alignment: dict[str, Any] | None,
    comparison: dict[str, Any] | None = None,
    figure_labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    cell: dict[str, Any] = {
        "status": capability["status"],
        "reason_code": capability.get("reason_code"),
        "reason_detail": capability.get("reason_detail"),
        "execution_method": capability["execution_method"],
        "mapping_id": capability.get("mapping_id"),
        "mapping_quality": capability["mapping_quality"],
        "period_treatment": capability["period_treatment"],
        "calibration_exposure": capability["calibration_exposure"],
        "score_eligible": capability["score_eligible"],
        "population_period": _canonical_period(capability.get("population_period")),
        "policy_period": _canonical_period(capability.get("policy_period")),
        "required_variables": capability.get("required_variables", []),
    }
    if result is not None:
        cell.update(
            {
                "estimate": result["estimate"],
                "dataset_version": result.get("dataset_version"),
                "model_version": result.get("model_version"),
                "standard_error": result.get("standard_error"),
                "margin_of_error_90": result.get("margin_of_error_90"),
                "estimate_basis": result.get("estimate_basis"),
                "estimate_source": result.get("estimate_source"),
            }
        )
    if score is not None:
        cell.update(
            {
                "benchmark_value": score["benchmark_value"],
                "benchmark_period": _canonical_period(score["benchmark_period"]),
                "benchmark_basis": score["benchmark_basis"],
                "absolute_relative_error": score.get("absolute_relative_error"),
            }
        )
    if alignment is not None:
        cell["alignment"] = alignment
    published = {
        key: value
        for key, value in cell.items()
        if value is not None and value != [] and value != {}
    }
    # A figure from a reported-totals source (presentation kind
    # published_totals) states its own input basis, credit, SILC income year
    # and system year (see _figure_labels).  Cells of other sources, and
    # cells without a figure, keep their bytes.
    if figure_labels is not None and result is not None:
        published.update(
            {
                key: value
                for key, value in figure_labels.items()
                if key != "policy_period" or "policy_period" not in published
            }
        )
    # A checkpoint row's gap tags, their report evidence and comparator flags
    # (see _row_annotations), merged after the empty-value filter: an empty
    # gap_tags list says the report's cells, and any prose sentence recorded
    # for the row, state no gap type, so it stays.  Cells without one keep
    # their bytes.
    if comparison is not None:
        published.update(comparison)
    return published


def _labels_for_figure(
    source_id: str, labels: dict[str, str], fact: Any
) -> dict[str, str]:
    """The labels one figure of a reported-totals source carries.

    A checkpoint row's period is its facts' period (the adapter refuses any
    other), and each row of a reported-totals checkpoint describes one
    policy system year: the figure states that year, and the SILC income
    year its source's presentation gives for it (a report may run its 2022
    system on an earlier EU-SILC wave than its later systems).
    """

    figure = {**labels, "policy_period": fact.period.canonical}
    if "silc_income_year" in labels:
        if fact.period.kind != "calendar_year":
            raise ValueError(
                f"source {source_id} figure {fact.fact_key!r} has period "
                f"{fact.period.canonical}, not a calendar system year"
            )
        try:
            figure["silc_income_year"] = silc_income_year_for_system_year(
                labels["silc_income_year"], int(fact.period.value)
            )
        except ValueError as error:
            raise ValueError(
                f"source {source_id} figure {fact.fact_key!r}: {error}"
            ) from error
    return figure


def _fact_row(
    fact: Any,
    source_ids: list[str],
    capabilities: dict[tuple[str, str], dict[str, Any]],
    results: dict[tuple[str, str], dict[str, Any]],
    scores: dict[tuple[str, str], dict[str, Any]],
    alignments: dict[str, dict[str, Any]],
    annotations: dict[tuple[str, str], dict[str, Any]] | None = None,
    figure_labels: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    cells: dict[str, Any] = {}
    for source_id in source_ids:
        capability = capabilities[(source_id, fact.fact_key)]
        result = results.get((source_id, fact.fact_key))
        score = scores.get((source_id, fact.fact_key))
        alignment = alignments.get(capability.get("alignment_id") or "")
        labels = (figure_labels or {}).get(source_id)
        cells[source_id] = _source_cell(
            capability,
            result,
            score,
            alignment,
            (annotations or {}).get((source_id, fact.fact_key)),
            (
                _labels_for_figure(source_id, labels, fact)
                if labels is not None and result is not None
                else None
            ),
        )
    source_metadata = fact.source_metadata
    lineage = fact.lineage
    provenance = {
        "provenance_class": fact.provenance_class,
        "semantic_fact_key": fact.semantic_fact_key,
        "source_record_id": lineage.get("source_record_id"),
        "source_cell_keys": lineage.get("source_cell_keys", []),
        "source_row_keys": lineage.get("source_row_keys", []),
        "url": source_metadata.get("url"),
        "source_table": source_metadata.get("source_table"),
        "source_sha256": source_metadata.get("source_sha256"),
        "vintage": source_metadata.get("vintage"),
        "raw_r2_uri": source_metadata.get("raw_r2_uri"),
        "aggregation": fact.aggregation,
        "observed_measure": fact.observed_measure,
    }
    return {
        "fact_key": fact.fact_key,
        "label": fact.label or fact.fact_key,
        "ledger_source": fact.source,
        "measure": fact.measure,
        "unit": fact.unit,
        "observed_period": fact.period.canonical,
        "observed_value": str(fact.value),
        "geography_level": fact.geography_level,
        "geography_id": fact.geography_id,
        "entity": fact.entity,
        "dimensions": fact.dimensions,
        "universe_constraints": list(fact.universe_constraints),
        "provenance": {
            key: value
            for key, value in provenance.items()
            if value is not None and value != [] and value != {}
        },
        "sources": cells,
    }


def _display_label(value: str) -> str:
    return value.replace("_", " ").replace(".", " / ").title()


def _score_for_group(
    source_scores: list[dict[str, Any]], fact_keys: set[str]
) -> tuple[int, int, str | None, str | None]:
    observations = [
        ScoreObservation(
            fact_key=row["fact_key"],
            benchmark=Decimal(row["benchmark_value"]),
            estimate=Decimal(row["estimate"]),
            family=row["family"],
            period_treatment=PeriodTreatment(row["period_treatment"]),
            calibration_exposure=CalibrationExposure(row["calibration_exposure"]),
            score_eligible=bool(row["score_eligible"]),
        )
        for row in source_scores
        if row["fact_key"] in fact_keys
    ]
    score = build_group_score(observations)
    return (
        score.scored,
        score.relative_error_count,
        str(score.display_score) if score.display_score is not None else None,
        str(score.loss) if score.loss is not None else None,
    )


def _performance_buckets(
    source_scores: list[dict[str, Any]],
    fact_keys: set[str],
    *,
    total: int,
) -> dict[str, int]:
    """Classify every target into stable relative-error display bands."""

    counts = {
        "within_bounds": 0,
        "outside_bounds": 0,
        "far_outside_bounds": 0,
    }
    seen: set[str] = set()
    for row in source_scores:
        fact_key = str(row["fact_key"])
        if fact_key not in fact_keys or not row.get("score_eligible"):
            continue
        value = row.get("absolute_relative_error")
        if value is None:
            continue
        if fact_key in seen:
            raise ValueError(f"duplicate score row for performance bucket: {fact_key}")
        seen.add(fact_key)
        error = Decimal(str(value))
        if not error.is_finite() or error < 0:
            raise ValueError(f"invalid absolute relative error for {fact_key}: {value}")
        if error <= WITHIN_BOUNDS_RELATIVE_ERROR:
            counts["within_bounds"] += 1
        elif error <= FAR_OUTSIDE_BOUNDS_RELATIVE_ERROR:
            counts["outside_bounds"] += 1
        else:
            counts["far_outside_bounds"] += 1
    classified = sum(counts.values())
    if classified > total:
        raise ValueError("performance bucket counts exceed the target total")
    return {
        **counts,
        "unavailable": total - classified,
        "total": total,
    }


def _build_groups(
    facts: Iterable[Any],
    source_ids: list[str],
    capabilities: list[dict[str, Any]],
    scores: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    fact_values = tuple(facts)
    definitions = {
        "ledger_source": lambda fact: fact.source,
        "concept": lambda fact: fact.measure,
        "period": lambda fact: fact.period.canonical,
        "geography": lambda fact: fact.geography_level,
    }
    capabilities_by_source = {
        source_id: [row for row in capabilities if row["source_id"] == source_id]
        for source_id in source_ids
    }
    scores_by_source = {
        source_id: [row for row in scores if row["source_id"] == source_id]
        for source_id in source_ids
    }

    def common_fact_set_sources(fact_keys: set[str]) -> dict[str, Any]:
        """Score every source on one shared, source-independent fact set."""

        source_values: dict[str, Any] = {}
        for source_id in source_ids:
            cells = [
                row
                for row in capabilities_by_source[source_id]
                if row["fact_key"] in fact_keys
            ]
            scored, relative_error_count, display_score, loss = _score_for_group(
                scores_by_source[source_id], fact_keys
            )
            source_values[source_id] = {
                "evaluable": sum(row["execution_method"] != "none" for row in cells),
                "scored": scored,
                "relative_error_count": relative_error_count,
                "display_score": display_score,
                "loss": loss,
                "performance_buckets": _performance_buckets(
                    scores_by_source[source_id],
                    fact_keys,
                    total=len(fact_keys),
                ),
                "reason_codes": dict(
                    sorted(
                        Counter(
                            row["reason_code"]
                            for row in cells
                            if row.get("reason_code")
                        ).items()
                    )
                ),
            }
        return source_values

    groups: list[dict[str, Any]] = []
    for dimension, key_for in definitions.items():
        grouped: dict[str, set[str]] = {}
        for fact in fact_values:
            grouped.setdefault(str(key_for(fact)), set()).add(fact.fact_key)
        for key, fact_keys in sorted(grouped.items()):
            source_values: dict[str, Any] = {}
            for source_id in source_ids:
                cells = [
                    row
                    for row in capabilities_by_source[source_id]
                    if row["fact_key"] in fact_keys
                ]
                scored, relative_error_count, display_score, loss = _score_for_group(
                    scores_by_source[source_id], fact_keys
                )
                source_values[source_id] = {
                    "evaluable": sum(row["execution_method"] != "none" for row in cells),
                    "scored": scored,
                    "relative_error_count": relative_error_count,
                    "display_score": display_score,
                    "loss": loss,
                    "performance_buckets": _performance_buckets(
                        scores_by_source[source_id],
                        fact_keys,
                        total=len(fact_keys),
                    ),
                    "reason_codes": dict(
                        sorted(
                            Counter(
                                row["reason_code"]
                                for row in cells
                                if row.get("reason_code")
                            ).items()
                        )
                    ),
                }
            groups.append(
                {
                    "dimension": dimension,
                    "key": key,
                    "label": _display_label(key),
                    "fact_count": len(fact_keys),
                    "sources": source_values,
                }
            )
    microcosm_source_ids = [
        source_id for source_id in source_ids if is_microcosm_source_id(source_id)
    ]
    all_fact_keys = {fact.fact_key for fact in fact_values}
    # Only a Microcosm source defines the shared calibration sample.  A bundle
    # without one (for example standalone EUROMOD-on-EU-SILC sources) has no
    # sample groups at all, rather than an empty in-sample partition.
    sample_fact_keys: dict[str, set[str]] = {}
    if microcosm_source_ids:
        in_sample_fact_keys = {
            row["fact_key"]
            for source_id in microcosm_source_ids
            for row in capabilities_by_source[source_id]
            if row.get("calibration_exposure") == "direct_calibration_target"
        }
        sample_fact_keys = {
            "in_sample": in_sample_fact_keys,
            "out_of_sample": all_fact_keys - in_sample_fact_keys,
        }
    # Deprecated artifact identifier: bundle v1 names the Microcosm calibration
    # partition with its published identifier.
    for sample, fact_keys in sample_fact_keys.items():
        groups.append(
            {
                "dimension": "populace_calibration_sample",
                "key": sample,
                "label": _display_label(sample),
                "fact_count": len(fact_keys),
                "sources": common_fact_set_sources(fact_keys),
            }
        )
    for dimension, capability_field in (
        ("period_treatment", "period_treatment"),
        ("calibration_exposure", "calibration_exposure"),
    ):
        keys = sorted(
            {
                str(row[capability_field])
                for row in capabilities
                if row.get(capability_field)
            }
        )
        for key in keys:
            fact_keys = {
                row["fact_key"]
                for row in capabilities
                if row.get(capability_field) == key
            }
            source_values: dict[str, Any] = {}
            for source_id in source_ids:
                cells = [
                    row
                    for row in capabilities_by_source[source_id]
                    if row.get(capability_field) == key
                ]
                source_fact_keys = {row["fact_key"] for row in cells}
                scored, relative_error_count, display_score, loss = _score_for_group(
                    scores_by_source[source_id], source_fact_keys
                )
                source_values[source_id] = {
                    "evaluable": sum(row["execution_method"] != "none" for row in cells),
                    "scored": scored,
                    "relative_error_count": relative_error_count,
                    "display_score": display_score,
                    "loss": loss,
                    "performance_buckets": _performance_buckets(
                        scores_by_source[source_id],
                        source_fact_keys,
                        total=len(cells),
                    ),
                    "reason_codes": dict(
                        sorted(
                            Counter(
                                row["reason_code"]
                                for row in cells
                                if row.get("reason_code")
                            ).items()
                        )
                    ),
                }
            groups.append(
                {
                    "dimension": dimension,
                    "key": key,
                    "label": _display_label(key),
                    "fact_count": len(fact_keys),
                    "sources": source_values,
                }
            )
    geography_by_fact_key = {
        fact.fact_key: fact.geography_level for fact in fact_values
    }
    geographies = sorted(set(geography_by_fact_key.values()))
    for geography in geographies:
        geography_fact_keys = {
            fact_key
            for fact_key, level in geography_by_fact_key.items()
            if level == geography
        }
        for sample, fact_keys in sample_fact_keys.items():
            intersection = geography_fact_keys & fact_keys
            groups.append(
                {
                    "dimension": "geography_populace_calibration_sample",
                    "key": f"{geography}|{sample}",
                    "label": (
                        f"{_display_label(geography)} / "
                        f"{_display_label(sample)}"
                    ),
                    "fact_count": len(intersection),
                    "sources": common_fact_set_sources(intersection),
                }
            )
    exposures = sorted(
        {
            str(row["calibration_exposure"])
            for row in capabilities
            if row.get("calibration_exposure")
        }
    )
    for geography in geographies:
        for exposure in exposures:
            source_values: dict[str, Any] = {}
            group_fact_keys: set[str] = set()
            for source_id in source_ids:
                cells = [
                    row
                    for row in capabilities_by_source[source_id]
                    if geography_by_fact_key[row["fact_key"]] == geography
                    and row.get("calibration_exposure") == exposure
                ]
                source_fact_keys = {row["fact_key"] for row in cells}
                group_fact_keys.update(source_fact_keys)
                scored, relative_error_count, display_score, loss = _score_for_group(
                    scores_by_source[source_id], source_fact_keys
                )
                source_values[source_id] = {
                    "evaluable": sum(
                        row["execution_method"] != "none" for row in cells
                    ),
                    "scored": scored,
                    "relative_error_count": relative_error_count,
                    "display_score": display_score,
                    "loss": loss,
                    "performance_buckets": _performance_buckets(
                        scores_by_source[source_id],
                        source_fact_keys,
                        total=len(cells),
                    ),
                    "reason_codes": dict(
                        sorted(
                            Counter(
                                row["reason_code"]
                                for row in cells
                                if row.get("reason_code")
                            ).items()
                        )
                    ),
                }
            groups.append(
                {
                    "dimension": "geography_calibration_exposure",
                    "key": f"{geography}|{exposure}",
                    "label": (
                        f"{_display_label(geography)} / "
                        f"{_display_label(exposure)}"
                    ),
                    "fact_count": len(group_fact_keys),
                    "sources": source_values,
                }
            )
    return groups


def _checkpoint_summaries(run_summary: dict[str, Any]) -> dict[str, dict[str, Any]]:
    value = run_summary.get("precomputed_checkpoints", {})
    if not isinstance(value, dict) or any(
        not isinstance(row, dict) for row in value.values()
    ):
        raise ValueError("evaluation run has malformed precomputed_checkpoints")
    return value


def _checkpoint_presentation(
    source_id: str, checkpoint: dict[str, Any]
) -> dict[str, str] | None:
    """Return a source's validated checkpoint presentation, or None."""

    presentation = checkpoint.get("presentation")
    if presentation is None:
        return None
    try:
        return validate_presentation(presentation)
    except ValueError as error:
        raise ValueError(
            f"source {source_id} has a malformed checkpoint presentation: "
            f"{error}"
        ) from error


def _reports_published_totals(source_id: str, checkpoint: dict[str, Any]) -> bool:
    """Whether a source's figures are totals reproduced from a published report.

    Keyed on the presentation's ``kind``, not on the presence of a
    presentation block: a source whose presentation declares no kind (for
    example a Microcosm build that states its system year) is not one.
    """

    presentation = _checkpoint_presentation(source_id, checkpoint)
    return presentation is not None and (
        presentation.get("kind") == PUBLISHED_TOTALS_KIND
    )


def _source_presentation(
    source_id: str, checkpoint: dict[str, Any]
) -> dict[str, Any]:
    """Return the checkpoint's display fields that a source summary carries."""

    fields: dict[str, Any] = {}
    presentation = _checkpoint_presentation(source_id, checkpoint)
    if presentation is not None:
        fields["presentation"] = presentation
    provenance = checkpoint.get("provenance")
    if provenance is not None:
        if not isinstance(provenance, str) or not provenance.strip():
            raise ValueError(f"source {source_id} has a malformed provenance")
        # Only a checkpoint that carries presentation describes its source for
        # display.  Run summaries recorded provenance for every checkpoint
        # before that (the published Belgium run records the Microcosm-BE text
        # for its EUROMOD source too), so their bundles leave it out and keep
        # their bytes.
        if presentation is not None:
            # A source other than a Microcosm build describes itself: its
            # provenance opens with its own input basis and never borrows a
            # Microcosm build's text.
            input_basis = presentation.get("input_basis")
            if not is_microcosm_source_id(source_id) and (
                input_basis is None
                or not provenance.startswith(input_basis)
                or "microcosm" in provenance.lower()
            ):
                raise ValueError(
                    f"source {source_id} provenance must start with its "
                    "presentation input_basis and must not describe a "
                    "Microcosm build"
                )
            fields["provenance"] = provenance
    return fields


def _withholds_summary_measure(source_id: str, checkpoint: dict[str, Any]) -> bool:
    """Whether a source's bundle leaves out its summary measures.

    A reported-totals source (presentation kind ``published_totals``: report
    totals, each compared one by one) gets no display score, mean gap or
    performance buckets in summary.json or groups.json.  Keyed on the kind,
    so runs whose checkpoints declare none (the US bundle, the published
    Belgium run, a Microcosm build with presentation) keep their bytes and
    their measures.
    """

    return _reports_published_totals(source_id, checkpoint)


# The presentation fields every figure of a reported-totals source repeats.
# validate_presentation requires each of them for kind published_totals.
FIGURE_LABEL_PRESENTATION_FIELDS = ("input_basis", "credit", "silc_income_year")


def _figure_labels(
    checkpoint_summaries: dict[str, dict[str, Any]], source_ids: Iterable[str]
) -> dict[str, dict[str, str]]:
    """Return, per reported-totals source, the labels each figure carries.

    Every cell with a figure from such a source repeats the source's input
    basis and credit, and states the SILC income year of its own system year
    (see _labels_for_figure), so a figure read on its own (one fact from the
    API) still says what it is, whose it is and which survey income year it
    rests on.
    """

    labels: dict[str, dict[str, str]] = {}
    for source_id in source_ids:
        checkpoint = checkpoint_summaries.get(source_id, {})
        if not _reports_published_totals(source_id, checkpoint):
            continue
        presentation = _checkpoint_presentation(source_id, checkpoint) or {}
        labels[source_id] = {
            field: presentation[field]
            for field in FIGURE_LABEL_PRESENTATION_FIELDS
            if field in presentation
        }
    return labels


def _row_annotations(
    checkpoint_summaries: dict[str, dict[str, Any]],
    source_ids: Iterable[str],
    fact_keys: set[str],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Return each checkpoint row's comparison object by bundle cell.

    The run summary records them under
    ``precomputed_checkpoints.<source_id>.row_annotations``, keyed by the
    row's anchor fact key.
    """

    annotations: dict[tuple[str, str], dict[str, Any]] = {}
    for source_id in source_ids:
        value = checkpoint_summaries.get(source_id, {}).get("row_annotations")
        if value is None:
            continue
        if not isinstance(value, dict) or not value:
            raise ValueError(f"source {source_id} has malformed row_annotations")
        for fact_key, comparison in value.items():
            if fact_key not in fact_keys:
                raise ValueError(
                    f"source {source_id} row_annotations name fact "
                    f"{fact_key!r}, which is not in the bundle"
                )
            annotations[(source_id, fact_key)] = validate_comparison(
                comparison,
                context=f"source {source_id} row annotation {fact_key!r}",
            )
    return annotations


def _write_partition(path: Path, value: dict[str, Any]) -> dict[str, str]:
    content = _document(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return {"path": path.as_posix(), "sha256": _sha256(content)}


def publish_frontend_bundle(
    snapshot_path: str | Path,
    run_path: str | Path,
    output_path: str | Path,
    *,
    page_size: int = 100,
    source_labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Publish deterministic, immutable JSON partitions consumed by the web API."""

    if page_size < 1 or page_size > 250:
        raise ValueError("frontend bundle page_size must be between 1 and 250")
    output = Path(output_path)
    if output.exists():
        raise FileExistsError(f"frontend bundle already exists: {output}")
    run = Path(run_path)
    run_manifest, run_summary = _verify_run_artifact(run)
    snapshot_facts, snapshot_manifest = load_snapshot_facts(snapshot_path)
    facts = _facts_in_run_scope(snapshot_facts, run_summary)
    snapshot_id = snapshot_manifest["snapshot_id"]
    if run_manifest.get("snapshot_ids") != [snapshot_id]:
        raise ValueError("evaluation run and Chronicle snapshot IDs do not match")
    if run_summary.get("fact_count") != len(facts):
        raise ValueError("evaluation run and Chronicle snapshot fact counts do not match")

    capabilities = _read_jsonl(run / "capabilities.jsonl")
    results = _read_jsonl(run / "estimates.jsonl")
    alignments_values = _read_jsonl(run / "alignments.jsonl")
    scores_values = _read_jsonl(run / "scores.jsonl")
    source_ids = sorted(str(source_id) for source_id in run_summary["sources"])
    expected_cells = len(facts) * len(source_ids)
    capability_by_cell = {
        (row["source_id"], row["fact_key"]): row for row in capabilities
    }
    if len(capabilities) != expected_cells or len(capability_by_cell) != expected_cells:
        raise ValueError("evaluation capability matrix does not cover every frontend cell")
    result_by_cell = {(row["source_id"], row["fact_key"]): row for row in results}
    score_by_cell = {
        (row["source_id"], row["fact_key"]): row for row in scores_values
    }
    alignment_by_id = {row["alignment_id"]: row for row in alignments_values}
    if len(alignment_by_id) != len(alignments_values):
        raise ValueError("evaluation run has duplicate alignment IDs")

    checkpoint_summaries = _checkpoint_summaries(run_summary)
    # A label passed here wins over the checkpoint's own label in the run
    # summary, which wins over the built-in default.  For a checkpoint without
    # presentation, which predates checkpoint labels in bundles, the built-in
    # default still wins, so its run re-publishes byte for byte: the Belgium
    # checkpoint builder writes "Microcosm-BE v04 × Axiom rules engine" where
    # published Belgium bundles say "v0.4".
    checkpoint_labels = {
        source_id: row["label"]
        for source_id, row in checkpoint_summaries.items()
        if isinstance(row.get("label"), str)
        and row["label"].strip()
        and (
            row.get("presentation") is not None
            or source_id not in DEFAULT_SOURCE_LABELS
        )
    }
    labels = {**DEFAULT_SOURCE_LABELS, **checkpoint_labels, **(source_labels or {})}
    row_annotations = _row_annotations(
        checkpoint_summaries,
        source_ids,
        {fact.fact_key for fact in facts},
    )
    figure_labels = _figure_labels(checkpoint_summaries, source_ids)
    withheld_source_ids = {
        source_id
        for source_id in source_ids
        if _withholds_summary_measure(
            source_id, checkpoint_summaries.get(source_id, {})
        )
    }
    source_summaries: list[dict[str, Any]] = []
    for source_id in source_ids:
        source_capabilities = [
            row for row in capabilities if row["source_id"] == source_id
        ]
        dataset_version, model_version = _source_versions(results, source_id)
        value = run_summary["sources"][source_id]
        withheld = source_id in withheld_source_ids
        source_summary = {
            "source_id": source_id,
            "label": labels.get(source_id, _display_label(source_id)),
            **_source_presentation(
                source_id, checkpoint_summaries.get(source_id, {})
            ),
            "source_type": source_capabilities[0]["source_type"],
            "dataset_version": dataset_version,
            "model_version": model_version,
            "capability_count": value["capability_count"],
            "result_count": value["result_count"],
            "score": (
                {**value["score"], "display_score": None, "loss": None}
                if withheld
                else value["score"]
            ),
            "performance_buckets": _performance_buckets(
                [row for row in scores_values if row["source_id"] == source_id],
                {row["fact_key"] for row in source_capabilities},
                total=len(source_capabilities),
            ),
            "capability_statuses": value["capability_statuses"],
            "reason_codes": value["reason_codes"],
            "period_treatments": value["period_treatments"],
        }
        # A reported-totals source publishes no gap-band summary either: its
        # figures are compared one by one.
        if withheld:
            del source_summary["performance_buckets"]
        source_summaries.append(source_summary)

    output.mkdir(parents=True)
    common = {
        "schema_version": FRONTEND_BUNDLE_SCHEMA,
        "run_id": run_manifest["run_id"],
        "snapshot_id": snapshot_id,
        "jurisdictions": sorted({fact.jurisdiction for fact in facts}),
    }
    summary_document = {
        **common,
        "fact_count": len(facts),
        "matrix_complete": True,
        "sources": source_summaries,
    }
    summary_partition = _write_partition(output / "summary.json", summary_document)

    groups = _build_groups(facts, source_ids, capabilities, scores_values)
    for group in groups:
        for source_id in withheld_source_ids:
            for field in ("display_score", "loss", "performance_buckets"):
                group["sources"][source_id].pop(field)
    groups_document = {**common, "groups": groups}
    groups_partition = _write_partition(output / "groups.json", groups_document)

    rows = [
        _fact_row(
            fact,
            source_ids,
            capability_by_cell,
            result_by_cell,
            score_by_cell,
            alignment_by_id,
            row_annotations,
            figure_labels,
        )
        for fact in sorted(facts, key=lambda item: item.fact_key)
    ]
    page_count = math.ceil(len(rows) / page_size)
    fact_partitions: list[dict[str, Any]] = []
    fact_index: dict[str, int] = {}
    facets: dict[str, Any] = {
        "ledger_source": {},
        "measure": {},
        "period": {},
        "geography": {},
        "source_status": {source_id: {} for source_id in source_ids},
        "source_period_treatment": {source_id: {} for source_id in source_ids},
        "source_calibration_exposure": {source_id: {} for source_id in source_ids},
    }

    def add_facet(dimension: str, key: str, page: int) -> None:
        values = facets[dimension].setdefault(key, [])
        if not values or values[-1] != page:
            values.append(page)

    for index in range(page_count):
        page = index + 1
        page_rows = rows[index * page_size : (index + 1) * page_size]
        for row in page_rows:
            fact_index[row["fact_key"]] = page
            add_facet("ledger_source", row["ledger_source"], page)
            add_facet("measure", row["measure"], page)
            add_facet("period", row["observed_period"], page)
            add_facet("geography", row["geography_level"], page)
            for source_id, cell in row["sources"].items():
                for facet, field in (
                    ("source_status", "status"),
                    ("source_period_treatment", "period_treatment"),
                    ("source_calibration_exposure", "calibration_exposure"),
                ):
                    values = facets[facet][source_id].setdefault(cell[field], [])
                    if not values or values[-1] != page:
                        values.append(page)
        relative = Path("facts") / f"{page:05d}.json"
        partition = _write_partition(
            output / relative,
            {
                **common,
                "page": page,
                "page_size": page_size,
                "total": len(rows),
                "rows": page_rows,
            },
        )
        partition["path"] = relative.as_posix()
        fact_partitions.append({"page": page, "count": len(page_rows), **partition})

    index_partition = _write_partition(
        output / "fact-index.json",
        {**common, "facts": fact_index, "facets": facets},
    )
    manifest = {
        **common,
        "fact_count": len(facts),
        "source_ids": source_ids,
        "page_size": page_size,
        "page_count": page_count,
        "source_run_schema": run_manifest["schema_version"],
        "source_run_hashes": {
            key: value for key, value in run_manifest.items() if key.endswith("_sha256")
        },
        "partitions": {
            "summary": {**summary_partition, "path": "summary.json"},
            "groups": {**groups_partition, "path": "groups.json"},
            "fact_index": {**index_partition, "path": "fact-index.json"},
            "facts": fact_partitions,
        },
    }
    (output / "manifest.json").write_bytes(_document(manifest))
    return manifest


def _partition_descriptor(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"frontend bundle partition descriptor {field} is missing")
    path = value.get("path")
    sha256 = value.get("sha256")
    if not isinstance(path, str) or not path:
        raise ValueError(f"frontend bundle partition {field} has no path")
    if (
        path.startswith("/")
        or "\\" in path
        or any(part in ("", ".", "..") for part in path.split("/"))
        or not _PARTITION_PATH.match(path)
    ):
        raise ValueError(
            f"frontend bundle partition {field} has an unsafe path: {path!r}"
        )
    if not isinstance(sha256, str) or not _SHA256_HEX.match(sha256):
        raise ValueError(f"frontend bundle partition {field} has no SHA-256")
    return value


def frontend_bundle_partitions(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the manifest's partition descriptors in a stable order.

    The order is summary, groups, fact index, then fact pages. Every descriptor
    carries a safe relative ``path`` and a hex ``sha256``; malformed manifests
    raise ``ValueError``.
    """

    partitions = manifest.get("partitions")
    if not isinstance(partitions, dict):
        raise ValueError("frontend bundle manifest has no partitions")
    expected_keys = {"summary", "groups", "fact_index", "facts"}
    unknown_keys = set(partitions) - expected_keys
    if unknown_keys:
        unknown = ", ".join(sorted(str(key) for key in unknown_keys))
        raise ValueError(f"frontend bundle manifest has unknown partitions: {unknown}")
    for field, minimum in (("fact_count", 0), ("page_count", 0), ("page_size", 1)):
        value = manifest.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
            raise ValueError(f"frontend bundle manifest has no valid {field}")
    descriptors = [
        _partition_descriptor(partitions.get(key), f"partitions.{key}")
        for key in ("summary", "groups", "fact_index")
    ]
    facts = partitions.get("facts")
    if not isinstance(facts, list):
        raise ValueError("frontend bundle manifest has no fact partitions")
    for index, value in enumerate(facts):
        descriptor = _partition_descriptor(value, f"partitions.facts[{index}]")
        page = descriptor.get("page")
        if not isinstance(page, int) or isinstance(page, bool) or page != index + 1:
            raise ValueError("frontend bundle fact partition sequence is incomplete")
        count = descriptor.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError(f"frontend bundle fact partition {index + 1} has no count")
        descriptors.append(descriptor)
    if len(facts) != manifest.get("page_count"):
        raise ValueError("frontend bundle fact partition sequence is incomplete")
    if sum(descriptor["count"] for descriptor in facts) != manifest.get("fact_count"):
        raise ValueError("frontend bundle fact partition counts do not reconcile")
    paths = [descriptor["path"] for descriptor in descriptors]
    if len(paths) != len(set(paths)):
        raise ValueError("frontend bundle partition paths must be unique")
    return descriptors


def verify_frontend_bundle(bundle_path: str | Path) -> dict[str, Any]:
    """Verify a published frontend bundle directory and return its manifest.

    Checks the manifest schema, recomputes the SHA-256 of every partition the
    manifest lists, and confirms each partition carries the manifest's schema,
    run ID, and snapshot ID. Raises ``ValueError`` on any mismatch.
    """

    bundle = Path(bundle_path)
    manifest_path = bundle / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"frontend bundle has no manifest.json: {bundle}")
    try:
        manifest = json.loads(manifest_path.read_bytes())
    except json.JSONDecodeError as error:
        raise ValueError("frontend bundle manifest.json is not valid JSON") from error
    if not isinstance(manifest, dict):
        raise ValueError("frontend bundle manifest.json is not an object")
    if manifest.get("schema_version") != FRONTEND_BUNDLE_SCHEMA:
        raise ValueError(
            f"unsupported frontend bundle schema: {manifest.get('schema_version')!r}"
        )
    for field in ("run_id", "snapshot_id"):
        if not isinstance(manifest.get(field), str) or not manifest[field]:
            raise ValueError(f"frontend bundle manifest has no {field}")
    jurisdictions = manifest.get("jurisdictions")
    if jurisdictions is not None and (
        not isinstance(jurisdictions, list)
        or any(not isinstance(value, str) or not value for value in jurisdictions)
    ):
        raise ValueError("frontend bundle manifest jurisdictions must be strings")
    descriptors = frontend_bundle_partitions(manifest)
    for index, descriptor in enumerate(descriptors):
        path = bundle / descriptor["path"]
        if not path.is_file():
            raise ValueError(f"frontend bundle is missing {descriptor['path']}")
        content = path.read_bytes()
        if _sha256(content) != descriptor["sha256"]:
            raise ValueError(f"frontend bundle hash mismatch for {descriptor['path']}")
        try:
            document = json.loads(content)
        except json.JSONDecodeError as error:
            raise ValueError(
                f"frontend bundle partition {descriptor['path']} is not valid JSON"
            ) from error
        if not isinstance(document, dict) or any(
            document.get(field) != manifest[field]
            for field in ("schema_version", "run_id", "snapshot_id")
        ):
            raise ValueError(
                f"frontend bundle partition {descriptor['path']} belongs to "
                "another run or snapshot"
            )
        if index >= 3:
            integer_fields = {
                "page": descriptor["page"],
                "page_size": manifest["page_size"],
                "total": manifest["fact_count"],
            }
            if any(
                not isinstance(document.get(field), int)
                or isinstance(document[field], bool)
                or document[field] != expected
                for field, expected in integer_fields.items()
            ):
                raise ValueError(
                    f"frontend bundle fact partition {descriptor['path']} has "
                    "inconsistent page metadata"
                )
            rows = document.get("rows")
            if not isinstance(rows, list) or len(rows) != descriptor["count"]:
                raise ValueError(
                    f"frontend bundle fact partition {descriptor['path']} has "
                    "an inconsistent row count"
                )
    return manifest
