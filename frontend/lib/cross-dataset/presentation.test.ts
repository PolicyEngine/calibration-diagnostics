import { expect, test } from "bun:test";
import fc from "fast-check";

import type {
  CrossDatasetGroup,
  CrossDatasetSummary,
  GroupSourceSummary,
  SourceSummary,
} from "./artifact";
import beSummaryJson from "./fixtures/be-frontend-bundle/summary.json";
import {
  CC_BY_4_0_URL,
  CROSS_DATASET_PAGE_TITLE,
  EUROMOD_ON_SILC_INPUT_BASIS,
  GROUP_DIMENSIONS,
  MIN_COMPARED_FACTS,
  PUBLISHED_BELGIUM_RUN_ID,
  PUBLISHED_TOTALS_KIND,
  SILC_INCOME_YEAR_NOT_RECORDED,
  availableGroupDimensions,
  buildGroupRows,
  buildSourceOverviews,
  comparedFactCount,
  creditSegments,
  crossDatasetUiState,
  geographyFilterOptions,
  groupFactsHref,
  isReportedTotalsSource,
  legacySourcePresentation,
  orderSourceSummaries,
  overviewCopy,
  performanceBarLabel,
  sampleFilterOptions,
  presentableText,
  shortCredit,
  showsSummaryMeasure,
  sourceAcknowledgements,
  sourceCompactLabel,
  sourceDisplayLabel,
  sourceFactsHref,
  sourcePresentation,
  sourcePresentationLines,
  summaryMeasureWithheld,
  usesNeutralWording,
} from "./presentation";
import { resolveSummary } from "./resolve";

const summary: CrossDatasetSummary = {
  schema_version: "cross_dataset.frontend_bundle.v1",
  run_id: "evaluation-test",
  snapshot_id: "chronicle-test",
  fact_count: 48_313,
  matrix_complete: true,
  sources: [
    {
      source_id: "microcosm",
      label: "Microcosm + PolicyEngine-US",
      source_type: "model_dataset_pair",
      capability_count: 48_313,
      result_count: 9_411,
      score: {
        covered: 9_411,
        scored: 9_411,
        relative_error_count: 9_400,
        display_score: "92.4338661514",
        loss: "0.1513226769",
      },
      performance_buckets: {
        within_bounds: 8_000,
        outside_bounds: 900,
        far_outside_bounds: 511,
        unavailable: 38_902,
        total: 48_313,
      },
      capability_statuses: {
        evaluable_direct: 9_259,
        evaluable_in_sample: 36,
        evaluable_projected: 116,
        unsupported_concept: 29_051,
        unsupported_period: 6_689,
      },
      reason_codes: {
        mapping_not_found: 29_051,
        period_not_supported: 6_689,
      },
      period_treatments: {
        native: 9_295,
        aligned_fact: 116,
        unsupported: 38_902,
      },
      dataset_version: "microcosm-2024",
      model_version: "policyengine-us==1.0",
    },
    {
      source_id: "cps",
      label: "Public CPS + Tax-Calculator",
      source_type: "model_dataset_pair",
      capability_count: 48_313,
      result_count: 38,
      score: {
        covered: 38,
        scored: 38,
        relative_error_count: 38,
        display_score: "91.2164300165",
        loss: "0.1756713997",
      },
      performance_buckets: {
        within_bounds: 25,
        outside_bounds: 8,
        far_outside_bounds: 5,
        unavailable: 48_275,
        total: 48_313,
      },
      capability_statuses: {
        evaluable_direct: 5,
        evaluable_via_model: 33,
        unsupported_geography: 44_844,
      },
      reason_codes: {
        geography_not_supported: 44_844,
        period_not_supported: 1_069,
      },
      period_treatments: {
        advanced_population: 38,
        unsupported: 48_275,
      },
      dataset_version: "taxcalc-cps-2014@6.7.1",
      model_version: "taxcalc==6.7.1",
    },
  ],
};

