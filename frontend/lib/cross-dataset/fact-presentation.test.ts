import { expect, test } from "bun:test";

import type {
  CrossDatasetFact,
  FactSourceCell,
  SourceSummary,
} from "./artifact";
import {
  buildFactDetailView,
  buildFactRowView,
  CAPABILITY_FILTER_STATUSES,
  factCatalogHref,
  factDetailHref,
  parseFactCatalogParams,
  statusLabel,
} from "./fact-presentation";

const sources: SourceSummary[] = [
  {
    source_id: "microcosm",
    label: "Microcosm + PolicyEngine-US",
    source_type: "model_dataset_pair",
    capability_count: 2,
    result_count: 1,
    score: { covered: 1, scored: 1, display_score: "95", loss: "0.1" },
    performance_buckets: {
      within_bounds: 1,
      outside_bounds: 0,
      far_outside_bounds: 0,
      unavailable: 1,
      total: 2,
    },
    capability_statuses: { evaluable_projected: 1, unsupported_concept: 1 },
    reason_codes: { mapping_not_found: 1 },
    period_treatments: { aligned_fact: 1, unsupported: 1 },
    dataset_version: "microcosm-2024",
    model_version: "policyengine-us==1.0",
  },
  {
    source_id: "cps",
    label: "Public CPS + Tax-Calculator",
    source_type: "model_dataset_pair",
    capability_count: 2,
    result_count: 0,
    score: { covered: 0, scored: 0, display_score: null, loss: null },
    performance_buckets: {
      within_bounds: 0,
      outside_bounds: 0,
      far_outside_bounds: 0,
      unavailable: 2,
      total: 2,
    },
    capability_statuses: { unsupported_geography: 2 },
    reason_codes: { geography_not_supported: 2 },
    period_treatments: { unsupported: 2 },
  },
];

const fact: CrossDatasetFact = {
  fact_key: "irs-soi-dividends-2023",
  label: "Ordinary dividends",
  ledger_source: "irs_soi",
  measure: "irs_soi.ordinary_dividends",
  unit: "usd",
  observed_period: "tax_year:2023",
  observed_value: "1000000000",
  geography_level: "country",
  geography_id: "0100000US",
  entity: "tax_unit",
  dimensions: { filing_status: "all" },
  universe_constraints: [{ domain: "returns_with_dividends" }],
  provenance: {
    source_record_id: "soi-2023-1.4",
    source_table: "SOI table 1.4",
    url: "https://example.test/soi",
    source_sha256: "a".repeat(64),
  },
  sources: {
    microcosm: {
      status: "evaluable_projected",
      execution_method: "model",
      mapping_id: "microcosm-ordinary-dividends",
      mapping_quality: "exact",
      period_treatment: "aligned_fact",
      calibration_exposure: "direct_calibration_target",
      score_eligible: true,
      population_period: "calendar_year:2024",
      policy_period: "tax_year:2024",
      required_variables: ["ordinary_dividends", "household_weight"],
      estimate: "1080000000",
      benchmark_value: "1050000000",
      benchmark_period: "tax_year:2024",
      benchmark_basis: "aligned_fact",
      absolute_relative_error: "0.0285714286",
      standard_error: "2500000",
      margin_of_error_90: "4112500",
      alignment: {
        source_period: "tax_year:2023",
        target_period: "tax_year:2024",
        factor: "1.05",
        method: "microcosm_target_uprating",
      },
      dataset_version: "microcosm-2024",
      model_version: "policyengine-us==1.0",
    },
    cps: {
      status: "unsupported_geography",
      reason_code: "geography_not_supported",
      reason_detail: "Only national facts can be evaluated.",
      execution_method: "none",
      mapping_quality: "none",
      period_treatment: "unsupported",
      calibration_exposure: "unknown_exposure",
      score_eligible: false,
    },
  },
};

