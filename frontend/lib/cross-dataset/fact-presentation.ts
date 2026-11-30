import type {
  CrossDatasetFact,
  EstimateSource,
  FactSort,
  FactSourceCell,
  SourceSummary,
} from "./artifact";
import type { Country } from "@/components/layout/country-context";
import { DEFAULT_COUNTRY, isCountry } from "@policyengine/calibration-tree/countries";
import {
  httpsUrl,
  isReportedTotalsSource,
  presentableText,
  SILC_INCOME_YEAR_NOT_RECORDED,
  shortCredit,
  sourceAcknowledgements,
  sourceDisplayLabel,
  sourcePresentation,
  sourcePresentationLines,
  summaryMeasureWithheld,
  usesNeutralWording,
} from "./presentation";
import { sourceAuthorityLabel } from "@policyengine/calibration-tree/source-labels";

export interface FactCatalogParams {
  country: Country;
  source: string;
  status: string;
  chronicleSource: string;
  measure: string;
  period: string;
  geography: string;
  periodTreatment: string;
  calibrationExposure: string;
  search: string;
  page: number;
  pageSize: number;
  sort: FactSort;
}

export interface DisplayField {
  label: string;
  value: string;
}

export interface FactSourceRowView {
  statusLabel: string;
  estimateLabel: string;
  errorLabel: string;
  reasonLabel: string;
  ariaLabel: string;
  supported: boolean;
  // The source carried the estimate from its input data without simulating
  // it (estimate_basis "input_carried"); the status label then says so.
  inputCarried: boolean;
  // The source's summary measure is withheld (summaryMeasureWithheld), so its
  // figures are compared one by one: the cell shows no percentage and names
  // the Chronicle fact the figure is compared with.
  figureByFigure: boolean;
  // On each reproduced report total: its input basis, verbatim, and for a
  // figure carried from the input rather than simulated, INPUT_CARRIED_NOTE
  // right after it.
  inputBasisLine?: string;
  inputCarriedNote?: string;
  // The tax-benefit system year this figure describes ("2022"), and its label
  // ("System year 2022").
  systemYear?: string;
  systemYearLabel?: string;
  // The income year of the EU-SILC input behind a reproduced report total
  // ("2023", "2022 or 2023", or "not stated in the report"), from the figure's
  // own cell (the bundle writes it on each figure, for that figure's system
  // year), else its source's presentation; and its label
  // ("SILC income year 2023", or SILC_INCOME_YEAR_NOT_RECORDED when neither
  // names one).
  silcIncomeYear?: string;
  silcIncomeYearLabel?: string;
  // "System year 2022 · SILC income year 2023": the figure's two years, on
  // one line under it.
  figureYearsLine?: string;
  // "Compared with Eurostat €32.77B".
  benchmarkLine?: string;
  // "Gap tag: Coverage" or "Gap tags: Definitional, Coverage" for a figure
  // whose report cells state a gap type; NO_GAP_TYPE_STATED when they state
  // none; absent when the figure has no recorded comparison.
  gapLabel?: string;
  // Notes on the report's own external figure when its cells state that the
  // figure is survey-based or covers more than private households.
  externalFlags: string[];
  // "JRC and the French EUROMOD national team, CC BY 4.0", on each
  // reproduced report total.
  creditLine?: string;
  // The report a reproduced figure comes from, when its address is known.
  reportUrl?: string;
}

// One gap tag with its label and what it means.
export interface GapTagView {
  key: string;
  label: string;
  description?: string;
}

// The published table cell behind an estimate, as one line linked to the
// report when the bundle gives a web address.
export interface EstimateSourceView {
  text: string;
  href?: string;
  reportSha256?: string;
  simulatedLabel?: string;
}

export interface FactRowView {
  factKey: string;
  label: string;
  measure: string;
  chronicleSource: string;
  observedValue: string;
  observedPeriod: string;
  geography: string;
  detailHref: string;
  detailAriaLabel: string;
  sourceCells: Record<string, FactSourceRowView>;
}