const groups: CrossDatasetGroup[] = [
  {
    dimension: "geography",
    key: "state",
    label: "State",
    fact_count: 12_000,
    sources: {
      microcosm: {
        evaluable: 5_000,
        scored: 5_000,
        relative_error_count: 4_990,
        display_score: "88",
        loss: "0.12",
        performance_buckets: {
          within_bounds: 4_000,
          outside_bounds: 600,
          far_outside_bounds: 390,
          unavailable: 7_010,
          total: 12_000,
        },
        reason_codes: { mapping_not_found: 7_000 },
      },
      cps: {
        evaluable: 0,
        scored: 0,
        relative_error_count: 0,
        display_score: null,
        loss: null,
        performance_buckets: {
          within_bounds: 0,
          outside_bounds: 0,
          far_outside_bounds: 0,
          unavailable: 12_000,
          total: 12_000,
        },
        reason_codes: { geography_not_supported: 12_000 },
      },
    },
  },
  {
    dimension: "geography_populace_calibration_sample",
    key: "state|in_sample",
    label: "State / In sample",
    fact_count: 2_000,
    sources: {
      microcosm: {
        evaluable: 2_000,
        scored: 2_000,
        relative_error_count: 1_999,
        display_score: "97",
        loss: "0.03",
        performance_buckets: {
          within_bounds: 1_900,
          outside_bounds: 80,
          far_outside_bounds: 19,
          unavailable: 1,
          total: 2_000,
        },
        reason_codes: {},
      },
      cps: {
        evaluable: 0,
        scored: 0,
        relative_error_count: 0,
        display_score: null,
        loss: null,
        performance_buckets: {
          within_bounds: 0,
          outside_bounds: 0,
          far_outside_bounds: 0,
          unavailable: 2_000,
          total: 2_000,
        },
        reason_codes: {},
      },
    },
  },
  {
    dimension: "populace_calibration_sample",
    key: "in_sample",
    label: "In sample",
    fact_count: 2_000,
    sources: {
      microcosm: {
        evaluable: 2_000,
        scored: 2_000,
        relative_error_count: 1_999,
        display_score: "97",
        loss: "0.03",
        performance_buckets: {
          within_bounds: 1_900,
          outside_bounds: 80,
          far_outside_bounds: 19,
          unavailable: 1,
          total: 2_000,
        },
        reason_codes: {},
      },
      cps: {
        evaluable: 0,
        scored: 0,
        relative_error_count: 0,
        display_score: null,
        loss: null,
        performance_buckets: {
          within_bounds: 0,
          outside_bounds: 0,
          far_outside_bounds: 0,
          unavailable: 2_000,
          total: 2_000,
        },
        reason_codes: {},
      },
    },
  },
  {
    dimension: "populace_calibration_sample",
    key: "out_of_sample",
    label: "Out of sample",
    fact_count: 46_313,
    sources: {
      microcosm: {
        evaluable: 7_411,
        scored: 7_411,
        relative_error_count: 7_401,
        display_score: "89",
        loss: "0.18",
        performance_buckets: {
          within_bounds: 6_100,
          outside_bounds: 820,
          far_outside_bounds: 481,
          unavailable: 38_912,
          total: 46_313,
        },
        reason_codes: { mapping_not_found: 29_051 },
      },
      cps: {
        evaluable: 38,
        scored: 38,
        relative_error_count: 38,
        display_score: "91.2164",
        loss: "0.175672",
        performance_buckets: {
          within_bounds: 25,
          outside_bounds: 8,
          far_outside_bounds: 5,
          unavailable: 46_275,
          total: 46_313,
        },
        reason_codes: { geography_not_supported: 44_844 },
      },
    },
  },
  {
    dimension: "ledger_source",
    key: "irs_soi",
    label: "IRS SOI",
    fact_count: 33_045,
    sources: {
      microcosm: {
        evaluable: 150,
        scored: 150,
        relative_error_count: 149,
        display_score: "96.4982",
        loss: "0.070036",
        performance_buckets: {
          within_bounds: 100,
          outside_bounds: 30,
          far_outside_bounds: 20,
          unavailable: 32_895,
          total: 33_045,
        },
        reason_codes: { mapping_not_found: 26_893, period_not_supported: 6_002 },
      },
      cps: {
        evaluable: 37,
        scored: 37,
        relative_error_count: 37,
        display_score: "90.5504",
        loss: "0.188992",
        performance_buckets: {
          within_bounds: 20,
          outside_bounds: 10,
          far_outside_bounds: 7,
          unavailable: 33_008,
          total: 33_045,
        },
        reason_codes: { geography_not_supported: 31_873, period_not_supported: 1_069 },
      },
    },
  },
  {
    dimension: "period_treatment",
    key: "aligned_fact",
    label: "Aligned fact",
    fact_count: 116,
    sources: {
      microcosm: {
        evaluable: 116,
        scored: 116,
        relative_error_count: 116,
        display_score: "94.0919",
        loss: "0.118162",
        performance_buckets: {
          within_bounds: 100,
          outside_bounds: 10,
          far_outside_bounds: 6,
          unavailable: 0,
          total: 116,
        },
        reason_codes: {},
      },
      cps: {
        evaluable: 0,
        scored: 0,
        relative_error_count: 0,
        display_score: null,
        loss: null,
        performance_buckets: {
          within_bounds: 0,
          outside_bounds: 0,
          far_outside_bounds: 0,
          unavailable: 0,
          total: 0,
        },
        reason_codes: {},
      },
    },
  },
  {
    dimension: "period_treatment",
    key: "advanced_population",
    label: "Advanced population",
    fact_count: 38,
    sources: {
      microcosm: {
        evaluable: 0,
        scored: 0,
        relative_error_count: 0,
        display_score: null,
        loss: null,
        performance_buckets: {
          within_bounds: 0,
          outside_bounds: 0,
          far_outside_bounds: 0,
          unavailable: 0,
          total: 0,
        },
        reason_codes: {},
      },
      cps: {
        evaluable: 38,
        scored: 38,
        relative_error_count: 38,
        display_score: "91.2164",
        loss: "0.175672",
        performance_buckets: {
          within_bounds: 25,
          outside_bounds: 8,
          far_outside_bounds: 5,
          unavailable: 0,
          total: 38,
        },
        reason_codes: {},
      },
    },
  },
  {
    dimension: "calibration_exposure",
    key: "direct_calibration_target",
    label: "Direct calibration target",
    fact_count: 152,
    sources: {
      microcosm: {
        evaluable: 152,
        scored: 152,
        relative_error_count: 152,
        display_score: "96.5802",
        loss: "0.068396",
        performance_buckets: {
          within_bounds: 120,
          outside_bounds: 20,
          far_outside_bounds: 12,
          unavailable: 0,
          total: 152,
        },
        reason_codes: {},
      },
      cps: {
        evaluable: 0,
        scored: 0,
        relative_error_count: 0,
        display_score: null,
        loss: null,
        performance_buckets: {
          within_bounds: 0,
          outside_bounds: 0,
          far_outside_bounds: 0,
          unavailable: 0,
          total: 0,
        },
        reason_codes: {},
      },
    },
  },
  {
    dimension: "calibration_exposure",
    key: "external_validation",
    label: "External validation",
    fact_count: 9_297,
    sources: {
      microcosm: {
        evaluable: 9_259,
        scored: 9_259,
        relative_error_count: 9_248,
        display_score: "89.4248",
        loss: "0.211504",
        performance_buckets: {
          within_bounds: 8_000,
          outside_bounds: 800,
          far_outside_bounds: 459,
          unavailable: 38,
          total: 9_297,
        },
        reason_codes: {},
      },
      cps: {
        evaluable: 38,
        scored: 38,
        relative_error_count: 38,
        display_score: "91.2164",
        loss: "0.175672",
        performance_buckets: {
          within_bounds: 25,
          outside_bounds: 8,
          far_outside_bounds: 5,
          unavailable: 0,
          total: 38,
        },
        reason_codes: {},
      },
    },
  },
];

test("keeps the page title and exposes only the requested group controls", () => {
  expect(CROSS_DATASET_PAGE_TITLE).toBe("Cross-dataset comparison");
  expect(GROUP_DIMENSIONS).toEqual([
    { key: "ledger_source", label: "Chronicle source" },
    { key: "period", label: "Period" },
    { key: "geography", label: "Geography" },
  ]);
  expect(availableGroupDimensions(groups)).toEqual([
    { key: "ledger_source", label: "Chronicle source" },
    { key: "geography", label: "Geography" },
  ]);
  expect(geographyFilterOptions(groups)).toEqual([
    { key: "state", label: "State" },
  ]);
  expect(sampleFilterOptions(groups)).toEqual([
    { key: "in_sample", label: "In sample" },
    { key: "out_of_sample", label: "Out of sample" },
  ]);
});

test("classifies loading, error, empty, and ready overview states", () => {
  expect(crossDatasetUiState({ isLoading: true })).toBe("loading");
  expect(crossDatasetUiState({ error: new Error("offline") })).toBe("error");
  expect(
    crossDatasetUiState({
      summary: { ...summary, sources: [] },
    }),
  ).toBe("empty");
  expect(crossDatasetUiState({ summary })).toBe("ready");
});