test("catalog query parser accepts supported filters and normalizes unsafe pagination", () => {
  const parsed = parseFactCatalogParams(
    new URLSearchParams(
      "view=facts&source=microcosm&ledger_source=irs_soi&period=tax_year%3A2023" +
        "&period_treatment=aligned_fact&calibration_exposure=direct_calibration_target" +
        "&status=evaluable_projected&search=dividend&page=-2&page_size=999&sort=error_desc" +
        "&country=be",
    ),
  );
  expect(parsed).toEqual({
    country: "be",
    source: "microcosm",
    status: "evaluable_projected",
    chronicleSource: "irs_soi",
    measure: "",
    period: "tax_year:2023",
    geography: "",
    periodTreatment: "aligned_fact",
    calibrationExposure: "direct_calibration_target",
    search: "dividend",
    page: 1,
    pageSize: 100,
    sort: "error_desc",
  });
});

test("catalog and detail URLs preserve stable filters and encode fact keys", () => {
  const current = parseFactCatalogParams(
    new URLSearchParams("country=be&source=cps&ledger_source=irs_soi&search=income&page=3"),
  );
  expect(factCatalogHref(current, { page: 4 })).toBe(
    "/microcosm/datasets?view=facts&country=be&source=cps&ledger_source=irs_soi&search=income&page=4",
  );
  expect(factCatalogHref(current, { search: "", page: 1 })).toBe(
    "/microcosm/datasets?view=facts&country=be&source=cps&ledger_source=irs_soi",
  );
  expect(factDetailHref("irs/soi fact", current)).toBe(
    "/microcosm/datasets?view=fact&fact_key=irs%2Fsoi+fact&country=be&source=cps&ledger_source=irs_soi&search=income&page=3",
  );
});

test("catalog parsing defaults to US and lets the selected country override stale URL state", () => {
  expect(parseFactCatalogParams(new URLSearchParams()).country).toBe("us");
  expect(parseFactCatalogParams(new URLSearchParams("country=us"), "uk").country).toBe("uk");
});

test("fact rows show sparse supported and unsupported cells accessibly", () => {
  const row = buildFactRowView(fact, sources);
  expect(row.observedValue).toBe("$1.00B");
  expect(row.observedPeriod).toBe("Tax year 2023");
  expect(row.detailHref).toBe(
    "/microcosm/datasets?view=fact&fact_key=irs-soi-dividends-2023&country=us",
  );
  expect(row.sourceCells.microcosm).toMatchObject({
    statusLabel: "Evaluable · projected",
    estimateLabel: "$1.08B",
    errorLabel: "2.9% error",
    ariaLabel:
      "Microcosm + PolicyEngine-US: Evaluable, projected; estimate $1.08B; 2.9% error",
  });
  expect(row.sourceCells.cps).toMatchObject({
    statusLabel: "Unsupported · geography",
    estimateLabel: "Not evaluated",
    reasonLabel: "Geography not supported",
    ariaLabel:
      "Public CPS + Tax-Calculator: Unsupported, geography; Geography not supported",
  });
});

test("fact rows and detail name an ED Federal Student Aid fact's Chronicle source", () => {
  const edFsaFact: CrossDatasetFact = { ...fact, ledger_source: "ed_fsa" };
  expect(buildFactRowView(edFsaFact, sources).chronicleSource).toBe(
    "ED · Federal Student Aid",
  );
  expect(buildFactDetailView(edFsaFact, sources).observation.sourceLabel).toBe(
    "ED · Federal Student Aid",
  );
});