export interface FactSourceDetailView extends FactSourceRowView {
  benchmarkLabel: string;
  benchmarkPeriodLabel: string;
  benchmarkBasisLabel: string;
  mappingLabel: string;
  executionLabel: string;
  periodTreatmentLabel: string;
  populationPeriodLabel: string;
  policyPeriodLabel: string;
  calibrationExposureLabel: string;
  requiredVariables: string[];
  alignment: DisplayField[];
  datasetVersion: string;
  modelVersion: string;
  standardErrorLabel: string;
  marginOfError90Label: string;
  estimateBasisLabel: string;
  estimateSource?: EstimateSourceView;
  // The source's own description of its inputs and results (bundle text).
  inputBasis?: string;
  sourceProvenance?: string;
  // The source's full credit and licence line, the report it names when its
  // address is known, and its periods line.
  credit?: string;
  reportUrl?: string;
  periodsLabel?: string;
  // The source's system years and input period, as the bundle words them.
  systemYearsLabel?: string;
  inputPeriodLabel?: string;
  gapTags: GapTagView[];
  // The report text behind the gap tags: PDF page, Source and Comments
  // cells, and the tagger's reading of them when recorded.
  tagEvidence: DisplayField[];
  // A sentence of the report's prose on which a tag rests, as the report's
  // own statement: "The report states: “…” (PDF page 107)".
  reportStatement?: string;
  // What the report's cells state about its external figure, "Yes" or "Not
  // stated", when recorded.
  externalFlagFields: DisplayField[];
  // Reproduced report totals carry no sampling uncertainty, so their detail
  // lists none; on a page a withheld source reaches, a source lists its
  // sampling uncertainty only when the bundle gives one.
  showsUncertainty: boolean;
  // The title of the tile that shows the fact-level percentage.
  gapTileTitle: string;
}

export interface FactDetailView {
  factKey: string;
  label: string;
  measure: string;
  observation: {
    valueLabel: string;
    periodLabel: string;
    sourceLabel: string;
    geographyLabel: string;
    entityLabel: string;
    unitLabel: string;
  };
  dimensions: DisplayField[];
  universe: DisplayField[];
  provenance: DisplayField[];
  sourceCells: Record<string, FactSourceDetailView>;
  // Whether the page words fact-level differences as gaps (usesNeutralWording).
  neutralWording: boolean;
  // "The comparison uses", before the aligned benchmark note.
  benchmarkNotePrefix: string;
  // The closing sentence of the sampling-uncertainty note.
  uncertaintyNote: string;
  // Each distinct source acknowledgement, shown once on the page.
  acknowledgements: string[];
}

// Options for the fact views. `neutralWording` defaults to whether any of the
// given sources has its summary measure withheld; pass the page's answer when
// the view shows only some of the page's sources.
export interface FactViewOptions {
  neutralWording?: boolean;
}

const DEFAULT_PARAMS: FactCatalogParams = {
  country: DEFAULT_COUNTRY,
  source: "",
  status: "",
  chronicleSource: "",
  measure: "",
  period: "",
  geography: "",
  periodTreatment: "",
  calibrationExposure: "",
  search: "",
  page: 1,
  pageSize: 100,
  sort: "fact_key",
};

const SORTS = new Set<FactSort>(["fact_key", "label", "error_desc"]);

// The catalog's Sort options. The `error_desc` value stays as the API names it
// (shared URLs carry it); a neutral page labels it by the gap it orders by.
export function factSortOptions(neutral: boolean): readonly (readonly [FactSort, string])[] {
  return [
    ["fact_key", "Fact ID"],
    ["label", "Fact label"],
    ["error_desc", neutral ? "Largest gap" : "Largest error"],
  ];
}

function boundedPositiveInteger(value: string | null, fallback: number, maximum: number): number {
  if (!value || !/^\d+$/.test(value)) return fallback;
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed > 0 && parsed <= maximum ? parsed : fallback;
}

export function parseFactCatalogParams(
  params: URLSearchParams,
  currentCountry?: Country,
): FactCatalogParams {
  const sortValue = params.get("sort") as FactSort | null;
  const countryValue = params.get("country");
  return {
    country:
      currentCountry ?? (isCountry(countryValue) ? countryValue : DEFAULT_PARAMS.country),
    source: params.get("source")?.trim() ?? "",
    status: params.get("status")?.trim() ?? "",
    chronicleSource: params.get("ledger_source")?.trim() ?? "",
    measure: params.get("measure")?.trim() ?? "",
    period: params.get("period")?.trim() ?? "",
    geography: params.get("geography")?.trim() ?? "",
    periodTreatment: params.get("period_treatment")?.trim() ?? "",
    calibrationExposure: params.get("calibration_exposure")?.trim() ?? "",
    search: params.get("search")?.trim() ?? "",
    page: boundedPositiveInteger(params.get("page"), DEFAULT_PARAMS.page, Number.MAX_SAFE_INTEGER),
    pageSize: boundedPositiveInteger(params.get("page_size"), DEFAULT_PARAMS.pageSize, 250),
    sort: sortValue && SORTS.has(sortValue) ? sortValue : DEFAULT_PARAMS.sort,
  };
}