test("source metric rows keep performance inseparable from Chronicle coverage counts", () => {
  const cards = buildSourceOverviews(summary, groups);
  const microcosm = cards[0];
  const cps = cards[1];

  expect(microcosm.scoreLabel).toBe("15.1% mean error");
  expect(microcosm.coverageRateLabel).toBe("19.5% coverage");
  expect(microcosm.label).toBe("Microcosm + PolicyEngine-US");
  expect(microcosm.coverageLabel).toBe("9,411 of 48,313 facts");
  expect(microcosm.scoreScopeLabel).toBe("Mean capped error across 9,400 comparable facts");
  expect(microcosm.performanceBuckets).toEqual({
    withinBounds: 8_000,
    outsideBounds: 900,
    farOutsideBounds: 511,
    unavailable: 38_902,
    total: 48_313,
  });
  expect("coveragePercent" in microcosm).toBe(false);

  expect(cps.scoreLabel).toBe("17.6% mean error");
  expect(cps.coverageRateLabel).toBe("0.1% coverage");
  expect(cps.coverageLabel).toBe("38 of 48,313 facts");
  expect(cps.scoreScopeLabel).toBe("Mean capped error across 38 comparable facts");
  expect(cps.unsupportedCount).toBe(48_275);
  expect(cps.topUnsupportedReasons[0]).toEqual({
    key: "geography_not_supported",
    label: "Geography not supported",
    count: 44_844,
  });
});

test("source labels come directly from the bundle", () => {
  expect(
    sourceDisplayLabel({
      ...summary.sources[1],
      source_id: "taxcalc_public_cps_2024",
      label: "Tax-Calculator + public CPS",
    }),
  ).toBe("Tax-Calculator + public CPS");
});

test("group comparison headers retain bundle-authored source labels", () => {
  const rawAcs = {
    ...summary.sources[1],
    source_id: "census_acs_pums_2024",
    label: "Raw ACS PUMS",
  };
  const yale = {
    ...summary.sources[1],
    source_id: "yale_reconstruction_2024",
    label: "Yale Tax-Data + Tax-Simulator (reconstruction)",
  };
  const publishedMicrocosm = {
    ...summary.sources[0],
    source_id: "populace_us_policyengine_us_2024",
  };

  expect(sourceCompactLabel(summary.sources[0])).toBe("Microcosm + PolicyEngine-US");
  expect(sourceCompactLabel(publishedMicrocosm)).toBe("Microcosm + PolicyEngine-US");
  expect(sourceCompactLabel(summary.sources[1])).toBe("Public CPS + Tax-Calculator");
  expect(sourceCompactLabel(yale)).toBe("Yale Tax-Data + Tax-Simulator (reconstruction)");
  expect(sourceCompactLabel(rawAcs)).toBe("Raw ACS PUMS");
});

test("preserves the bundle's source order", () => {
  const rawAcs = {
    ...summary.sources[1],
    source_id: "census_acs_pums_2024",
    label: "Raw ACS PUMS",
  };
  const yale = {
    ...summary.sources[1],
    source_id: "yale_reconstruction_2024",
    label: "Yale Tax-Data + Tax-Simulator (reconstruction)",
  };
  const mixedSources = [rawAcs, yale, ...summary.sources];

  expect(orderSourceSummaries(mixedSources).map((source) => source.source_id)).toEqual([
    "census_acs_pums_2024",
    "yale_reconstruction_2024",
    "microcosm",
    "cps",
  ]);
  expect(
    buildSourceOverviews({ ...summary, sources: mixedSources }, groups).map(
      (source) => source.sourceId,
    ),
  ).toEqual([
    "census_acs_pums_2024",
    "yale_reconstruction_2024",
    "microcosm",
    "cps",
  ]);
});

test("shared metric filters select the same geography and sample for every source", () => {
  const geography = buildSourceOverviews(summary, groups, {
    geography: "state",
    sample: "all",
  });
  expect(geography[0].scoreLabel).toBe("12.0% mean error");
  expect(geography[0].coverageRateLabel).toBe("41.7% coverage");
  expect(geography[0].performanceBuckets.total).toBe(12_000);
  expect(geography[1].scoreLabel).toBe("Not scored");
  expect(geography[1].coverageRateLabel).toBe("0.0% coverage");
  expect(geography[1].performanceBuckets.total).toBe(12_000);

  const inSampleState = buildSourceOverviews(summary, groups, {
    geography: "state",
    sample: "in_sample",
  });
  expect(inSampleState[0].scoreLabel).toBe("3.0% mean error");
  expect(inSampleState[0].coverageRateLabel).toBe("100.0% coverage");
  expect(inSampleState[0].performanceBuckets).toEqual({
    withinBounds: 1_900,
    outsideBounds: 80,
    farOutsideBounds: 19,
    unavailable: 1,
    total: 2_000,
  });
  expect(inSampleState[1].scoreLabel).toBe("Not scored");
  expect(inSampleState[1].coverageRateLabel).toBe("0.0% coverage");
  expect(inSampleState[1].performanceBuckets.total).toBe(2_000);

  const outOfSample = buildSourceOverviews(summary, groups, {
    geography: "all",
    sample: "out_of_sample",
  });
  expect(outOfSample[0].scoreLabel).toBe("18.0% mean error");
  expect(outOfSample[1].scoreLabel).toBe("17.6% mean error");
  expect(outOfSample[1].performanceBuckets.total).toBe(46_313);

  const emptyIntersection = buildSourceOverviews(summary, groups, {
    geography: "congressional_district",
    sample: "in_sample",
  });
  expect(
    emptyIntersection.every(
      (source) =>
        source.scoreLabel === "Not scored" &&
        source.coverageRateLabel === "0.0% coverage" &&
        source.performanceBuckets.total === 0,
    ),
  ).toBe(true);
});

test("source scorecards identify aligned, advanced, and in-sample comparisons", () => {
  const cards = buildSourceOverviews(summary, groups);
  const microcosm = cards[0];
  const cps = cards[1];

  expect(microcosm.periodTreatments).toContainEqual({
    key: "aligned_fact",
    label: "Aligned fact",
    count: 116,
  });
  expect(microcosm.calibrationExposures).toContainEqual({
    key: "direct_calibration_target",
    label: "Direct calibration target",
    count: 152,
  });
  expect(cps.periodTreatments).toContainEqual({
    key: "advanced_population",
    label: "Advanced population",
    count: 38,
  });
  expect(cps.calibrationExposures).toContainEqual({
    key: "external_validation",
    label: "External validation",
    count: 38,
  });
});