test("fact detail separates original observation, aligned benchmark, and estimate", () => {
  const detail = buildFactDetailView(fact, sources);
  expect(detail.observation).toMatchObject({
    valueLabel: "$1.00B",
    periodLabel: "Tax year 2023",
    sourceLabel: "IRS Statistics of Income",
    geographyLabel: "Country · 0100000US",
  });
  expect(detail.provenance).toContainEqual({
    label: "Source record",
    value: "soi-2023-1.4",
  });
  expect(detail.sourceCells.microcosm).toMatchObject({
    estimateLabel: "$1.08B",
    benchmarkLabel: "$1.05B",
    benchmarkPeriodLabel: "Tax year 2024",
    benchmarkBasisLabel: "Aligned fact",
    mappingLabel: "microcosm-ordinary-dividends",
    executionLabel: "Model · exact",
    populationPeriodLabel: "Calendar year 2024",
    policyPeriodLabel: "Tax year 2024",
    calibrationExposureLabel: "Direct calibration target (in-sample)",
    standardErrorLabel: "$2.50M",
    marginOfError90Label: "$4.11M",
  });
  expect(detail.sourceCells.microcosm.alignment).toContainEqual({
    label: "Method",
    value: "microcosm_target_uprating",
  });
  expect(detail.sourceCells.cps).toMatchObject({
    benchmarkLabel: "Not available",
    mappingLabel: "Not mapped",
    reasonLabel: "Only national facts can be evaluated.",
  });
});

function withMicrocosmCell(patch: Partial<FactSourceCell>): CrossDatasetFact {
  return {
    ...fact,
    sources: { ...fact.sources, microcosm: { ...fact.sources.microcosm, ...patch } },
  };
}

test("approximate mappings have an explicit label and a capability filter option", () => {
  expect(statusLabel("approximate_mapping")).toBe("Approximate mapping");
  expect(CAPABILITY_FILTER_STATUSES.map((status) => [status, statusLabel(status)])).toEqual([
    ["evaluable_direct", "Evaluable · direct"],
    ["evaluable_via_model", "Evaluable · via model"],
    ["evaluable_in_sample", "Evaluable · in-sample"],
    ["evaluable_projected", "Evaluable · projected"],
    ["approximate_mapping", "Approximate mapping"],
    ["unsupported_concept", "Unsupported · concept"],
    ["unsupported_constraint", "Unsupported · constraint"],
    ["unsupported_entity", "Unsupported · entity"],
    ["unsupported_geography", "Unsupported · geography"],
    ["unsupported_period", "Unsupported · period"],
    ["private_input", "Unsupported · private input"],
    ["not_applicable", "Not applicable"],
  ]);
});

test("approximate mappings with a period alignment name both in the pill", () => {
  const projected = withMicrocosmCell({
    status: "evaluable_projected",
    mapping_quality: "approximate",
    score_eligible: false,
  });
  expect(buildFactRowView(projected, sources).sourceCells.microcosm).toMatchObject({
    statusLabel: "Approximate mapping · projected",
    scoreNoteLabel: "Not scored",
    ariaLabel:
      "Microcosm + PolicyEngine-US: Approximate mapping, projected; estimate $1.08B; 2.9% error; Not scored",
  });
  // Exact projected cells keep the plain projected label.
  expect(buildFactRowView(fact, sources).sourceCells.microcosm.statusLabel).toBe(
    "Evaluable · projected",
  );
});

test("unadjusted period comparisons are flagged for the detail banner", () => {
  expect(buildFactDetailView(fact, sources).sourceCells.microcosm.unadjustedAlignment).toBe(false);

  const byModel = withMicrocosmCell({
    alignment: { alignment_model: "unadjusted_period_comparison", target_period: "month:2026-03" },
  });
  expect(buildFactDetailView(byModel, sources).sourceCells.microcosm.unadjustedAlignment).toBe(
    true,
  );

  // Equal values without the declared model are not an unadjusted comparison.
  const byValue = withMicrocosmCell({
    alignment: { observed_value: "1000000000", aligned_value: "1000000000" },
  });
  expect(buildFactDetailView(byValue, sources).sourceCells.microcosm.unadjustedAlignment).toBe(
    false,
  );

  const transformed = withMicrocosmCell({
    alignment: { observed_value: "1000000000", aligned_value: "1050000000" },
  });
  expect(
    buildFactDetailView(transformed, sources).sourceCells.microcosm.unadjustedAlignment,
  ).toBe(false);
});