function serializeCatalogParams(
  params: FactCatalogParams,
  options: { includeView: boolean },
): URLSearchParams {
  const query = new URLSearchParams();
  if (options.includeView) query.set("view", "facts");
  query.set("country", params.country);
  const values: [string, string][] = [
    ["source", params.source],
    ["status", params.status],
    ["ledger_source", params.chronicleSource],
    ["measure", params.measure],
    ["period", params.period],
    ["geography", params.geography],
    ["period_treatment", params.periodTreatment],
    ["calibration_exposure", params.calibrationExposure],
    ["search", params.search],
  ];
  for (const [key, value] of values) {
    if (value) query.set(key, value);
  }
  if (params.page !== DEFAULT_PARAMS.page) query.set("page", String(params.page));
  if (params.pageSize !== DEFAULT_PARAMS.pageSize) {
    query.set("page_size", String(params.pageSize));
  }
  if (params.sort !== DEFAULT_PARAMS.sort) query.set("sort", params.sort);
  return query;
}

export function factCatalogHref(
  current: FactCatalogParams,
  patch: Partial<FactCatalogParams> = {},
): string {
  const next = { ...current, ...patch };
  const query = serializeCatalogParams(next, { includeView: true });
  return "/microcosm/datasets?" + query.toString();
}

export function factDetailHref(
  factKey: string,
  current: FactCatalogParams = DEFAULT_PARAMS,
): string {
  const query = new URLSearchParams();
  query.set("view", "fact");
  query.set("fact_key", factKey);
  const context = serializeCatalogParams(current, { includeView: false });
  for (const [key, value] of context) query.set(key, value);
  return "/microcosm/datasets?" + query.toString();
}

