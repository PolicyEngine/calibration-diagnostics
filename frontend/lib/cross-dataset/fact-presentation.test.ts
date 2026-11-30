import { expect, test } from "bun:test";

import fc from "fast-check";

import type {
  CrossDatasetFact,
  CrossDatasetSummary,
  SourceSummary,
} from "./artifact";
import beSummaryJson from "./fixtures/be-frontend-bundle/summary.json";
import {
  INPUT_CARRIED_COLUMN_NOTE,
  INPUT_CARRIED_LABEL,
  INPUT_CARRIED_NOTE,
  NO_GAP_TYPE_STATED,
  buildFactDetailView,
  buildFactRowView,
  cellGapLabel,
  estimateSourceView,
  factCatalogHref,
  factColumnHeader,
  factDetailHref,
  factSortOptions,
  formatFactValue,
  gapTagLabel,
  gapTagViews,
  parseFactCatalogParams,
  reportStatementLine,
} from "./fact-presentation";
import {
  PUBLISHED_BELGIUM_RUN_ID,
  SILC_INCOME_YEAR_NOT_RECORDED,
  overviewCopy,
} from "./presentation";
import { resolveFactRows, resolveSummary } from "./resolve";

const sources: SourceSummary[] = [
  {
    source_id: "microcosm",
    label: "Microcosm + PolicyEngine-US",
    source_type: "model_dataset_pair",
    capability_count: 2,
    result_count: 1,
    // A source with a summary measure (at least 30 compared facts).
    score: {
      covered: 9_411,
      scored: 9_411,
      relative_error_count: 9_400,
      display_score: "95",
      loss: "0.1",
    },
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
  presentation: { kind: "published_totals", input_basis: "Bundle wording for the input basis." },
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
  ledger_source: "eurostat",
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
  // Reported totals are compared figure by figure: no percentage, the
  // Chronicle fact they are compared with, and a gap tag line.
  expect(cell).toMatchObject({
    statusLabel: INPUT_CARRIED_LABEL,
    estimateLabel: "€74.96B",
    errorLabel: "",
    figureByFigure: true,
    inputBasisLine: "Bundle wording for the input basis.",
    inputCarriedNote: INPUT_CARRIED_NOTE,
    // Neither the cell nor its source names a system year or SILC income year.
    systemYearLabel: undefined,
    silcIncomeYear: undefined,
    silcIncomeYearLabel: SILC_INCOME_YEAR_NOT_RECORDED,
    figureYearsLine: SILC_INCOME_YEAR_NOT_RECORDED,
    benchmarkLine: "Compared with Eurostat €80.00B",
    // The cell has no comparison, so it shows no gap line.
    gapLabel: undefined,
    inputCarried: true,
    supported: true,
    reportUrl: "https://example.test/jrc/fr-2026.pdf",
  });
  expect(cell.statusLabel).not.toContain("direct");
  expect(cell.ariaLabel).toBe(
    "EUROMOD FR_2025 on EU-SILC (JRC country report 2026): Input carried, not simulated; " +
      "estimate €74.96B; Bundle wording for the input basis.; " +
      INPUT_CARRIED_NOTE +
      "; " +
      SILC_INCOME_YEAR_NOT_RECORDED +
      "; Compared with Eurostat €80.00B",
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

const INPUT_BASIS =
  "EUROMOD totals simulated on uprated EU-SILC survey input, not administrative statistics.";

// Wording a page a EUROMOD source reaches never uses.
const BANNED_WORDING = /\b(scor(e|es|ed|ing)|errors?|off|wrong|fail(s|ed|ure)?)\b/i;

// The credit the JRC checkpoint builder writes for France.
const FR_CREDIT =
  "EUROMOD J2.0+ figures published by the JRC and the French EUROMOD national team in " +
  "EUROMOD Country Report – France 2022–2025, Annex 3 (Publications Office of the European " +
  "Union, 2026). © European Union, 2026, CC BY 4.0. Reproduced from the report; we did not " +
  "run EUROMOD. Changes: rows selected, printed millions of euro restated in euro, and each " +
  "total compared with a Eurostat administrative total.";

const FR_SHORT_CREDIT = "JRC and the French EUROMOD national team, CC BY 4.0";

// Strips the two places "simulated" may appear: the mandated input-basis
// sentence and "not simulated". What is left must never say simulated.
function simulatedResidue(text: string): string {
  return text.replaceAll(INPUT_BASIS, "").replace(/\bnot simulated\b/gi, "");
}

// A EUROMOD-on-SILC source as the JRC checkpoints publish it: 7 compared
// facts, null summary measures, its kind, an input basis, periods, a credit
// and an acknowledgement.
const jrc: SourceSummary = {
  ...sources[0],
  source_id: "euromod_fr2026_jrc_silc",
  label: "EUROMOD J2.0+ on EU-SILC (JRC country report 2026)",
  score: { covered: 7, scored: 7, relative_error_count: 7, display_score: null, loss: null },
  presentation: {
    kind: "published_totals",
    input_basis: INPUT_BASIS,
    system_year: "2022–2025 (one row per tax-benefit system year)",
    input_period: "EU-SILC 2024 (FR_2024_c1), income reference year 2023",
    silc_income_year: "2023",
    credit: FR_CREDIT,
    acknowledgement: "EUROMOD figures here come from the published EUROMOD Country Reports.",
  },
  provenance: "Bundle wording for the provenance.",
};

const jrcCell = {
  status: "evaluable_via_model",
  execution_method: "precomputed",
  mapping_id: "precomputed-checkpoint:a3_6_r26_bunct_s_2022",
  mapping_quality: "exact",
  period_treatment: "native",
  calibration_exposure: "out_of_sample",
  score_eligible: true,
  population_period: "calendar_year:2024",
  // The bundle writes the row's system year, input basis, credit and SILC
  // income year on each figure.
  policy_period: "calendar_year:2022",
  input_basis: INPUT_BASIS,
  credit: FR_CREDIT,
  silc_income_year: "2023",
  estimate: "33606000000",
  estimate_basis: "engine_simulated",
  estimate_source: {
    ...reportCell,
    table: "A3.6",
    table_row: 26,
    variable: "bunct_s",
    pdf_page: 184,
    printed_value: "33,606",
    simulated: "Y",
  },
  benchmark_value: "32767670000",
  benchmark_period: "calendar_year:2022",
  benchmark_basis: "chronicle_observed",
  absolute_relative_error: "0.0255840589",
  gap_tags: ["unsourced_external"],
  tag_evidence: { pdf_page: 174, source: "-", comments: "" },
  external_survey_based_stated: false,
  external_scope_beyond_private_households_stated: false,
};

const jrcFact: CrossDatasetFact = {
  ...fact,
  fact_key: "fr-unemployment-2022",
  label: "France 2022 unemployment benefit expenditure",
  ledger_source: "eurostat",
  unit: "eur",
  observed_period: "calendar_year:2022",
  observed_value: "32767670000",
  sources: { euromod_fr2026_jrc_silc: jrcCell },
};

test("a reproduced report total names its system year, its benchmark and its gap tag", () => {
  const cell = buildFactRowView(jrcFact, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
  expect(cell).toMatchObject({
    statusLabel: "Evaluable · via model",
    estimateLabel: "€33.61B",
    errorLabel: "",
    figureByFigure: true,
    inputBasisLine: INPUT_BASIS,
    inputCarriedNote: undefined,
    systemYear: "2022",
    systemYearLabel: "System year 2022",
    // From the cell, which the bundle writes on each figure.
    silcIncomeYear: "2023",
    silcIncomeYearLabel: "SILC income year 2023",
    figureYearsLine: "System year 2022 · SILC income year 2023",
    benchmarkLine: "Compared with Eurostat €32.77B",
    gapLabel: "Gap tag: Unsourced external figure",
    externalFlags: [],
    creditLine: FR_SHORT_CREDIT,
    reportUrl: "https://example.test/jrc/fr-2026.pdf",
    inputCarried: false,
  });
  // Each figure carries its input basis, system year, SILC income year and
  // credit.
  expect(cell.ariaLabel).toBe(
    "EUROMOD J2.0+ on EU-SILC (JRC country report 2026): Evaluable, via model; " +
      "estimate €33.61B; " +
      INPUT_BASIS +
      "; System year 2022 · SILC income year 2023; " +
      "Compared with Eurostat €32.77B; Gap tag: Unsourced external figure; " +
      FR_SHORT_CREDIT,
  );

  const detail = buildFactDetailView(jrcFact, [jrc]);
  expect(detail).toMatchObject({
    neutralWording: true,
    benchmarkNotePrefix: "The comparison uses",
    uncertaintyNote: "The comparison still uses the point estimate above.",
    acknowledgements: ["EUROMOD figures here come from the published EUROMOD Country Reports."],
  });
  expect(detail.sourceCells.euromod_fr2026_jrc_silc).toMatchObject({
    inputBasis: INPUT_BASIS,
    credit: FR_CREDIT,
    reportUrl: "https://example.test/jrc/fr-2026.pdf",
    policyPeriodLabel: "Calendar year 2022",
    periodsLabel:
      "System year 2022–2025 (one row per tax-benefit system year) · " +
      "Input period EU-SILC 2024 (FR_2024_c1), income reference year 2023",
    systemYearsLabel: "2022–2025 (one row per tax-benefit system year)",
    inputPeriodLabel: "EU-SILC 2024 (FR_2024_c1), income reference year 2023",
    systemYearLabel: "System year 2022",
    showsUncertainty: false,
    gapTileTitle: "Absolute relative gap",
    gapTags: [
      {
        key: "unsourced_external",
        label: "Unsourced external figure",
        description: "The report names no source for its external figure.",
      },
    ],
    tagEvidence: [
      { label: "Report PDF page (Source and Comments cells)", value: "174" },
      { label: "Report Source cell", value: "Blank in the report" },
      { label: "Report Comments cell", value: "Blank in the report" },
    ],
    // A false flag says the report does not state it, never that it is not so.
    externalFlagFields: [
      { label: "Report states the external figure is survey-based", value: "Not stated" },
      {
        label: "Report states the external figure covers more than private households",
        value: "Not stated",
      },
    ],
  });
});

test("a figure whose report does not state its system year's input says so", () => {
  // The French report runs its 2022 system on its 2023 dataset and prints no
  // income reference period for it; the bundle writes each figure's own
  // system year's SILC income year.
  const source: SourceSummary = {
    ...jrc,
    presentation: {
      ...jrc.presentation,
      silc_income_year: "not stated in the report (2022 system); 2023 (2023–2025 systems)",
    },
  };
  const notStated: CrossDatasetFact = {
    ...jrcFact,
    sources: {
      euromod_fr2026_jrc_silc: { ...jrcCell, silc_income_year: "not stated in the report" },
    },
  };
  const cell = buildFactRowView(notStated, [source]).sourceCells.euromod_fr2026_jrc_silc;
  expect(cell).toMatchObject({
    systemYear: "2022",
    silcIncomeYear: "not stated in the report",
    silcIncomeYearLabel: "SILC income year not stated in the report",
    figureYearsLine: "System year 2022 · SILC income year not stated in the report",
  });
  expect(cell.ariaLabel).toContain("System year 2022 · SILC income year not stated in the report");
  // A 2023 figure of the same source states its own year.
  const later: CrossDatasetFact = {
    ...jrcFact,
    observed_period: "calendar_year:2023",
    sources: {
      euromod_fr2026_jrc_silc: {
        ...jrcCell,
        policy_period: "calendar_year:2023",
        benchmark_period: "calendar_year:2023",
        silc_income_year: "2023",
      },
    },
  };
  expect(buildFactRowView(later, [source]).sourceCells.euromod_fr2026_jrc_silc.figureYearsLine).toBe(
    "System year 2023 · SILC income year 2023",
  );
});

test("an input-carried report total is never marked simulated", () => {
  const carried: CrossDatasetFact = {
    ...jrcFact,
    sources: {
      euromod_fr2026_jrc_silc: {
        ...jrcCell,
        status: "evaluable_direct",
        estimate_basis: "input_carried",
        estimate_source: { ...jrcCell.estimate_source, simulated: "N" },
        gap_tags: [],
      },
    },
  };
  const row = buildFactRowView(carried, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
  expect(row).toMatchObject({
    statusLabel: INPUT_CARRIED_LABEL,
    inputCarried: true,
    // The mandated sentence stays, and the qualifier follows it in the cell.
    inputBasisLine: INPUT_BASIS,
    inputCarriedNote: INPUT_CARRIED_NOTE,
    gapLabel: NO_GAP_TYPE_STATED,
  });
  expect(INPUT_CARRIED_NOTE).toBe("Carried from the uprated input, not simulated (report flag N).");
  expect(row.ariaLabel).toContain(INPUT_CARRIED_LABEL);
  expect(row.ariaLabel).toContain(INPUT_BASIS + "; " + INPUT_CARRIED_NOTE);
  // "simulated", in any case, appears only in the mandated sentence or as
  // "not simulated".
  expect(simulatedResidue(row.ariaLabel)).not.toMatch(/simulated/i);
  for (const line of [row.statusLabel, row.inputCarriedNote ?? "", row.gapLabel ?? ""]) {
    expect(simulatedResidue(line)).not.toMatch(/simulated/i);
  }
  const detail = buildFactDetailView(carried, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
  expect(detail.estimateBasisLabel).toBe(INPUT_CARRIED_LABEL);
  expect(detail.estimateSource?.simulatedLabel).toBe("No");
  expect(detail.inputCarriedNote).toBe(INPUT_CARRIED_NOTE);

  // The column header says so whenever the page holds a carried figure.
  const simulatedRow = buildFactRowView(jrcFact, [jrc]);
  const carriedRow = buildFactRowView(carried, [jrc]);
  expect(factColumnHeader(jrc, [simulatedRow, carriedRow])).toEqual({
    notes: [
      INPUT_BASIS,
      "System year 2022–2025 (one row per tax-benefit system year) · " +
        "Input period EU-SILC 2024 (FR_2024_c1), income reference year 2023",
      INPUT_CARRIED_COLUMN_NOTE,
    ],
    credit: FR_CREDIT,
    reportUrl: "https://example.test/jrc/fr-2026.pdf",
  });
  expect(factColumnHeader(jrc, [simulatedRow]).notes).not.toContain(INPUT_CARRIED_COLUMN_NOTE);
  expect(simulatedRow.sourceCells.euromod_fr2026_jrc_silc.inputCarriedNote).toBeUndefined();

  // A Microcosm figure carried from its own input is not a report row: it
  // gets the status label but no report-flag note.
  const microcosmCarried = buildFactRowView(
    {
      ...fact,
      sources: {
        ...fact.sources,
        microcosm: { ...fact.sources.microcosm, estimate_basis: "input_carried" },
      },
    },
    [sources[0], jrc],
  ).sourceCells.microcosm;
  expect(microcosmCarried).toMatchObject({
    statusLabel: INPUT_CARRIED_LABEL,
    inputCarriedNote: undefined,
    inputBasisLine: undefined,
    creditLine: undefined,
  });
});

test("the report's external-figure flags show only when the bundle sets them", () => {
  const flagged: CrossDatasetFact = {
    ...jrcFact,
    sources: {
      euromod_fr2026_jrc_silc: {
        ...jrcCell,
        gap_tags: ["definitional", "coverage"],
        tag_evidence: { pdf_page: 174, source: "NSSO", comments: "Includes institutions." },
        external_survey_based_stated: true,
        external_scope_beyond_private_households_stated: true,
      },
    },
  };
  const row = buildFactRowView(flagged, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
  expect(row.gapLabel).toBe("Gap tags: Definitional, Coverage");
  expect(row.externalFlags).toEqual([
    "The report states its external figure is survey-based",
    "The report states its external figure covers more than private households",
  ]);
  const detail = buildFactDetailView(flagged, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
  expect(detail.tagEvidence).toEqual([
    { label: "Report PDF page (Source and Comments cells)", value: "174" },
    { label: "Report Source cell", value: "NSSO" },
    { label: "Report Comments cell", value: "Includes institutions." },
  ]);
  expect(detail.externalFlagFields).toEqual([
    { label: "Report states the external figure is survey-based", value: "Yes" },
    {
      label: "Report states the external figure covers more than private households",
      value: "Yes",
    },
  ]);
  // The flags' pre-rename names are not read.
  const oldNames = {
    ...jrcFact,
    sources: {
      euromod_fr2026_jrc_silc: {
        ...jrcCell,
        external_survey_based_stated: undefined,
        external_scope_beyond_private_households_stated: undefined,
        external_survey_based: true,
        external_scope_beyond_private_households: true,
      },
    },
  } as unknown as CrossDatasetFact;
  expect(buildFactRowView(oldNames, [jrc]).sourceCells.euromod_fr2026_jrc_silc.externalFlags).toEqual(
    [],
  );
  expect(
    buildFactDetailView(oldNames, [jrc]).sourceCells.euromod_fr2026_jrc_silc.externalFlagFields,
  ).toEqual([]);
});

test("the tagger's reading of the report text shows under the report's cells", () => {
  const noted: CrossDatasetFact = {
    ...jrcFact,
    sources: {
      euromod_fr2026_jrc_silc: {
        ...jrcCell,
        gap_tags: [],
        tag_evidence: {
          pdf_page: 171,
          source: "Revenue",
          comments: "For number of self-employed PRSI taxpayers, we count all those paying Class S.",
          note: "The comment is about payer numbers, not amounts.",
        },
      },
    },
  };
  const detail = buildFactDetailView(noted, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
  expect(detail.gapLabel).toBe(NO_GAP_TYPE_STATED);
  expect(detail.gapTags).toEqual([]);
  expect(detail.tagEvidence.at(-1)).toEqual({
    label: "Our reading of the report's cells",
    value: "The comment is about payer numbers, not amounts.",
  });
  // Without a note, no reading line.
  expect(
    buildFactDetailView(jrcFact, [jrc]).sourceCells.euromod_fr2026_jrc_silc.tagEvidence.map(
      (field) => field.label,
    ),
  ).toEqual(["Report PDF page (Source and Comments cells)", "Report Source cell", "Report Comments cell"]);
});

test("gap tags keep the bundle's order, each once, and only the three tags", () => {
  expect(gapTagViews(undefined)).toEqual([]);
  expect(gapTagViews("coverage")).toEqual([]);
  const views = gapTagViews(["coverage", "coverage", "definitional", "unsourced_external"]);
  expect(views.map((view) => view.key)).toEqual(["coverage", "definitional", "unsourced_external"]);
  expect(views.map((view) => view.label)).toEqual([
    "Coverage",
    "Definitional",
    "Unsourced external figure",
  ]);
  expect(gapTagLabel([])).toBeUndefined();
  // An empty list says the report states no gap type; no list, no comparison.
  expect(NO_GAP_TYPE_STATED).toBe("The report states no gap type");
  expect(cellGapLabel([])).toBe(NO_GAP_TYPE_STATED);
  expect(cellGapLabel(undefined)).toBeUndefined();
  expect(cellGapLabel(["coverage"])).toBe("Gap tag: Coverage");
});

test("a tag list with anything but the three tags shows nothing, never “no gap type”", () => {
  const unknownLists: unknown[] = [
    ["unclassified"],
    ["new_tag"],
    [7],
    [""],
    [null],
    [" coverage"],
    ["Coverage"],
    ["coverage", "unclassified"],
    ["definitional", 7, "unsourced_external"],
  ];
  for (const tags of unknownLists) {
    // The list is not read at all, so no tag is shown and no stated type.
    expect(gapTagViews(tags)).toEqual([]);
    expect(cellGapLabel(tags)).toBeUndefined();
    const fact: CrossDatasetFact = {
      ...jrcFact,
      sources: {
        euromod_fr2026_jrc_silc: {
          ...jrcCell,
          gap_tags: tags as string[],
          tag_evidence: {
            pdf_page: 174,
            source: "-",
            comments: "",
            prose: { pdf_page: 107, text: "A sentence of the report." },
          },
        },
      },
    };
    const row = buildFactRowView(fact, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
    expect(row.gapLabel).toBeUndefined();
    expect(row.ariaLabel).not.toContain(NO_GAP_TYPE_STATED);
    expect(row.ariaLabel).not.toContain("Gap tag");
    const detail = buildFactDetailView(fact, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
    expect(detail.gapLabel).toBeUndefined();
    expect(detail.gapTags).toEqual([]);
    // The report text behind the tags shows only beside a readable list.
    expect(detail.tagEvidence).toEqual([]);
    expect(detail.reportStatement).toBeUndefined();
  }
  fc.assert(
    fc.property(
      fc.array(fc.constantFrom("definitional", "coverage", "unsourced_external"), { maxLength: 4 }),
      fc.anything().filter(
        (value) =>
          !(typeof value === "string" && ["definitional", "coverage", "unsourced_external"].includes(value)),
      ),
      fc.nat(4),
      (known, unknown, position) => {
        const tags: unknown[] = [...known];
        tags.splice(Math.min(position, tags.length), 0, unknown);
        expect(cellGapLabel(tags)).toBeUndefined();
        expect(gapTagViews(tags)).toEqual([]);
        // Without the unknown entry the same list reads as recorded.
        expect(cellGapLabel(known)).toBe(gapTagLabel(gapTagViews(known)) ?? NO_GAP_TYPE_STATED);
      },
    ),
    { numRuns: 300 },
  );
});

test("a tag the report states in its prose shows as the report's own words", () => {
  const sentence =
    "Therefore, the validation is carried out using the amounts and beneficiaries of regular income support only.";
  const prose: CrossDatasetFact = {
    ...jrcFact,
    sources: {
      euromod_fr2026_jrc_silc: {
        ...jrcCell,
        gap_tags: ["definitional"],
        tag_evidence: {
          pdf_page: 149,
          source: "NBB (amounts)/POD MI (recipients)",
          comments: "<2018 = 2018; >2022 = 2022",
          note: "The comment is a rule for carrying values across years, not a scope.",
          prose: { pdf_page: 107, text: sentence },
        },
      },
    },
  };
  const row = buildFactRowView(prose, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
  expect(row.gapLabel).toBe("Gap tag: Definitional");
  const detail = buildFactDetailView(prose, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
  // Worded as the report's statement, with its PDF page, not as our reading.
  expect(detail.reportStatement).toBe("The report states: “" + sentence + "” (PDF page 107)");
  expect(reportStatementLine(prose.sources.euromod_fr2026_jrc_silc.tag_evidence)).toBe(
    detail.reportStatement,
  );
  // The tag's description says it may rest on the report's text, not only
  // on its cells (here the cells state no scope).
  expect(detail.gapTags).toEqual([
    {
      key: "definitional",
      label: "Definitional",
      description:
        "The report names what its external figure counts, in its Source or Comments cell or in its text.",
    },
  ]);
  // The cells and the tagger's reading stay beside it, under their own labels.
  expect(detail.tagEvidence).toEqual([
    { label: "Report PDF page (Source and Comments cells)", value: "149" },
    { label: "Report Source cell", value: "NBB (amounts)/POD MI (recipients)" },
    { label: "Report Comments cell", value: "<2018 = 2018; >2022 = 2022" },
    {
      label: "Our reading of the report's cells",
      value: "The comment is a rule for carrying values across years, not a scope.",
    },
  ]);
  expect(detail.tagEvidence.some((field) => field.value.includes(sentence))).toBe(false);
  // No prose, or prose without its page or words, shows no statement.
  expect(
    buildFactDetailView(jrcFact, [jrc]).sourceCells.euromod_fr2026_jrc_silc.reportStatement,
  ).toBeUndefined();
  for (const bad of [
    { pdf_page: 107 },
    { text: sentence },
    { pdf_page: 0, text: sentence },
    { pdf_page: "107", text: sentence },
    { pdf_page: 107, text: "  " },
    "prose",
  ]) {
    expect(reportStatementLine({ pdf_page: 149, source: "", comments: "", prose: bad })).toBeUndefined();
  }
  expect(reportStatementLine(undefined)).toBeUndefined();
});

test("a prose statement shows only beside a tag that rests on it", () => {
  const sentence = "A sentence of the report's prose.";
  const withTags = (tags: string[], source: string): CrossDatasetFact => ({
    ...jrcFact,
    sources: {
      euromod_fr2026_jrc_silc: {
        ...jrcCell,
        gap_tags: tags,
        tag_evidence: { pdf_page: 149, source, comments: "-", prose: { pdf_page: 108, text: sentence } },
      },
    },
  });
  // An empty list reads "The report states no gap type"; a statement beside
  // it would contradict it, so none shows. unsourced_external rests on the
  // blank Source cell, not on prose.
  for (const [tags, source] of [
    [[], "RVA"],
    [["unsourced_external"], "-"],
  ] as const) {
    const detail = buildFactDetailView(withTags([...tags], source), [jrc]).sourceCells
      .euromod_fr2026_jrc_silc;
    expect(detail.reportStatement).toBeUndefined();
    expect(detail.gapLabel).toBe(tags.length ? "Gap tag: Unsourced external figure" : NO_GAP_TYPE_STATED);
  }
  // With a definitional or coverage tag the statement shows.
  for (const tags of [["coverage"], ["definitional", "unsourced_external"]]) {
    expect(
      buildFactDetailView(withTags(tags, "RVA"), [jrc]).sourceCells.euromod_fr2026_jrc_silc.reportStatement,
    ).toBe("The report states: “" + sentence + "” (PDF page 108)");
  }
});

test("a Microcosm source beside reported totals keeps its percentage, worded as a gap", () => {
  const row = buildFactRowView({ ...fact, sources: { ...fact.sources, ...jrcFact.sources } }, [
    sources[0],
    jrc,
  ]);
  expect(row.sourceCells.microcosm).toMatchObject({
    errorLabel: "2.9% gap",
    figureByFigure: false,
    benchmarkLine: undefined,
    gapLabel: undefined,
  });
  expect(row.sourceCells.microcosm.ariaLabel).toBe(
    "Microcosm + PolicyEngine-US: Evaluable, projected; estimate $1.08B; 2.9% gap",
  );
  const detail = buildFactDetailView(fact, [sources[0], jrc]);
  expect(detail.sourceCells.microcosm).toMatchObject({
    gapTileTitle: "Absolute relative gap",
    showsUncertainty: true,
    gapTags: [],
  });
  // A view that shows one source takes the page's wording from the caller.
  expect(
    buildFactRowView(fact, [sources[0]], undefined, { neutralWording: true }).sourceCells
      .microcosm.errorLabel,
  ).toBe("2.9% gap");
});

test("beside reported totals, a source lists sampling uncertainty only when it has one", () => {
  const withoutUncertainty: CrossDatasetFact = {
    ...fact,
    sources: {
      ...jrcFact.sources,
      microcosm: {
        ...fact.sources.microcosm,
        standard_error: undefined,
        margin_of_error_90: undefined,
      },
    },
  };
  expect(
    buildFactDetailView(withoutUncertainty, [sources[0], jrc]).sourceCells.microcosm
      .showsUncertainty,
  ).toBe(false);
  expect(
    buildFactDetailView(fact, [sources[0], jrc]).sourceCells.microcosm.showsUncertainty,
  ).toBe(true);
  // A US page keeps its uncertainty rows, "Not available" included.
  expect(
    buildFactDetailView(withoutUncertainty, sources).sourceCells.microcosm.showsUncertainty,
  ).toBe(true);
  // A source with no presentation shows no survey-input years on its figures.
  expect(buildFactRowView(fact, [sources[0], jrc]).sourceCells.microcosm).toMatchObject({
    silcIncomeYearLabel: undefined,
    figureYearsLine: undefined,
  });
});

test("a US page keeps its wording and shows no report fields", () => {
  const row = buildFactRowView(fact, sources);
  expect(row.sourceCells.microcosm).toMatchObject({
    figureByFigure: false,
    systemYearLabel: undefined,
    benchmarkLine: undefined,
    gapLabel: undefined,
    externalFlags: [],
  });
  const detail = buildFactDetailView(fact, sources);
  expect(detail).toMatchObject({
    neutralWording: false,
    benchmarkNotePrefix: "The score uses",
    uncertaintyNote: "The score still uses the point estimate above.",
    acknowledgements: [],
  });
  expect(detail.sourceCells.microcosm).toMatchObject({
    gapTileTitle: "Absolute relative error",
    showsUncertainty: true,
    credit: undefined,
    periodsLabel: undefined,
    gapTags: [],
    tagEvidence: [],
    externalFlagFields: [],
  });
});

test("the Sort option keeps its API value and reads as a gap on a neutral page", () => {
  expect(factSortOptions(false)).toEqual([
    ["fact_key", "Fact ID"],
    ["label", "Fact label"],
    ["error_desc", "Largest error"],
  ]);
  expect(factSortOptions(true)[2]).toEqual(["error_desc", "Largest gap"]);
});

test("property: every report figure carries its input basis, years and credit, never a percentage", () => {
  fc.assert(
    fc.property(
      fc.option(fc.subarray(["definitional", "coverage", "unsourced_external"]), {
        nil: undefined,
      }),
      fc.integer({ min: 1, max: 10 ** 12 }),
      fc.double({ min: 0, max: 2, noNaN: true }),
      fc.boolean(),
      fc.boolean(),
      fc.integer({ min: 2022, max: 2025 }),
      fc.constantFrom("2023", "2022 or 2023"),
      (tags, estimate, gap, carried, surveyBased, year, silcYear) => {
        const generated: CrossDatasetFact = {
          ...jrcFact,
          sources: {
            euromod_fr2026_jrc_silc: {
              ...jrcCell,
              // The figure's own SILC income year wins over its source's.
              silc_income_year: silcYear,
              policy_period: `calendar_year:${year}`,
              benchmark_period: `calendar_year:${year}`,
              estimate: String(estimate),
              absolute_relative_error: String(gap),
              estimate_basis: carried ? "input_carried" : "engine_simulated",
              gap_tags: tags,
              external_survey_based_stated: surveyBased,
            },
          },
        };
        const row = buildFactRowView(generated, [jrc]).sourceCells.euromod_fr2026_jrc_silc;
        expect(row.errorLabel).toBe("");
        expect(row.gapLabel).toBe(
          tags == null ? undefined : tags.length ? gapTagLabel(gapTagViews(tags)) : NO_GAP_TYPE_STATED,
        );
        expect(row.inputBasisLine).toBe(INPUT_BASIS);
        expect(row.systemYearLabel).toBe(`System year ${year}`);
        expect(row.silcIncomeYearLabel).toBe(`SILC income year ${silcYear}`);
        expect(row.figureYearsLine).toBe(`System year ${year} · SILC income year ${silcYear}`);
        expect(row.creditLine).toBe(FR_SHORT_CREDIT);
        expect(row.ariaLabel).toContain(INPUT_BASIS);
        expect(row.ariaLabel).toContain(FR_SHORT_CREDIT);
        expect(row.ariaLabel).toContain(`System year ${year} · SILC income year ${silcYear}`);
        expect(row.inputCarried).toBe(carried);
        expect(row.statusLabel === INPUT_CARRIED_LABEL).toBe(carried);
        expect(row.inputCarriedNote === INPUT_CARRIED_NOTE).toBe(carried);
        if (carried) expect(simulatedResidue(row.ariaLabel)).not.toMatch(/simulated/i);
        expect(row.externalFlags.length > 0).toBe(surveyBased);
        const detail = buildFactDetailView(generated, [jrc]);
        const cell = detail.sourceCells.euromod_fr2026_jrc_silc;
        const strings = [
          row.statusLabel,
          row.estimateLabel,
          row.ariaLabel,
          row.benchmarkLine ?? "",
          row.gapLabel ?? "",
          row.inputCarriedNote ?? "",
          row.creditLine ?? "",
          ...row.externalFlags,
          detail.benchmarkNotePrefix,
          detail.uncertaintyNote,
          cell.gapTileTitle,
          cell.estimateBasisLabel,
          ...cell.gapTags.flatMap((tag) => [tag.label, tag.description ?? ""]),
          ...cell.tagEvidence.map((field) => field.label),
          ...cell.externalFlagFields.flatMap((field) => [field.label, field.value]),
        ];
        for (const text of strings) {
          expect(text).not.toMatch(BANNED_WORDING);
          expect(text).not.toMatch(/unclassified|not recorded/i);
        }
      },
    ),
    { numRuns: 300 },
  );
});

// The published Belgian run's EUROMOD source, as its bundle on the public
// dataset gives it: no presentation, and four native cells for tax-benefit
// system 2023, each labelled engine_simulated, with no gap tags. The API
// serves them resolved (resolve.ts), and the views read what it serves.
const beSummary = beSummaryJson as unknown as CrossDatasetSummary;
const publishedBeSummary: CrossDatasetSummary = { ...beSummary, run_id: PUBLISHED_BELGIUM_RUN_ID };
const BE_2025_REPORT =
  "https://euromod-web.jrc.ec.europa.eu/sites/default/files/2025-02/Y15_CR_BE_final.pdf";

function legacyFact(
  factKey: string,
  metric: string,
  estimate: string,
  benchmark: string,
  error: string,
  mapping: string,
): CrossDatasetFact {
  return {
    ...fact,
    fact_key: factKey,
    label: `Belgium 2023 EUROMOD external macrovalidation amount (${metric})`,
    ledger_source: "jrc_euromod_be",
    measure: "euromod_be.external_macrovalidation_amount",
    unit: "eur",
    observed_period: "calendar_year:2023",
    observed_value: benchmark,
    geography_id: "BE",
    entity: "government",
    sources: {
      euromod_be2025_jrc_silc: {
        status: "evaluable_via_model",
        execution_method: "precomputed",
        mapping_id: `precomputed-checkpoint:${mapping}`,
        mapping_quality: "exact",
        period_treatment: "native",
        calibration_exposure: "related_calibration_family",
        score_eligible: true,
        population_period: "calendar_year:2026",
        dataset_version: "eu_silc_be (JRC input, not held)",
        model_version: "EUROMOD BE_2025 (JRC baseline)",
        estimate,
        estimate_basis: "engine_simulated",
        benchmark_value: benchmark,
        benchmark_period: "calendar_year:2023",
        benchmark_basis: "chronicle_observed",
        absolute_relative_error: error,
      },
    },
  };
}

const LEGACY_FACTS = [
  legacyFact(
    "ledger.aggregate_fact.v2:e35b8d71102bd58be984a589",
    "national income tax",
    "77531000000.0",
    "69325000000",
    "0.1183699963937973314100252434",
    "jrc_national_income_tax_amount",
  ),
  legacyFact(
    "ledger.aggregate_fact.v2:7aca74cb9682a09df9fbcb9c",
    "employee social insurance contributions",
    "28861000000.0",
    "23715000000",
    "0.2169934640522875816993464052",
    "jrc_employee_sics_amount",
  ),
  legacyFact(
    "ledger.aggregate_fact.v2:d6604366320f01b3dd7b64c4",
    "child benefits",
    "7454000000.0",
    "8191000000",
    "0.08997680380905872298864607496",
    "jrc_child_benefit_amount",
  ),
  legacyFact(
    "ledger.aggregate_fact.v2:efa9548b7a6b3f75a328d879",
    "unemployment benefits",
    "11706000000.0",
    "6391000000",
    "0.8316382412767954936629635425",
    "jrc_unemployment_amount",
  ),
];

test("the published Belgian EUROMOD source's figures carry the report's labels and gap line", () => {
  const served = resolveSummary(publishedBeSummary);
  const sourcesServed = served.sources;
  const source = sourcesServed[0];
  expect(source.source_id).toBe("euromod_be2025_jrc_silc");
  expect(beSummary.sources[0].presentation).toBeUndefined();
  const rows = resolveFactRows(LEGACY_FACTS, publishedBeSummary);
  const [tax, sics, child, unemployment] = rows.map(
    (row) => buildFactRowView(row, sourcesServed).sourceCells.euromod_be2025_jrc_silc,
  );

  // Every figure names its input basis, its two years, its credit and the
  // report, and reads as compared on its own.
  for (const row of [tax, sics, child, unemployment]) {
    expect(row).toMatchObject({
      figureByFigure: true,
      errorLabel: "",
      inputBasisLine: INPUT_BASIS,
      systemYearLabel: "System year 2023",
      silcIncomeYearLabel: "SILC income year 2021",
      figureYearsLine: "System year 2023 · SILC income year 2021",
      creditLine: "JRC and the Belgian EUROMOD national team, CC BY 4.0",
      reportUrl: BE_2025_REPORT,
      // The report's cells name a source and leave Comments blank.
      gapLabel: NO_GAP_TYPE_STATED,
    });
    expect(row.ariaLabel).toContain(INPUT_BASIS);
    expect(row.ariaLabel).toContain("System year 2023 · SILC income year 2021");
    expect(row.ariaLabel).toContain(NO_GAP_TYPE_STATED);
    expect(row.ariaLabel).toContain("JRC and the Belgian EUROMOD national team, CC BY 4.0");
  }
  expect(child.benchmarkLine).toContain("€8.19B");
  // The overview's explainer, on for this page, describes the gap line each
  // figure now shows.
  expect(overviewCopy(sourcesServed, "BE").explainerLead).toContain(
    "reads “The report states no gap type”",
  );

  // The report flags unemployment benefits (bun) Simulated = N: carried from
  // the input, not simulated, though the bundle's cell says engine_simulated.
  expect(unemployment).toMatchObject({
    statusLabel: INPUT_CARRIED_LABEL,
    inputCarried: true,
    inputCarriedNote: INPUT_CARRIED_NOTE,
  });
  for (const row of [tax, sics, child]) {
    expect(row).toMatchObject({ inputCarried: false, inputCarriedNote: undefined });
  }

  const details = rows.map(
    (row) => buildFactDetailView(row, sourcesServed).sourceCells.euromod_be2025_jrc_silc,
  );
  const expected = [
    ["A3.4", 1, "tin_s", 120, "77,531", "Yes", 118, "NBB"],
    ["A3.4", 4, "tscee_s", 120, "28,861", "Yes", 118, "NBB"],
    ["A3.6", 14, "bch_s", 127, "7,454", "Yes", 124, "NBB"],
    ["A3.6", 20, "bun", 127, "11,706", "No", 125, "RVA"],
  ] as const;
  details.forEach((detail, index) => {
    const [table, row, variable, valuePage, printed, simulated, sourcePage, sourceCell] =
      expected[index];
    expect(detail).toMatchObject({
      inputBasis: INPUT_BASIS,
      systemYearsLabel: "2023",
      inputPeriodLabel: "EU-SILC 2022 (BE_2022_c1), income reference year 2021",
      systemYear: "2023",
      silcIncomeYear: "2021",
      policyPeriodLabel: "Calendar year 2023",
      showsUncertainty: false,
      gapLabel: NO_GAP_TYPE_STATED,
      gapTags: [],
      tagEvidence: [
        { label: "Report PDF page (Source and Comments cells)", value: String(sourcePage) },
        { label: "Report Source cell", value: sourceCell },
        { label: "Report Comments cell", value: "Blank in the report" },
      ],
      reportStatement: undefined,
      externalFlagFields: [
        { label: "Report states the external figure is survey-based", value: "Not stated" },
        {
          label: "Report states the external figure covers more than private households",
          value: "Not stated",
        },
      ],
      estimateSource: {
        text:
          `Report table ${table}, row ${row} (${variable}), PDF page ${valuePage}, ` +
          `printed ${printed} (million national currency per year)`,
        href: BE_2025_REPORT,
        simulatedLabel: simulated,
      },
    });
    expect(detail.credit).toContain("EUROMOD Country Report – Belgium 2021–2024");
  });
  expect(details[3].estimateBasisLabel).toBe(INPUT_CARRIED_LABEL);
  expect(details[2].estimateBasisLabel).toBe("Engine simulated");

  // A fact the dashboard records no figure for keeps its cell as published,
  // with the source's labels (its native benchmark period gives the system
  // year) and no gap line.
  const unrecorded = { ...LEGACY_FACTS[2], fact_key: "ledger.aggregate_fact.v2:other" };
  const [unrecordedServed] = resolveFactRows([unrecorded], publishedBeSummary);
  expect(unrecordedServed).toEqual(unrecorded);
  expect(
    buildFactRowView(unrecordedServed, sourcesServed).sourceCells.euromod_be2025_jrc_silc,
  ).toMatchObject({
    inputBasisLine: INPUT_BASIS,
    figureYearsLine: "System year 2023 · SILC income year 2021",
    gapLabel: undefined,
  });
});

test("another run's Belgian EUROMOD source gets no dashboard labels or report record", () => {
  // The fixture is a Belgium-shaped bundle under an unpublished run ID.
  expect(beSummary.run_id).not.toBe(PUBLISHED_BELGIUM_RUN_ID);
  for (const runId of [beSummary.run_id, "evaluation-0000000000000000000000", ""]) {
    const summary: CrossDatasetSummary = { ...beSummary, run_id: runId };
    expect(resolveSummary(summary)).toEqual(summary);
    expect(resolveFactRows(LEGACY_FACTS, summary)).toEqual(LEGACY_FACTS);
    const served = resolveSummary(summary).sources;
    const row = buildFactRowView(LEGACY_FACTS[3], served).sourceCells.euromod_be2025_jrc_silc;
    expect(row).toMatchObject({
      inputBasisLine: undefined,
      systemYearLabel: undefined,
      silcIncomeYearLabel: undefined,
      figureYearsLine: undefined,
      gapLabel: undefined,
      creditLine: undefined,
      reportUrl: undefined,
      inputCarried: false,
    });
  }
  // In the published run, the same cells under another source ID get none.
  const renamed: CrossDatasetSummary = {
    ...publishedBeSummary,
    sources: publishedBeSummary.sources.map((source) =>
      source.source_id === "euromod_be2025_jrc_silc"
        ? { ...source, source_id: "euromod_be2026_jrc_silc" }
        : source,
    ),
  };
  const renamedFacts = LEGACY_FACTS.map((row) => ({
    ...row,
    sources: { euromod_be2026_jrc_silc: row.sources.euromod_be2025_jrc_silc },
  }));
  expect(resolveSummary(renamed)).toEqual(renamed);
  expect(resolveFactRows(renamedFacts, renamed)).toEqual(renamedFacts);
});