test("a calendar-year aggregation equal to its month's value keeps the transformation banner", () => {
  // A calendar-year average combines twelve months; equalling January's value
  // does not make it the unadjusted January observation.
  const calendarYear = withMicrocosmCell({
    benchmark_value: "1000000000",
    benchmark_period: "calendar_year:2025",
    alignment: {
      alignment_model: "fns_monthly_calendar_year",
      observed_period: "month:2025-01",
      target_period: "calendar_year:2025",
      observed_value: "1000000000",
      aligned_value: "1000000000",
    },
  });
  const detail = buildFactDetailView(calendarYear, sources).sourceCells.microcosm;
  expect(detail.unadjustedAlignment).toBe(false);
  expect(detail.alignment).toContainEqual({
    label: "Alignment Model",
    value: "fns_monthly_calendar_year",
  });
});

test("approximate cells show their error and say they are not scored", () => {
  const approximate = withMicrocosmCell({
    status: "approximate_mapping",
    mapping_quality: "approximate",
    score_eligible: false,
  });
  expect(buildFactRowView(approximate, sources).sourceCells.microcosm).toMatchObject({
    statusLabel: "Approximate mapping",
    estimateLabel: "$1.08B",
    errorLabel: "2.9% error",
    scoreNoteLabel: "Not scored",
    supported: true,
    scored: false,
    ariaLabel:
      "Microcosm + PolicyEngine-US: Approximate mapping; estimate $1.08B; 2.9% error; Not scored",
  });
  expect(buildFactDetailView(approximate, sources).sourceCells.microcosm).toMatchObject({
    executionLabel: "Model · approximate",
    errorLabel: "2.9% error",
    scoreNoteLabel: "Not scored",
    scored: false,
  });
});

test("score eligibility sets the scored flag and bundles without it stay scored", () => {
  const eligible = buildFactRowView(fact, sources).sourceCells.microcosm;
  expect(eligible).toMatchObject({ scored: true, scoreNoteLabel: "" });
  expect(eligible.ariaLabel).not.toContain("Not scored");

  // An evaluable status does not imply a score: unadjusted period alignments and
  // non-anchor months execute with score_eligible false.
  expect(
    buildFactRowView(withMicrocosmCell({ score_eligible: false }), sources).sourceCells.microcosm,
  ).toMatchObject({
    statusLabel: "Evaluable · projected",
    errorLabel: "2.9% error",
    scoreNoteLabel: "Not scored",
    scored: false,
    ariaLabel:
      "Microcosm + PolicyEngine-US: Evaluable, projected; estimate $1.08B; 2.9% error; Not scored",
  });

  const { score_eligible: _omitted, ...legacyCell } = fact.sources.microcosm;
  const legacyFact: CrossDatasetFact = {
    ...fact,
    sources: { ...fact.sources, microcosm: legacyCell },
  };
  expect("score_eligible" in legacyCell).toBe(false);
  expect(buildFactRowView(legacyFact, sources).sourceCells.microcosm).toEqual(eligible);
});

test("only supported cells carry the not-scored marker", () => {
  const unsupported = buildFactRowView(fact, sources).sourceCells.cps;
  expect(unsupported).toMatchObject({ supported: false, scored: false, scoreNoteLabel: "" });
  expect(unsupported.ariaLabel).toBe(
    "Public CPS + Tax-Calculator: Unsupported, geography; Geography not supported",
  );

  const missing = buildFactRowView(
    { ...fact, sources: { microcosm: fact.sources.microcosm } },
    sources,
  ).sourceCells.cps;
  expect(missing).toMatchObject({
    statusLabel: "Missing capability cell",
    supported: false,
    scored: false,
    scoreNoteLabel: "",
  });

  expect(
    buildFactRowView(
      withMicrocosmCell({ score_eligible: false, absolute_relative_error: null }),
      sources,
    ).sourceCells.microcosm,
  ).toMatchObject({
    errorLabel: "",
    scoreNoteLabel: "Not scored",
    ariaLabel: "Microcosm + PolicyEngine-US: Evaluable, projected; estimate $1.08B; Not scored",
  });
});
