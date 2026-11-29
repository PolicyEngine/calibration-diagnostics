import { expect, test } from "bun:test";

import type {
  CrossDatasetFact,
  SourceSummary,
} from "./artifact";
import {
  INPUT_CARRIED_LABEL,
  buildFactDetailView,
  buildFactRowView,
  estimateSourceView,
  factCatalogHref,
  factDetailHref,
  formatFactValue,
  parseFactCatalogParams,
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

test("a fact without estimate basis keeps its status labels and records no basis", () => {
  const row = buildFactRowView(fact, sources);
  expect(row.sourceCells.microcosm.inputCarried).toBe(false);
  expect(row.sourceCells.cps.inputCarried).toBe(false);
  const detail = buildFactDetailView(fact, sources);
  expect(detail.sourceCells.microcosm).toMatchObject({
    statusLabel: "Evaluable · projected",
    estimateBasisLabel: "Not recorded",
    estimateSource: undefined,
    inputBasis: undefined,
    sourceProvenance: undefined,
  });
});

const euromod: SourceSummary = {
  ...sources[0],
  source_id: "euromod_fr2025_jrc_silc",
  label: "EUROMOD FR_2025 on EU-SILC (JRC country report 2026)",
  presentation: { input_basis: "Bundle wording for the input basis." },
  provenance: "Bundle wording for the provenance.",
};

const reportCell = {
  report_url: "https://example.test/jrc/fr-2026.pdf",
  report_sha256: "b".repeat(64),
  table: "A3.4",
  table_row: 1,
  variable: "tin_s",
  pdf_page: 144,
  printed_value: "74,963",
  printed_unit: "million national currency per year",
};

const euroFact: CrossDatasetFact = {
  ...fact,
  fact_key: "fr-income-tax-2023",
  unit: "eur",
  observed_value: "80000000000",
  sources: {
    euromod_fr2025_jrc_silc: {
      status: "evaluable_direct",
      execution_method: "precomputed_checkpoint",
      estimate: "74963000000",
      estimate_basis: "input_carried",
      estimate_source: { ...reportCell, simulated: "N" },
      benchmark_value: "80000000000",
      benchmark_period: "tax_year:2023",
      absolute_relative_error: "0.0629625",
    },
  },
};

test("an input-carried estimate reads as carried, not as a direct evaluation", () => {
  const row = buildFactRowView(euroFact, [euromod]);
  const cell = row.sourceCells.euromod_fr2025_jrc_silc;
  expect(cell).toMatchObject({
    statusLabel: INPUT_CARRIED_LABEL,
    estimateLabel: "€74.96B",
    errorLabel: "6.3% error",
    inputCarried: true,
    supported: true,
  });
  expect(cell.statusLabel).not.toContain("direct");
  expect(cell.ariaLabel).toBe(
    "EUROMOD FR_2025 on EU-SILC (JRC country report 2026): Input carried, not simulated; estimate €74.96B; 6.3% error",
  );
  expect(row.observedValue).toBe("€80.00B");

  const detail = buildFactDetailView(euroFact, [euromod]).sourceCells.euromod_fr2025_jrc_silc;
  expect(detail).toMatchObject({
    statusLabel: INPUT_CARRIED_LABEL,
    estimateBasisLabel: INPUT_CARRIED_LABEL,
    inputBasis: "Bundle wording for the input basis.",
    sourceProvenance: "Bundle wording for the provenance.",
    estimateSource: {
      text: "Report table A3.4, row 1 (tin_s), PDF page 144, printed 74,963 (million national currency per year)",
      href: "https://example.test/jrc/fr-2026.pdf",
      reportSha256: "b".repeat(64),
      simulatedLabel: "No",
    },
  });
});

test("a simulated estimate keeps its status and names its basis", () => {
  const simulated: CrossDatasetFact = {
    ...euroFact,
    sources: {
      euromod_fr2025_jrc_silc: {
        ...euroFact.sources.euromod_fr2025_jrc_silc,
        status: "evaluable_via_model",
        estimate_basis: "engine_simulated",
        estimate_source: { ...reportCell, simulated: "Y" },
      },
    },
  };
  const cell = buildFactDetailView(simulated, [euromod]).sourceCells.euromod_fr2025_jrc_silc;
  expect(cell).toMatchObject({
    statusLabel: "Evaluable · via model",
    inputCarried: false,
    estimateBasisLabel: "Engine simulated",
  });
  expect(cell.estimateSource?.simulatedLabel).toBe("Yes");
  // An unsupported cell never reads as input carried, whatever its basis.
  const unsupported: CrossDatasetFact = {
    ...euroFact,
    sources: {
      euromod_fr2025_jrc_silc: {
        status: "unsupported_concept",
        execution_method: "none",
        estimate_basis: "input_carried",
      },
    },
  };
  expect(
    buildFactRowView(unsupported, [euromod]).sourceCells.euromod_fr2025_jrc_silc,
  ).toMatchObject({ inputCarried: false, statusLabel: "Unsupported · concept" });
});

test("the estimate source line keeps only the fields the bundle gives and links only web addresses", () => {
  expect(estimateSourceView(undefined)).toBeUndefined();
  expect(estimateSourceView({})).toBeUndefined();
  expect(estimateSourceView({ table: "A3.2", simulated: "not_printed" })).toEqual({
    text: "Report table A3.2",
    href: undefined,
    reportSha256: undefined,
    simulatedLabel: "Not printed in the report",
  });
  expect(estimateSourceView({ variable: "bun_s", pdf_page: 12 })?.text).toBe(
    "Report (bun_s), PDF page 12",
  );
  expect(
    estimateSourceView({ table: "A3.4", report_url: "javascript:alert(1)" })?.href,
  ).toBeUndefined();
  // Rows and pages are positive integers; anything else is left out.
  expect(
    estimateSourceView({ table: "A3.4", table_row: 0, pdf_page: 1.5 } as never)?.text,
  ).toBe("Report table A3.4");
});

test("euro values are scaled with a euro sign; dollar values are unchanged", () => {
  expect(formatFactValue("74963000000", "eur")).toBe("€74.96B");
  expect(formatFactValue("-2500000", "EUR")).toBe("-€2.50M");
  expect(formatFactValue("950", "eur_per_month")).toBe("€950");
  expect(formatFactValue("1000000000", "usd")).toBe("$1.00B");
  // A dollars-per-euro rate stays on the dollar branch, as before.
  expect(formatFactValue("1.08", "usd_per_eur")).toBe("$1.08");
  expect(formatFactValue("1234", "europeans")).toBe("1,234");
  expect(formatFactValue("1234", "count")).toBe("1,234");
});