test("group rows expose score, coverage, unsupported counts, and fact links", () => {
  const rows = buildGroupRows(groups, "ledger_source", summary.sources, "be");
  expect(rows).toHaveLength(1);
  expect(rows[0].label).toBe("IRS SOI");
  expect(rows[0].sources.microcosm).toMatchObject({
    scoreLabel: "7.0% mean error",
    coverageRateLabel: "0.5% coverage",
    coverageLabel: "150 / 33,045",
    unsupportedCount: 32_895,
    performanceBuckets: {
      withinBounds: 100,
      outsideBounds: 30,
      farOutsideBounds: 20,
      unavailable: 32_895,
      total: 33_045,
    },
  });
  expect(rows[0].sources.cps).toMatchObject({
    scoreLabel: "18.9% mean error",
    coverageRateLabel: "0.1% coverage",
    coverageLabel: "37 / 33,045",
    unsupportedCount: 33_008,
  });
  expect(rows[0].sources.cps.factHref).toBe(
    "/microcosm/datasets?country=be&view=facts&source=cps&ledger_source=irs_soi",
  );
  expect("coveragePercent" in rows[0].sources.microcosm).toBe(false);
});

test("every supported grouping maps to a stable country-scoped fact-catalog URL", () => {
  expect(groupFactsHref("concept", "irs_soi.wages", "cps", "be")).toBe(
    "/microcosm/datasets?country=be&view=facts&source=cps&measure=irs_soi.wages",
  );
  expect(groupFactsHref("period", "tax_year:2024", "cps", "be")).toBe(
    "/microcosm/datasets?country=be&view=facts&source=cps&period=tax_year%3A2024",
  );
  expect(groupFactsHref("geography", "country", "cps", "be")).toBe(
    "/microcosm/datasets?country=be&view=facts&source=cps&geography=country",
  );
  expect(groupFactsHref("period_treatment", "advanced_population", "cps", "be")).toBe(
    "/microcosm/datasets?country=be&view=facts&source=cps&period_treatment=advanced_population",
  );
  expect(groupFactsHref("calibration_exposure", "external_validation", "cps", "be")).toBe(
    "/microcosm/datasets?country=be&view=facts&source=cps&calibration_exposure=external_validation",
  );
});

const euromodSource = {
  ...summary.sources[0],
  source_id: "euromod_fr2025_jrc_silc",
  label: "EUROMOD FR_2025 on EU-SILC (JRC country report 2026)",
  model_version: "EUROMOD FR_2025 (JRC baseline)",
  dataset_version: "eu_silc_fr (JRC input, not held)",
  presentation: {
    input_basis: "Totals the bundle describes in its own words.",
    system_year: "2025",
    input_period: "EU-SILC 2023, income reference year 2022",
  },
  provenance: "Read from the report's annex tables.",
};

test("a source's presentation lines come from the bundle, each only when present", () => {
  expect(sourcePresentationLines(euromodSource)).toEqual({
    inputBasis: "Totals the bundle describes in its own words.",
    periodsLabel: "System year 2025 · Input period EU-SILC 2023, income reference year 2022",
    versionsLabel:
      "Model EUROMOD FR_2025 (JRC baseline) · Dataset eu_silc_fr (JRC input, not held)",
  });
  const overview = buildSourceOverviews({ ...summary, sources: [euromodSource] }, [])[0];
  expect(overview.inputBasis).toBe("Totals the bundle describes in its own words.");
  expect(overview.periodsLabel).toBe(
    "System year 2025 · Input period EU-SILC 2023, income reference year 2022",
  );
  expect(
    sourcePresentationLines({
      ...euromodSource,
      presentation: { system_year: "2025", input_period: "  " },
      model_version: undefined,
    }),
  ).toEqual({
    inputBasis: undefined,
    periodsLabel: "System year 2025",
    versionsLabel: "Dataset eu_silc_fr (JRC input, not held)",
  });
});

test("a source without a presentation block keeps its card as before, plus its versions", () => {
  const source = summary.sources[0];
  expect(source.presentation).toBeUndefined();
  const lines = sourcePresentationLines(source);
  expect(lines.inputBasis).toBeUndefined();
  expect(lines.periodsLabel).toBeUndefined();
  const overview = buildSourceOverviews(summary, [])[0];
  expect(overview.inputBasis).toBeUndefined();
  expect(overview.periodsLabel).toBeUndefined();
  expect(overview.label).toBe(source.label);
  expect(overview.scoreLabel).toBe("15.1% mean error");
});

test("malformed presentation values are left out, never shown", () => {
  const malformed = {
    ...euromodSource,
    presentation: { input_basis: 7, system_year: null, input_period: ["2023"] },
  } as unknown as typeof euromodSource;
  expect(sourcePresentationLines(malformed)).toMatchObject({
    inputBasis: undefined,
    periodsLabel: undefined,
  });
  expect(
    sourcePresentationLines({ ...euromodSource, presentation: "text" } as unknown as typeof euromodSource)
      .inputBasis,
  ).toBeUndefined();
  expect(presentableText("  kept  ")).toBe("kept");
  expect(presentableText("")).toBeUndefined();
  expect(presentableText(3)).toBeUndefined();
});

test("a bundle with no Microcosm source offers no Sample options", () => {
  const groups: CrossDatasetGroup[] = [
    {
      dimension: "geography",
      key: "country",
      label: "Country",
      fact_count: 4,
      sources: {},
    },
  ];
  expect(sampleFilterOptions(groups)).toEqual([]);
  expect(geographyFilterOptions(groups)).toEqual([{ key: "country", label: "Country" }]);
});

// The published Belgium bundle's summary: EUROMOD BE_2025 on EU-SILC with 4
// compared facts beside two Microcosm-BE sources with 56 and 55.
const beSummary = beSummaryJson as unknown as CrossDatasetSummary;
// The same summary under the published Belgian run's ID, as that run's
// bundle on the public dataset carries it.
const publishedBeSummary: CrossDatasetSummary = { ...beSummary, run_id: PUBLISHED_BELGIUM_RUN_ID };

// Wording a page a EUROMOD source reaches never uses.
const BANNED_WORDING = /\b(scor(e|es|ed|ing)|errors?|off|wrong|fail(s|ed|ure)?)\b/i;

