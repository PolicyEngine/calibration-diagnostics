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
} from "./fact-presentation";
import { SILC_INCOME_YEAR_NOT_RECORDED } from "./presentation";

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
    inputPeriodLine: SILC_INCOME_YEAR_NOT_RECORDED,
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
  // The bundle writes the row's system year, input basis and credit on each
  // figure.
  policy_period: "calendar_year:2022",
  input_basis: INPUT_BASIS,
  credit: FR_CREDIT,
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
    systemYearLabel: "System year 2022",
    inputPeriodLine: "Input period EU-SILC 2024 (FR_2024_c1), income reference year 2023",
    benchmarkLine: "Compared with Eurostat €32.77B",
    gapLabel: "Gap tag: Unsourced external figure",
    externalFlags: [],
    creditLine: FR_SHORT_CREDIT,
    reportUrl: "https://example.test/jrc/fr-2026.pdf",
    inputCarried: false,
  });
  // Each figure carries its input basis, system year, survey input and credit.
  expect(cell.ariaLabel).toBe(
    "EUROMOD J2.0+ on EU-SILC (JRC country report 2026): Evaluable, via model; " +
      "estimate €33.61B; " +
      INPUT_BASIS +
      "; System year 2022; " +
      "Input period EU-SILC 2024 (FR_2024_c1), income reference year 2023; " +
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
      { label: "Report PDF page", value: "174" },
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
    { label: "Report PDF page", value: "174" },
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
    label: "Our reading of the report text",
    value: "The comment is about payer numbers, not amounts.",
  });
  // Without a note, no reading line.
  expect(
    buildFactDetailView(jrcFact, [jrc]).sourceCells.euromod_fr2026_jrc_silc.tagEvidence.map(
      (field) => field.label,
    ),
  ).toEqual(["Report PDF page", "Report Source cell", "Report Comments cell"]);
});

test("gap tags keep the bundle's order, each once, and only the three tags", () => {
  expect(gapTagViews(undefined)).toEqual([]);
  expect(gapTagViews("coverage")).toEqual([]);
  const views = gapTagViews([
    "coverage",
    "coverage",
    7,
    "",
    "definitional",
    "new_tag",
    "unclassified",
    "unsourced_external",
  ]);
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
  // A value outside the three never shows, so it reads as no stated type.
  expect(cellGapLabel(["unclassified"])).toBe(NO_GAP_TYPE_STATED);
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
  // A source with no presentation shows no survey-input line on its figures.
  expect(
    buildFactRowView(fact, [sources[0], jrc]).sourceCells.microcosm.inputPeriodLine,
  ).toBeUndefined();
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
      (tags, estimate, gap, carried, surveyBased, year) => {
        const generated: CrossDatasetFact = {
          ...jrcFact,
          sources: {
            euromod_fr2026_jrc_silc: {
              ...jrcCell,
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
        expect(row.inputPeriodLine).toBe(
          "Input period EU-SILC 2024 (FR_2024_c1), income reference year 2023",
        );
        expect(row.creditLine).toBe(FR_SHORT_CREDIT);
        expect(row.ariaLabel).toContain(INPUT_BASIS);
        expect(row.ariaLabel).toContain(FR_SHORT_CREDIT);
        expect(row.ariaLabel).toContain(`System year ${year}`);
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

// The published Belgium run's EUROMOD source: no presentation in its bundle,
// four native cells for tax-benefit system 2023, no estimate basis and no
// gap tags.
const beSources = (beSummaryJson as unknown as CrossDatasetSummary).sources;
const legacyFact: CrossDatasetFact = {
  ...fact,
  fact_key: "be-child-benefit-2023",
  label: "Belgium 2023 child benefit expenditure",
  ledger_source: "eurostat",
  unit: "eur",
  observed_period: "calendar_year:2023",
  observed_value: "8000000000",
  sources: {
    euromod_be2025_jrc_silc: {
      status: "evaluable_via_model",
      execution_method: "precomputed",
      mapping_id: "precomputed-checkpoint:jrc_child_benefit_amount",
      mapping_quality: "exact",
      period_treatment: "native",
      calibration_exposure: "related_calibration_family",
      population_period: "calendar_year:2025",
      estimate: "7900000000",
      benchmark_value: "8000000000",
      benchmark_period: "calendar_year:2023",
      benchmark_basis: "chronicle_observed",
      absolute_relative_error: "0.0125",
    },
  },
};

test("the published Belgian EUROMOD source's figures carry the dashboard's labels", () => {
  const source = beSources[0];
  expect(source.source_id).toBe("euromod_be2025_jrc_silc");
  expect(source.presentation).toBeUndefined();
  const row = buildFactRowView(legacyFact, beSources).sourceCells.euromod_be2025_jrc_silc;
  expect(row).toMatchObject({
    figureByFigure: true,
    errorLabel: "",
    inputBasisLine: INPUT_BASIS,
    inputCarriedNote: undefined,
    systemYearLabel: "System year 2023",
    inputPeriodLine: SILC_INCOME_YEAR_NOT_RECORDED,
    benchmarkLine: "Compared with Eurostat €8.00B",
    // The published bundle records no comparison, so no gap line shows.
    gapLabel: undefined,
    creditLine: "JRC and the Belgian EUROMOD national team, CC BY 4.0",
    reportUrl:
      "https://euromod-web.jrc.ec.europa.eu/sites/default/files/2025-02/Y15_CR_BE_final.pdf",
  });
  expect(row.ariaLabel).toContain(INPUT_BASIS);
  expect(row.ariaLabel).toContain("JRC and the Belgian EUROMOD national team, CC BY 4.0");
  const detail = buildFactDetailView(legacyFact, beSources).sourceCells.euromod_be2025_jrc_silc;
  expect(detail).toMatchObject({
    inputBasis: INPUT_BASIS,
    systemYearsLabel: "2023",
    inputPeriodLabel: SILC_INCOME_YEAR_NOT_RECORDED,
    showsUncertainty: false,
  });
  expect(detail.credit).toContain("EUROMOD Country Report – Belgium 2021–2024");
  // The same cell under any other source ID without a presentation gets none
  // of these labels.
  const other = { ...source, source_id: "euromod_be2026_jrc_silc" };
  const otherRow = buildFactRowView(
    { ...legacyFact, sources: { euromod_be2026_jrc_silc: legacyFact.sources.euromod_be2025_jrc_silc } },
    [other],
  ).sourceCells.euromod_be2026_jrc_silc;
  expect(otherRow).toMatchObject({
    inputBasisLine: undefined,
    systemYearLabel: undefined,
    inputPeriodLine: undefined,
    creditLine: undefined,
    reportUrl: undefined,
  });
});