export function humanizeIdentifier(value: string): string {
  const words = value.replaceAll("_", " ").replaceAll(".", " / ");
  return words
    .split(" ")
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

function sentenceIdentifier(value: string): string {
  const words = value.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function formatPeriod(value: string | undefined): string {
  if (!value) return "Not available";
  const separator = value.indexOf(":");
  if (separator < 0) return humanizeIdentifier(value);
  const kind = value.slice(0, separator).replaceAll("_", " ");
  return (
    kind.charAt(0).toUpperCase() +
    kind.slice(1) +
    " " +
    value.slice(separator + 1).replaceAll("-", "–")
  );
}

function formatCurrency(sign: string, symbol: string, absolute: number): string {
  if (absolute >= 1e12) return sign + symbol + (absolute / 1e12).toFixed(2) + "T";
  if (absolute >= 1e9) return sign + symbol + (absolute / 1e9).toFixed(2) + "B";
  if (absolute >= 1e6) return sign + symbol + (absolute / 1e6).toFixed(2) + "M";
  if (absolute >= 1e3) return sign + symbol + (absolute / 1e3).toFixed(1) + "K";
  return sign + symbol + absolute.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

export function formatFactValue(value: string | undefined, unit: string): string {
  if (value == null) return "Not available";
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return value;
  const absolute = Math.abs(parsed);
  const sign = parsed < 0 ? "-" : "";
  const normalizedUnit = unit.toLowerCase();
  if (normalizedUnit.includes("usd")) return formatCurrency(sign, "$", absolute);
  // Euro-denominated units: "eur", or a rate such as "eur_per_month".
  if (/^eur(?![a-z])/.test(normalizedUnit)) return formatCurrency(sign, "€", absolute);
  if (normalizedUnit.includes("percent")) return parsed.toFixed(1) + "%";
  return parsed.toLocaleString("en-US", { maximumFractionDigits: 3 });
}

function reasonLabel(reasonCode: string | undefined): string {
  if (!reasonCode) return "";
  const words = reasonCode.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    evaluable_direct: "Evaluable · direct",
    evaluable_via_model: "Evaluable · via model",
    evaluable_in_sample: "Evaluable · in-sample",
    evaluable_projected: "Evaluable · projected",
    not_applicable: "Not applicable",
    unsupported_concept: "Unsupported · concept",
    unsupported_constraint: "Unsupported · constraint",
    unsupported_entity: "Unsupported · entity",
    unsupported_geography: "Unsupported · geography",
    unsupported_period: "Unsupported · period",
  };
  return labels[status] ?? humanizeIdentifier(status);
}

// Shown in place of the capability status ("Evaluable · direct") when the
// source carried the estimate from its input data without simulating it.
export const INPUT_CARRIED_LABEL = "Input carried, not simulated";

// Follows the input basis ("EUROMOD totals simulated on ...") on a reproduced
// report total the report flags Simulated = N, so it never reads as simulated.
export const INPUT_CARRIED_NOTE =
  "Carried from the uprated input, not simulated (report flag N).";

// The column header's note when any figure in the column is carried.
export const INPUT_CARRIED_COLUMN_NOTE =
  "Figures marked “Input carried” in this column are carried from the uprated input, " +
  "not simulated (report flag N).";

// A figure whose report cells, and any prose sentence recorded for it, state
// no gap type.
export const NO_GAP_TYPE_STATED = "The report states no gap type";

function estimateBasisLabel(basis: string | undefined): string {
  if (!basis) return "Not recorded";
  if (basis === "input_carried") return INPUT_CARRIED_LABEL;
  return sentenceIdentifier(basis);
}

function positiveInteger(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0
    ? value
    : undefined;
}

const SIMULATED_FLAG_LABELS: Record<string, string> = {
  Y: "Yes",
  N: "No",
  not_printed: "Not printed in the report",
};

// One line naming the published table cell an estimate was read from, e.g.
// "Report table A3.4, row 1 (tin_s), PDF page 144, printed 74,963 (million
// national currency per year)". Fields the bundle leaves out are left out.
export function estimateSourceView(
  value: EstimateSource | undefined,
): EstimateSourceView | undefined {
  if (value == null || typeof value !== "object") return undefined;
  const table = presentableText(value.table);
  const row = positiveInteger(value.table_row);
  const variable = presentableText(value.variable);
  const page = positiveInteger(value.pdf_page);
  const printed = presentableText(value.printed_value);
  const printedUnit = presentableText(value.printed_unit);
  const url = presentableText(value.report_url);
  if (!table && row == null && !variable && page == null && !printed && !url) return undefined;
  // The variable code goes with the row, or with the table when no row is given.
  const variablePart = variable ? " (" + variable + ")" : "";
  const parts = [
    (table ? "Report table " + table : "Report") + (row == null ? variablePart : ""),
    row != null ? "row " + row + variablePart : null,
    page != null ? "PDF page " + page : null,
    printed ? "printed " + printed + (printedUnit ? " (" + printedUnit + ")" : "") : null,
  ].filter((part): part is string => part != null);
  const simulated = presentableText(value.simulated);
  return {
    text: parts.join(", "),
    href: url && /^https?:\/\//i.test(url) ? url : undefined,
    reportSha256: presentableText(value.report_sha256),
    simulatedLabel: simulated ? (SIMULATED_FLAG_LABELS[simulated] ?? simulated) : undefined,
  };
}

// The three gap tags, the only ones (docs/cross-dataset-api.md, "Checkpoint
// fields"), with their labels.
export const GAP_TAG_LABELS: Readonly<Record<string, string>> = {
  definitional: "Definitional",
  coverage: "Coverage",
  unsourced_external: "Unsourced external figure",
};

// What each tag records about the report's own comparison with its External
// column. A definitional or coverage tag rests on the report's Source or
// Comments cell, or on a sentence in its text (tag_evidence.prose).
const GAP_TAG_DESCRIPTIONS: Readonly<Record<string, string>> = {
  definitional:
    "The report names what its external figure counts, in its Source or Comments cell or in its text.",
  coverage:
    "The report names whom or where its external figure covers, in its Source or Comments cell or in its text.",
  unsourced_external: "The report names no source for its external figure.",
};

function isGapTag(key: string): boolean {
  return Object.prototype.hasOwnProperty.call(GAP_TAG_LABELS, key);
}

// A cell's gap tags in the bundle's order, each once; undefined when the cell
// has no list, or when its list holds anything but the three tags. A list
// with an unknown or malformed entry is not read at all (fail closed), so a
// cell never reads as stating no gap type because a tag was dropped.
function recordedGapTags(tags: unknown): GapTagView[] | undefined {
  if (!Array.isArray(tags)) return undefined;
  const seen = new Set<string>();
  const views: GapTagView[] = [];
  for (const tag of tags) {
    if (typeof tag !== "string" || !isGapTag(tag)) return undefined;
    if (seen.has(tag)) continue;
    seen.add(tag);
    views.push({ key: tag, label: GAP_TAG_LABELS[tag], description: GAP_TAG_DESCRIPTIONS[tag] });
  }
  return views;
}

// A cell's gap tags in the bundle's order, each once; none when the list is
// absent or holds anything but the three tags.
export function gapTagViews(tags: unknown): GapTagView[] {
  return recordedGapTags(tags) ?? [];
}

// "Gap tag: Coverage" or "Gap tags: Definitional, Coverage".
export function gapTagLabel(tags: readonly GapTagView[]): string | undefined {
  if (!tags.length) return undefined;
  return (tags.length === 1 ? "Gap tag: " : "Gap tags: ") + tags.map((tag) => tag.label).join(", ");
}

// A cell's gap line: its tags, NO_GAP_TYPE_STATED for an empty list (the
// report states no gap type), and nothing when the cell has no comparison or
// its list holds an entry other than the three tags.
export function cellGapLabel(tags: unknown): string | undefined {
  const views = recordedGapTags(tags);
  if (views == null) return undefined;
  return gapTagLabel(views) ?? NO_GAP_TYPE_STATED;
}

// The page of the report's Source and Comments cells for the row, and the
// tagger's one-line reading of those cells (tag_evidence.note).
export const REPORT_CELLS_PAGE_LABEL = "Report PDF page (Source and Comments cells)";
export const TAGGER_NOTE_LABEL = "Our reading of the report's cells";

// "The report states: “…” (PDF page 107)": the sentence of the report's prose
// a tag rests on, quoted as the report's own words with the PDF page it is
// printed on. Nothing when the bundle records no such sentence, or no valid
// page for it.
export function reportStatementLine(evidence: unknown): string | undefined {
  if (evidence == null || typeof evidence !== "object") return undefined;
  const prose = (evidence as { prose?: unknown }).prose;
  if (prose == null || typeof prose !== "object") return undefined;
  const text = presentableText((prose as { text?: unknown }).text);
  const page = positiveInteger((prose as { pdf_page?: unknown }).pdf_page);
  if (!text || page == null) return undefined;
  return "The report states: “" + text + "” (PDF page " + page + ")";
}

function periodValue(period: string | undefined): string | undefined {
  if (typeof period !== "string") return undefined;
  const separator = period.indexOf(":");
  return presentableText(separator >= 0 ? period.slice(separator + 1) : undefined);
}

// The tax-benefit system year one reproduced report total describes: the
// cell's policy period (the bundle writes the row's system year there), or,
// for a period-native cell (one checkpoint row per system year, compared with
// the Chronicle fact of the same year), its benchmark period.
function figureSystemYear(cell: FactSourceCell): string | undefined {
  return (
    periodValue(cell.policy_period) ??
    (cell.period_treatment === "native" ? periodValue(cell.benchmark_period) : undefined)
  );
}

// Each flag reads as what the report's cells state; `false` means they do not
// say so, never that the external figure was checked and found otherwise.
const EXTERNAL_FLAGS = [
  {
    key: "external_survey_based_stated",
    label: "Report states the external figure is survey-based",
    note: "The report states its external figure is survey-based",
  },
  {
    key: "external_scope_beyond_private_households_stated",
    label: "Report states the external figure covers more than private households",
    note: "The report states its external figure covers more than private households",
  },
] as const;

function externalFlags(cell: FactSourceCell): string[] {
  return EXTERNAL_FLAGS.filter((flag) => cell[flag.key] === true).map((flag) => flag.note);
}

function externalFlagFields(cell: FactSourceCell): DisplayField[] {
  return EXTERNAL_FLAGS.flatMap((flag) => {
    const value = cell[flag.key];
    return typeof value === "boolean"
      ? [{ label: flag.label, value: value ? "Yes" : "Not stated" }]
      : [];
  });
}

function tagEvidenceFields(cell: FactSourceCell): DisplayField[] {
  const evidence = cell.tag_evidence;
  if (evidence == null || typeof evidence !== "object") return [];
  // The report prints "-" or nothing for a blank cell.
  const reportCell = (value: string) => {
    const text = value.trim();
    return text === "" || text === "-" ? "Blank in the report" : text;
  };
  const page = positiveInteger(evidence.pdf_page);
  const fields: DisplayField[] = [];
  // These fields describe the report's Source and Comments cells for the
  // row; a prose sentence a tag rests on shows apart, with its own page
  // (reportStatementLine).
  if (page != null) {
    fields.push({ label: REPORT_CELLS_PAGE_LABEL, value: String(page) });
  }
  if (typeof evidence.source === "string") {
    fields.push({ label: "Report Source cell", value: reportCell(evidence.source) });
  }
  if (typeof evidence.comments === "string") {
    fields.push({ label: "Report Comments cell", value: reportCell(evidence.comments) });
  }
  const note = presentableText(evidence.note);
  if (note) fields.push({ label: TAGGER_NOTE_LABEL, value: note });
  return fields;
}

// A tag a prose sentence can carry: definitional or coverage (an
// unsourced_external tag rests on the blank Source cell).
const PROSE_TAGS: ReadonlySet<string> = new Set(["definitional", "coverage"]);

// The report's prose statement shows only beside a tag that rests on it,
// never beside "The report states no gap type" or an unsourced_external tag
// alone.
function taggedReportStatement(
  views: readonly GapTagView[],
  evidence: unknown,
): string | undefined {
  return views.some((view) => PROSE_TAGS.has(view.key)) ? reportStatementLine(evidence) : undefined;
}

function sourceRowView(
  fact: CrossDatasetFact,
  source: SourceSummary,
  neutral: boolean,
): FactSourceRowView {
  const sourceLabel = sourceDisplayLabel(source);
  const figureByFigure = summaryMeasureWithheld(source);
  const cell = fact.sources[source.source_id];
  if (!cell) {
    return {
      statusLabel: "Missing capability cell",
      estimateLabel: "Not evaluated",
      errorLabel: "",
      reasonLabel: "No result was published",
      ariaLabel: sourceLabel + ": Missing capability cell",
      supported: false,
      inputCarried: false,
      figureByFigure,
      externalFlags: [],
    };
  }
  const supported = cell.execution_method != null && cell.execution_method !== "none";
  const inputCarried = supported && cell.estimate_basis === "input_carried";
  const displayStatus = inputCarried ? INPUT_CARRIED_LABEL : statusLabel(cell.status);
  const estimate = supported
    ? formatFactValue(cell.estimate, fact.unit)
    : "Not evaluated";
  // A figure-by-figure source shows its figure and the Chronicle fact, not a
  // percentage between them.
  const error = Number(cell.absolute_relative_error);
  const displayError =
    !figureByFigure && Number.isFinite(error) && cell.absolute_relative_error != null
      ? (error * 100).toFixed(1) + (neutral ? "% gap" : "% error")
      : "";
  // A reproduced report total names, on each figure, its input basis, its
  // system year, its SILC income year and its credit: the cell's own (the
  // bundle writes them on each figure), else its source's.
  const reported = supported && isReportedTotalsSource(source);
  const presentation = sourcePresentation(source);
  const systemYear = reported ? figureSystemYear(cell) : undefined;
  const systemYearLabel = systemYear ? "System year " + systemYear : undefined;
  const silcIncomeYear = reported
    ? (presentableText(cell.silc_income_year) ?? presentableText(presentation.silc_income_year))
    : undefined;
  const silcIncomeYearLabel = reported
    ? silcIncomeYear
      ? "SILC income year " + silcIncomeYear
      : SILC_INCOME_YEAR_NOT_RECORDED
    : undefined;
  const figureYearsLine = reported
    ? [systemYearLabel, silcIncomeYearLabel].filter((part) => part != null).join(" · ")
    : undefined;
  const inputBasisLine = reported
    ? (presentableText(cell.input_basis) ?? presentableText(presentation.input_basis))
    : undefined;
  const inputCarriedNote = reported && inputCarried ? INPUT_CARRIED_NOTE : undefined;
  const creditLine = reported
    ? shortCredit(presentableText(cell.credit) ?? presentation.credit)
    : undefined;
  const reportUrl = reported
    ? (httpsUrl(cell.estimate_source?.report_url) ?? httpsUrl(presentation.report_url))
    : undefined;
  const benchmarkLine =
    figureByFigure && supported && cell.benchmark_value != null
      ? "Compared with " +
        sourceAuthorityLabel(fact.ledger_source) +
        " " +
        formatFactValue(cell.benchmark_value, fact.unit)
      : undefined;
  const gapLabel = supported ? cellGapLabel(cell.gap_tags) : undefined;
  const flags = supported ? externalFlags(cell) : [];
  const reason = reasonLabel(cell.reason_code);
  const spokenStatus = displayStatus.replaceAll(" · ", ", ");
  const aria = supported
    ? [
        sourceLabel + ": " + spokenStatus,
        "estimate " + estimate,
        inputBasisLine,
        inputCarriedNote,
        figureYearsLine,
        benchmarkLine,
        displayError || undefined,
        gapLabel,
        ...flags,
        creditLine,
      ]
        .filter((part): part is string => part != null)
        .join("; ")
    : sourceLabel + ": " + spokenStatus + (reason ? "; " + reason : "");
  return {
    statusLabel: displayStatus,
    estimateLabel: estimate,
    errorLabel: displayError,
    reasonLabel: reason,
    ariaLabel: aria,
    supported,
    inputCarried,
    figureByFigure,
    inputBasisLine,
    inputCarriedNote,
    systemYear,
    systemYearLabel,
    silcIncomeYear,
    silcIncomeYearLabel,
    figureYearsLine,
    benchmarkLine,
    gapLabel,
    externalFlags: flags,
    creditLine,
    reportUrl,
  };
}

// The notes a fact table's column header shows under a source's name: its
// input basis, its periods and, when any figure on the page is carried from
// the input, INPUT_CARRIED_COLUMN_NOTE; then its full credit, linked to the
// report when a figure on the page (or the dashboard) records its address.
export interface FactColumnHeaderView {
  notes: string[];
  credit?: string;
  reportUrl?: string;
}

export function factColumnHeader(
  source: SourceSummary,
  rows: readonly FactRowView[],
): FactColumnHeaderView {
  const lines = sourcePresentationLines(source);
  const cells = rows
    .map((row) => row.sourceCells[source.source_id])
    .filter((cell): cell is FactSourceRowView => cell != null);
  const carried = cells.some((cell) => cell.inputCarriedNote != null);
  return {
    notes: [lines.inputBasis, lines.periodsLabel, carried ? INPUT_CARRIED_COLUMN_NOTE : undefined]
      .filter((line): line is string => line != null),
    credit: lines.credit,
    reportUrl: cells.find((cell) => cell.reportUrl)?.reportUrl ?? lines.reportUrl,
  };
}

export function buildFactRowView(
  fact: CrossDatasetFact,
  sources: SourceSummary[],
  current: FactCatalogParams = DEFAULT_PARAMS,
  options: FactViewOptions = {},
): FactRowView {
  const neutral = options.neutralWording ?? usesNeutralWording(sources);
  return {
    factKey: fact.fact_key,
    label: fact.label,
    measure: fact.measure,
    chronicleSource: sourceAuthorityLabel(fact.ledger_source),
    observedValue: formatFactValue(fact.observed_value, fact.unit),
    observedPeriod: formatPeriod(fact.observed_period),
    geography: humanizeIdentifier(fact.geography_level),
    detailHref: factDetailHref(fact.fact_key, current),
    detailAriaLabel: "View Chronicle fact " + fact.label,
    sourceCells: Object.fromEntries(
      sources.map((source) => [source.source_id, sourceRowView(fact, source, neutral)]),
    ),
  };
}

function fields(value: Record<string, unknown> | undefined): DisplayField[] {
  if (!value) return [];
  return Object.entries(value).map(([key, fieldValue]) => ({
    label: humanizeIdentifier(key),
    value:
      typeof fieldValue === "string"
        ? fieldValue
        : JSON.stringify(fieldValue),
  }));
}

function sourceDetailView(
  fact: CrossDatasetFact,
  source: SourceSummary,
  neutral: boolean,
): FactSourceDetailView {
  const row = sourceRowView(fact, source, neutral);
  const cell = fact.sources[source.source_id];
  const lines = sourcePresentationLines(source);
  const presentation = sourcePresentation(source);
  const reported = isReportedTotalsSource(source);
  const sourceFields = {
    inputBasis: row.inputBasisLine ?? lines.inputBasis,
    sourceProvenance: presentableText(source.provenance),
    credit: presentableText(cell?.credit) ?? lines.credit,
    reportUrl: row.reportUrl ?? lines.reportUrl,
    periodsLabel: lines.periodsLabel,
    systemYearsLabel: presentableText(presentation.system_year),
    inputPeriodLabel: presentableText(presentation.input_period),
    showsUncertainty: !reported,
    gapTileTitle: neutral ? "Absolute relative gap" : "Absolute relative error",
  };
  if (!cell) {
    return {
      ...row,
      ...sourceFields,
      showsUncertainty: sourceFields.showsUncertainty && !neutral,
      gapTags: [],
      tagEvidence: [],
      externalFlagFields: [],
      benchmarkLabel: "Not available",
      benchmarkPeriodLabel: "Not available",
      benchmarkBasisLabel: "Not available",
      mappingLabel: "Not mapped",
      executionLabel: "Not executed",
      periodTreatmentLabel: "Not available",
      populationPeriodLabel: "Not available",
      policyPeriodLabel: "Not available",
      calibrationExposureLabel: "Not available",
      requiredVariables: [],
      alignment: [],
      datasetVersion: source.dataset_version ?? "Not recorded",
      modelVersion: source.model_version ?? "Not applicable",
      standardErrorLabel: "Not available",
      marginOfError90Label: "Not available",
      estimateBasisLabel: "Not recorded",
    };
  }
  const exposureLabels: Record<string, string> = {
    direct_calibration_target: "Direct calibration target (in-sample)",
    used_in_imputation_or_reweighting:
      "Used in source weighting/reweighting (not independent)",
    external_validation: "External validation",
    unknown_exposure: "Not evaluated",
  };
  const supported = row.supported;
  const standardErrorLabel = formatFactValue(cell.standard_error, fact.unit);
  // The report text behind the tags shows only beside a readable tag list.
  const tagged = supported && recordedGapTags(cell.gap_tags) != null;
  return {
    ...row,
    ...sourceFields,
    showsUncertainty:
      sourceFields.showsUncertainty && !(neutral && cell.standard_error == null),
    gapTags: tagged ? gapTagViews(cell.gap_tags) : [],
    tagEvidence: tagged ? tagEvidenceFields(cell) : [],
    reportStatement: tagged
      ? taggedReportStatement(gapTagViews(cell.gap_tags), cell.tag_evidence)
      : undefined,
    externalFlagFields: supported ? externalFlagFields(cell) : [],
    reasonLabel: cell.reason_detail ?? row.reasonLabel,
    benchmarkLabel: formatFactValue(cell.benchmark_value, fact.unit),
    benchmarkPeriodLabel: formatPeriod(cell.benchmark_period),
    benchmarkBasisLabel: cell.benchmark_basis
      ? sentenceIdentifier(cell.benchmark_basis)
      : "Not available",
    mappingLabel: cell.mapping_id ?? "Not mapped",
    executionLabel:
      cell.execution_method && cell.execution_method !== "none"
        ? humanizeIdentifier(cell.execution_method) +
          (cell.mapping_quality ? " · " + humanizeIdentifier(cell.mapping_quality).toLowerCase() : "")
        : "Not executed",
    periodTreatmentLabel: cell.period_treatment
      ? sentenceIdentifier(cell.period_treatment)
      : "Not available",
    populationPeriodLabel: formatPeriod(cell.population_period),
    policyPeriodLabel: formatPeriod(cell.policy_period),
    calibrationExposureLabel:
      exposureLabels[cell.calibration_exposure ?? ""] ??
      humanizeIdentifier(cell.calibration_exposure ?? "not available"),
    requiredVariables: cell.required_variables ?? [],
    alignment: fields(cell.alignment),
    datasetVersion: cell.dataset_version ?? source.dataset_version ?? "Not recorded",
    modelVersion: cell.model_version ?? source.model_version ?? "Not applicable",
    standardErrorLabel,
    marginOfError90Label: formatFactValue(cell.margin_of_error_90, fact.unit),
    estimateBasisLabel: estimateBasisLabel(cell.estimate_basis),
    estimateSource: estimateSourceView(cell.estimate_source),
  };
}

export function buildFactDetailView(
  fact: CrossDatasetFact,
  sources: SourceSummary[],
  options: FactViewOptions = {},
): FactDetailView {
  const neutral = options.neutralWording ?? usesNeutralWording(sources);
  const provenanceOrder: [string, string][] = [
    ["source_record_id", "Source record"],
    ["source_table", "Source table"],
    ["url", "Source URL"],
    ["vintage", "Vintage"],
    ["source_sha256", "Source SHA-256"],
    ["raw_r2_uri", "Raw archive"],
    ["semantic_fact_key", "Semantic fact key"],
    ["provenance_class", "Provenance class"],
  ];
  const provenance = fact.provenance ?? {};
  return {
    factKey: fact.fact_key,
    label: fact.label,
    measure: fact.measure,
    observation: {
      valueLabel: formatFactValue(fact.observed_value, fact.unit),
      periodLabel: formatPeriod(fact.observed_period),
      sourceLabel: sourceAuthorityLabel(fact.ledger_source),
      geographyLabel:
        humanizeIdentifier(fact.geography_level) + " · " + fact.geography_id,
      entityLabel: humanizeIdentifier(fact.entity),
      unitLabel: humanizeIdentifier(fact.unit),
    },
    dimensions: fields(fact.dimensions),
    universe: (fact.universe_constraints ?? []).flatMap((constraint) => fields(constraint)),
    provenance: provenanceOrder.flatMap(([key, label]) => {
      const value = provenance[key];
      return value == null ? [] : [{ label, value: String(value) }];
    }),
    sourceCells: Object.fromEntries(
      sources.map((source) => [source.source_id, sourceDetailView(fact, source, neutral)]),
    ),
    neutralWording: neutral,
    benchmarkNotePrefix: neutral ? "The comparison uses" : "The score uses",
    uncertaintyNote: neutral
      ? "The comparison still uses the point estimate above."
      : "The score still uses the point estimate above.",
    acknowledgements: sourceAcknowledgements(sources),
  };
}