// A source shaped like the US CPS source with `count` compared facts.
function withComparedFacts(count: number, sourceId = "small"): SourceSummary {
  return {
    ...summary.sources[1],
    source_id: sourceId,
    label: `Source with ${count} compared facts`,
    result_count: count,
    score: {
      covered: count,
      scored: count,
      relative_error_count: count,
      display_score: "90",
      loss: "0.1",
    },
  };
}

function groupCell(count: number, loss: string | null): GroupSourceSummary {
  return {
    evaluable: count,
    scored: count,
    relative_error_count: count,
    display_score: loss == null ? null : "90",
    loss,
    performance_buckets: {
      within_bounds: count,
      outside_bounds: 0,
      far_outside_bounds: 0,
      unavailable: Math.max(0, 300 - count),
      total: Math.max(300, count),
    },
    reason_codes: {},
  };
}

// The credit the JRC checkpoint builder writes for France.
const FR_CREDIT =
  "EUROMOD J2.0+ figures published by the JRC and the French EUROMOD national team in " +
  "EUROMOD Country Report – France 2022–2025, Annex 3 (Publications Office of the European " +
  "Union, 2026). © European Union, 2026, CC BY 4.0. Reproduced from the report; we did not " +
  "run EUROMOD. Changes: rows selected, printed millions of euro restated in euro, and each " +
  "total compared with a Eurostat administrative total.";

const reportedPresentation = {
  kind: "published_totals",
  input_basis:
    "EUROMOD totals simulated on uprated EU-SILC survey input, not administrative statistics.",
  system_year: "2022–2025 (one row per tax-benefit system year)",
  input_period: "EU-SILC 2024 (FR_2024_c1), income reference year 2023",
  credit: FR_CREDIT,
  acknowledgement: "EUROMOD figures here come from the published EUROMOD Country Reports.",
};

const reportedSource: SourceSummary = {
  ...withComparedFacts(7, "euromod_fr2026_jrc_silc"),
  label: "EUROMOD J2.0+ on EU-SILC (JRC country report 2026)",
  presentation: reportedPresentation,
  provenance: "Read from the report's annex tables.",
};

const euOnlySummary: CrossDatasetSummary = {
  ...summary,
  jurisdictions: ["FR"],
  fact_count: 73,
  sources: [reportedSource],
};

const euOnlyGroups: CrossDatasetGroup[] = [
  {
    dimension: "ledger_source",
    key: "eurostat",
    label: "Eurostat",
    fact_count: 73,
    sources: { euromod_fr2026_jrc_silc: groupCell(7, "0.04") },
  },
];

test("a source under 30 compared facts shows no summary measure; one with 30 does", () => {
  expect(MIN_COMPARED_FACTS).toBe(30);
  const below = withComparedFacts(29, "below");
  const at = withComparedFacts(30, "at");
  const page = { ...summary, fact_count: 300, sources: [below, at] };
  const pageGroups: CrossDatasetGroup[] = [
    {
      dimension: "geography",
      key: "country",
      label: "Country",
      fact_count: 300,
      sources: { below: groupCell(29, "0.1"), at: groupCell(30, "0.1") },
    },
  ];
  const [belowCard, atCard] = buildSourceOverviews(page, pageGroups);
  expect(belowCard.scoreLabel).toBeNull();
  expect(belowCard.comparedLabel).toBe("29 of 300 facts compared");
  expect(belowCard.summaryNote).toBe(
    "Fewer than 30 compared facts: each figure is compared on its own, with no summary measure.",
  );
  // The page holds a withheld source, so the shown measure reads as a gap.
  expect(atCard.scoreLabel).toBe("10.0% mean gap");
  expect(atCard.summaryNote).toBeUndefined();
  // A filter never brings a withheld measure back.
  const filtered = buildSourceOverviews(page, pageGroups, { geography: "country", sample: "all" });
  expect(filtered[0].scoreLabel).toBeNull();
  expect(filtered[1].scoreLabel).toBe("10.0% mean gap");
  // Nor does a group cell, which for a one-group source would repeat it.
  const rows = buildGroupRows(pageGroups, "geography", page.sources, "be");
  expect(rows[0].sources.below.scoreLabel).toBeNull();
  expect(rows[0].sources.at.scoreLabel).toBe("10.0% mean gap");
});

test("the US sources keep their summaries and the page keeps its copy", () => {
  expect(usesNeutralWording(summary.sources)).toBe(false);
  const cards = buildSourceOverviews(summary, groups);
  expect(cards.every((card) => card.scoreLabel != null && card.summaryNote === undefined)).toBe(
    true,
  );
  const copy = overviewCopy(summary.sources, "US");
  expect(copy).toMatchObject({
    neutralWording: false,
    numberedSources: true,
    showLegend: true,
    showGroupMatrix: true,
    sourcesTitle: "Model and dataset performance",
    groupTitle: "Error by Chronicle group",
  });
  expect(copy.description).toBe(
    "Every model or standalone dataset is classified against the complete Chronicle fact " +
      "catalog published for US. Error measures closeness only among comparable facts " +
      "executed by the current adapter, using the same fact-level 100%-capped approach as " +
      "the calibration fit view.",
  );
  expect(copy.explainerLead).toBe(
    "The reported value is the fact-level mean absolute relative error, with each fact’s " +
      "error capped at 100% before averaging. Lower is better.",
  );
  expect(copy.groupDescription).toBe(
    "Each cell shows fact-level mean error after capping each comparable fact at 100%. " +
      "Select a grouping to inspect the underlying facts and why others were not evaluated in this run.",
  );
  expect(copy.segmentLabels).toEqual({
    withinBounds: "Within 10%",
    outsideBounds: "10–25% error",
    farOutsideBounds: "Over 25% error",
    unavailable: "No mapping / no comparable error",
  });
  expect(performanceBarLabel("Microcosm + PolicyEngine-US", false)).toBe(
    "Microcosm + PolicyEngine-US target performance distribution",
  );
  expect(performanceBarLabel("Public CPS + Tax-Calculator", false, "IRS SOI")).toBe(
    "Public CPS + Tax-Calculator target performance distribution for IRS SOI",
  );
});

test("the Belgium bundle withholds only its EUROMOD source's summary and numbers no source", () => {
  const ids = beSummary.sources.map((source) => source.source_id);
  expect(ids).toEqual([
    "euromod_be2025_jrc_silc",
    "microcosm_be_v04_axiom",
    "microcosm_be_v04_euromod",
  ]);
  const [euromod, axiom, euromodRun] = beSummary.sources;
  expect(comparedFactCount(euromod.score)).toBe(4);
  expect(summaryMeasureWithheld(euromod)).toBe(true);
  expect(showsSummaryMeasure(axiom)).toBe(true);
  expect(showsSummaryMeasure(euromodRun)).toBe(true);
  expect(usesNeutralWording(beSummary.sources)).toBe(true);

  const cards = buildSourceOverviews(beSummary, []);
  expect(cards.map((card) => card.sourceId)).toEqual(ids);
  // The count stands alone, with no coverage percentage beside it.
  expect(cards[0]).toMatchObject({ scoreLabel: null, comparedLabel: "4 of 726 facts compared" });
  expect(cards[1].scoreLabel).toBe("24.8% mean gap");
  expect(cards[2].scoreLabel).toBe("19.6% mean gap");

  const copy = overviewCopy(beSummary.sources, "BE");
  expect(copy).toMatchObject({
    neutralWording: true,
    numberedSources: false,
    showLegend: true,
    showGroupMatrix: true,
    sourcesTitle: "Sources compared with Chronicle facts",
    groupTitle: "Mean gap by Chronicle group",
  });
  expect(copy.explainerLead).not.toContain("Lower is better");
  // Only the Microcosm sources get a group-matrix column and a bucket bar.
  expect(beSummary.sources.filter(showsSummaryMeasure).map((source) => source.source_id)).toEqual(
    ["microcosm_be_v04_axiom", "microcosm_be_v04_euromod"],
  );
});

test("reported totals never show a summary measure, however many facts they compare", () => {
  const reported: SourceSummary = {
    ...reportedSource,
    score: { covered: 120, scored: 120, relative_error_count: 120, display_score: "90", loss: "0.1" },
  };
  expect(isReportedTotalsSource(reported)).toBe(true);
  expect(summaryMeasureWithheld(reported)).toBe(true);
  const card = buildSourceOverviews(
    { ...euOnlySummary, fact_count: 726, sources: [reported] },
    [],
  )[0];
  expect(card.scoreLabel).toBeNull();
  expect(card.comparedLabel).toBe("120 of 726 facts compared");
  expect(card.summaryNote).toBe(
    "Totals reproduced from a published report: each figure is compared on its own, with no summary measure.",
  );
  // Only `kind: "published_totals"` makes a source reported totals: periods,
  // an input basis or a credit alone do not, nor does another kind.
  expect(PUBLISHED_TOTALS_KIND).toBe("published_totals");
  for (const presentation of [
    { system_year: "2025" },
    { credit: "Credit line." },
    { input_basis: "Synthetic population calibrated to administrative totals." },
    { kind: "synthetic_population", input_basis: EUROMOD_ON_SILC_INPUT_BASIS },
  ]) {
    expect(isReportedTotalsSource({ ...summary.sources[0], presentation })).toBe(false);
  }
  expect(
    isReportedTotalsSource({ ...summary.sources[0], presentation: { kind: "published_totals" } }),
  ).toBe(true);
  // A source with no compared facts has no measure to withhold.
  expect(summaryMeasureWithheld(withComparedFacts(0))).toBe(false);
});

test("property: from 1 to 29 compared facts the summary is withheld everywhere; from 30 it shows", () => {
  fc.assert(
    fc.property(
      fc.integer({ min: 1, max: 200 }),
      fc.double({ min: 0, max: 1, noNaN: true }),
      (count, loss) => {
        const source: SourceSummary = {
          ...withComparedFacts(count, "s"),
          score: {
            covered: count,
            scored: count,
            relative_error_count: count,
            display_score: "90",
            loss: String(loss),
          },
        };
        const page = { ...summary, fact_count: 300, sources: [source] };
        const pageGroups: CrossDatasetGroup[] = [
          {
            dimension: "ledger_source",
            key: "eurostat",
            label: "Eurostat",
            fact_count: 300,
            sources: { s: groupCell(count, String(loss)) },
          },
        ];
        const shown = count >= MIN_COMPARED_FACTS;
        expect(showsSummaryMeasure(source)).toBe(shown);
        expect(buildSourceOverviews(page, pageGroups)[0].scoreLabel != null).toBe(shown);
        expect(
          buildSourceOverviews(page, pageGroups, { geography: "country", sample: "all" })[0]
            .scoreLabel != null,
        ).toBe(shown);
        for (const row of buildGroupRows(pageGroups, "ledger_source", page.sources, "be")) {
          expect(row.sources.s.scoreLabel != null).toBe(shown);
        }
        const copy = overviewCopy(page.sources, "FR");
        expect(copy.showGroupMatrix).toBe(shown);
        expect(copy.showLegend).toBe(shown);
        expect(copy.numberedSources).toBe(shown);
      },
    ),
    { numRuns: 300 },
  );
});

test("a bundle without a relative-gap count falls back to the compared count", () => {
  expect(comparedFactCount({ scored: 12 })).toBe(12);
  expect(comparedFactCount({ scored: 12, relative_error_count: 40 })).toBe(40);
  const source: SourceSummary = {
    ...withComparedFacts(40, "s"),
    score: { covered: 12, scored: 12, display_score: "90", loss: "0.1" },
  };
  expect(summaryMeasureWithheld(source)).toBe(true);
});

test("property: source order follows the bundle, never a measure", () => {
  fc.assert(
    fc.property(
      fc.array(
        fc.tuple(
          fc.integer({ min: 0, max: 500 }),
          fc.option(fc.double({ min: 0, max: 1, noNaN: true }), { nil: null }),
        ),
        { minLength: 1, maxLength: 6 },
      ),
      (specs) => {
        const sources = specs.map(([count, loss], index): SourceSummary => ({
          ...withComparedFacts(count, `source_${index}`),
          score: {
            covered: count,
            scored: count,
            relative_error_count: count,
            display_score: null,
            loss: loss == null ? null : String(loss),
          },
        }));
        const page = { ...summary, sources };
        expect(buildSourceOverviews(page, []).map((card) => card.sourceId)).toEqual(
          sources.map((source) => source.source_id),
        );
        expect(orderSourceSummaries(sources)).toEqual(sources);
      },
    ),
    { numRuns: 200 },
  );
});

test("a page with only reported totals compares figures and shows no summary section", () => {
  const copy = overviewCopy(euOnlySummary.sources, "FR");
  expect(copy).toMatchObject({
    neutralWording: true,
    numberedSources: false,
    showLegend: false,
    showGroupMatrix: false,
    sourcesTitle: "Sources compared with Chronicle facts",
  });
  expect(copy.description).toBe(
    "Every model or standalone dataset is compared with the complete Chronicle fact catalog " +
      "published for FR.",
  );
  expect(copy.explainerLead).toContain("each of its figures is compared on its own");
  expect(copy.explainerLead).toContain("unsourced external where it names no source");
  expect(copy.explainerLead).toContain("“The report states no gap type”");
  // The line speaks for what was read: the report's cells and any sentence
  // of its text recorded for the figure, never its whole text.
  expect(copy.explainerLead).toContain(
    "when its Source and Comments cells, and any sentence of the report’s text recorded for " +
      "it, state none of these.",
  );
  expect(copy.explainerLead).not.toContain("whose report states none of these");
  expect(copy.explainerLead).not.toMatch(/unclassified/i);
  const card = buildSourceOverviews(euOnlySummary, euOnlyGroups)[0];
  expect(card).toMatchObject({
    scoreLabel: null,
    comparedLabel: "7 of 73 facts compared",
    inputBasis: reportedPresentation.input_basis,
    credit: reportedPresentation.credit,
    periodsLabel:
      "System year 2022–2025 (one row per tax-benefit system year) · " +
      "Input period EU-SILC 2024 (FR_2024_c1), income reference year 2023",
  });
  expect(buildGroupRows(euOnlyGroups, "ledger_source", euOnlySummary.sources, "be")[0].sources)
    .toMatchObject({ euromod_fr2026_jrc_silc: { scoreLabel: null } });
  expect(sourceFactsHref("euromod_fr2026_jrc_silc", "be")).toBe(
    "/microcosm/datasets?country=be&view=facts&source=euromod_fr2026_jrc_silc",
  );
});

test("copy on a page a withheld source reaches stays neutral", () => {
  const pages: SourceSummary[][] = [
    beSummary.sources,
    resolveSummary(publishedBeSummary).sources,
    euOnlySummary.sources,
    [reportedSource, ...summary.sources],
    [withComparedFacts(4, "few"), summary.sources[0]],
  ];
  for (const sources of pages) {
    const copy = overviewCopy(sources, "BE");
    const strings: string[] = [
      copy.description,
      copy.explainerLead,
      copy.sourcesTitle,
      copy.groupTitle,
      copy.groupDescription,
      ...Object.values(copy.segmentLabels),
      performanceBarLabel("Source", true),
      performanceBarLabel("Source", true, "Group"),
    ];
    const page = { ...summary, sources };
    for (const filter of [{}, { geography: "state", sample: "all" }]) {
      for (const card of buildSourceOverviews(page, groups, filter)) {
        strings.push(
          card.scoreLabel ?? "",
          card.comparedLabel,
          card.summaryNote ?? "",
          card.coverageRateLabel,
          card.scoreScopeLabel,
          card.coverageLabel,
          card.inputBasis ?? "",
          card.periodsLabel ?? "",
          card.credit ?? "",
        );
      }
    }
    for (const row of buildGroupRows(groups, "ledger_source", sources, "be")) {
      for (const cell of Object.values(row.sources)) {
        strings.push(cell.scoreLabel ?? "", cell.coverageRateLabel, cell.coverageLabel);
      }
    }
    expect(copy.neutralWording).toBe(true);
    for (const text of strings) expect(text).not.toMatch(BANNED_WORDING);
  }
});

test("each distinct acknowledgement shows once, in source order", () => {
  const second: SourceSummary = {
    ...reportedSource,
    source_id: "second",
    presentation: { ...reportedPresentation, acknowledgement: "Another acknowledgement." },
  };
  const third: SourceSummary = { ...reportedSource, source_id: "third" };
  expect(sourceAcknowledgements([reportedSource, second, third, summary.sources[0]])).toEqual([
    reportedPresentation.acknowledgement,
    "Another acknowledgement.",
  ]);
  expect(sourceAcknowledgements(summary.sources)).toEqual([]);
  expect(sourceAcknowledgements(beSummary.sources)).toEqual([]);
});

// The 2025 Belgian report's address, as the Chronicle package manifest records it.
const BE_2025_REPORT_URL =
  "https://euromod-web.jrc.ec.europa.eu/sites/default/files/2025-02/Y15_CR_BE_final.pdf";

test("the published Belgium bundle's EUROMOD source gets the dashboard's labels", () => {
  // The published bundle gives the source no presentation; its bytes stay.
  expect(beSummary.sources[0].presentation).toBeUndefined();
  // The API serves the published run resolved (resolve.ts).
  const served = resolveSummary(publishedBeSummary);
  const [euromod, axiom, euromodRun] = served.sources;
  const presentation = sourcePresentation(euromod);
  expect(presentation).toEqual(
    legacySourcePresentation(PUBLISHED_BELGIUM_RUN_ID, "euromod_be2025_jrc_silc") ?? {},
  );
  expect(presentation).toEqual({
    kind: "published_totals",
    input_basis: EUROMOD_ON_SILC_INPUT_BASIS,
    system_year: "2023",
    // The report's Table 3.1: "SILC 2022 - Income Year 2021", BE_2022_c1.
    input_period: "EU-SILC 2022 (BE_2022_c1), income reference year 2021",
    silc_income_year: "2021",
    credit: expect.stringContaining("JRC and the Belgian EUROMOD national team"),
    report_url: BE_2025_REPORT_URL,
  });
  expect(isReportedTotalsSource(euromod)).toBe(true);
  expect(isReportedTotalsSource(axiom)).toBe(false);
  expect(isReportedTotalsSource(euromodRun)).toBe(false);
  // The API withholds its summary measures, as a bundle with `kind` does.
  expect(euromod.score).toMatchObject({ display_score: null, loss: null, scored: 4 });
  expect("performance_buckets" in euromod).toBe(false);
  expect(axiom).toBe(publishedBeSummary.sources[1]);
  expect(euromodRun).toBe(publishedBeSummary.sources[2]);

  const card = buildSourceOverviews(served, [])[0];
  expect(card).toMatchObject({
    scoreLabel: null,
    comparedLabel: "4 of 726 facts compared",
    inputBasis: EUROMOD_ON_SILC_INPUT_BASIS,
    periodsLabel:
      "System year 2023 · Input period EU-SILC 2022 (BE_2022_c1), income reference year 2021",
    reportUrl: BE_2025_REPORT_URL,
    summaryNote:
      "Totals reproduced from a published report: each figure is compared on its own, with no summary measure.",
    performanceBuckets: {
      withinBounds: 0,
      outsideBounds: 0,
      farOutsideBounds: 0,
      unavailable: 0,
      total: 0,
    },
  });
  expect(card.credit).toContain("JRC and the Belgian EUROMOD national team");
  expect(card.credit).toContain("EUROMOD Country Report – Belgium 2021–2024");
  expect(card.credit).toContain("© European Union, 2025, CC BY 4.0");
  expect(shortCredit(card.credit)).toBe("JRC and the Belgian EUROMOD national team, CC BY 4.0");
  // The card's credit links the report as well as the licence.
  expect(creditSegments(card.credit ?? "", card.reportUrl).filter((part) => part.href)).toEqual([
    { text: "EUROMOD Country Report – Belgium 2021–2024", href: BE_2025_REPORT_URL },
    { text: "CC BY 4.0", href: CC_BY_4_0_URL },
  ]);
  // The fallback carries no acknowledgement of its own.
  expect(sourceAcknowledgements(served.sources)).toEqual([]);
  // The Microcosm-BE cards keep their lines as the bundle gives them.
  expect(buildSourceOverviews(served, [])[1]).toMatchObject({
    inputBasis: undefined,
    credit: undefined,
    reportUrl: undefined,
    scoreLabel: "24.8% mean gap",
  });
});

test("the Belgian fallback applies to that one run and source ID, and only without a presentation", () => {
  const plain = publishedBeSummary.sources[0];
  const withSource = (source: SourceSummary, runId = PUBLISHED_BELGIUM_RUN_ID) =>
    resolveSummary({ ...publishedBeSummary, run_id: runId, sources: [source] }).sources[0];
  // A bundle that gives the source a presentation of its own wins.
  const own = { kind: "published_totals", input_basis: "Bundle wording." };
  expect(sourcePresentation(withSource({ ...plain, presentation: own }))).toEqual(own);
  // The view functions read only what the API serves: the bundle's source
  // as read gets nothing from the dashboard.
  expect(sourcePresentation(plain)).toEqual({});
  // Its 2026 successor, and every other ID, gets nothing from the dashboard.
  for (const id of ["euromod_be2026_jrc_silc", "euromod_fr2026_jrc_silc", "microcosm_be_v04_axiom"]) {
    expect(sourcePresentation(withSource({ ...plain, source_id: id }))).toEqual({});
    expect(isReportedTotalsSource(withSource({ ...plain, source_id: id }))).toBe(false);
  }
  // The fixture's own run is a Belgium-shaped bundle that was never
  // published: it gets nothing either.
  expect(beSummary.run_id).not.toBe(PUBLISHED_BELGIUM_RUN_ID);
  expect(resolveSummary(beSummary)).toEqual(beSummary);
  expect(isReportedTotalsSource(withSource(plain, beSummary.run_id))).toBe(false);
  fc.assert(
    fc.property(fc.string(), (id) => {
      fc.pre(id !== "euromod_be2025_jrc_silc");
      expect(legacySourcePresentation(PUBLISHED_BELGIUM_RUN_ID, id)).toBeUndefined();
      const source = withSource({ ...plain, source_id: id });
      expect(sourcePresentation(source)).toEqual({});
      expect(summaryMeasureWithheld(source)).toBe(true); // 4 compared facts
      expect(isReportedTotalsSource(source)).toBe(false);
    }),
    { numRuns: 300 },
  );
  fc.assert(
    fc.property(fc.string(), (runId) => {
      fc.pre(runId !== PUBLISHED_BELGIUM_RUN_ID);
      expect(legacySourcePresentation(runId, "euromod_be2025_jrc_silc")).toBeUndefined();
      const source = withSource(plain, runId);
      expect(source).toBe(plain);
      expect(isReportedTotalsSource(source)).toBe(false);
    }),
    { numRuns: 300 },
  );
  // Inherited object keys are not IDs, and non-strings are not IDs.
  for (const id of ["constructor", "__proto__", "toString", "hasOwnProperty"]) {
    expect(legacySourcePresentation(PUBLISHED_BELGIUM_RUN_ID, id)).toBeUndefined();
    expect(legacySourcePresentation(id, "euromod_be2025_jrc_silc")).toBeUndefined();
    expect(sourcePresentation(withSource({ ...plain, source_id: id }))).toEqual({});
  }
  for (const value of [undefined, null, 7, {}, ["euromod_be2025_jrc_silc"]]) {
    expect(legacySourcePresentation(value, "euromod_be2025_jrc_silc")).toBeUndefined();
    expect(legacySourcePresentation(PUBLISHED_BELGIUM_RUN_ID, value)).toBeUndefined();
  }
});

test("a credit links its licence, and its report when the address is known", () => {
  const url = "https://example.test/jrc/Y16_CR_FR.pdf";
  const segments = creditSegments(FR_CREDIT, url);
  expect(segments.map((segment) => segment.text).join("")).toBe(FR_CREDIT);
  expect(segments.filter((segment) => segment.href)).toEqual([
    { text: "EUROMOD Country Report – France 2022–2025", href: url },
    { text: "CC BY 4.0", href: CC_BY_4_0_URL },
  ]);
  expect(CC_BY_4_0_URL).toBe("https://creativecommons.org/licenses/by/4.0/");
  // Without an https address only the licence is linked.
  for (const reportUrl of [undefined, "http://example.test/report.pdf", "javascript:alert(1)"]) {
    expect(
      creditSegments(FR_CREDIT, reportUrl).filter((segment) => segment.href),
    ).toEqual([{ text: "CC BY 4.0", href: CC_BY_4_0_URL }]);
  }
  // A credit that names no report title gets a report link after it.
  expect(creditSegments("Figures by the JRC, CC BY 4.0.", url)).toEqual([
    { text: "Figures by the JRC, " },
    { text: "CC BY 4.0", href: CC_BY_4_0_URL },
    { text: "." },
    { text: " " },
    { text: "Report (PDF)", href: url },
  ]);
});

test("each figure's short credit names the JRC and the national team under CC BY 4.0", () => {
  expect(shortCredit(FR_CREDIT)).toBe("JRC and the French EUROMOD national team, CC BY 4.0");
  // A credit worded another way is kept whole, never dropped.
  expect(shortCredit("Figures by the JRC.")).toBe("Figures by the JRC.");
  expect(shortCredit("  ")).toBeUndefined();
  expect(shortCredit(undefined)).toBeUndefined();
});
