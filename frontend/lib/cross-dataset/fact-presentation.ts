import type {
  CrossDatasetFact,
  EstimateSource,
  FactSort,
  SourceSummary,
} from "./artifact";
import type { Country } from "@/components/layout/country-context";
import { DEFAULT_COUNTRY, isCountry } from "@policyengine/calibration-tree/countries";
import { presentableText, sourceDisplayLabel } from "./presentation";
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

function sourceRowView(
  fact: CrossDatasetFact,
  source: SourceSummary,
): FactSourceRowView {
  const sourceLabel = sourceDisplayLabel(source);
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
    };
  }
  const supported = cell.execution_method != null && cell.execution_method !== "none";
  const inputCarried = supported && cell.estimate_basis === "input_carried";
  const displayStatus = inputCarried ? INPUT_CARRIED_LABEL : statusLabel(cell.status);
  const estimate = supported
    ? formatFactValue(cell.estimate, fact.unit)
    : "Not evaluated";
  const error = Number(cell.absolute_relative_error);
  const displayError =
    Number.isFinite(error) && cell.absolute_relative_error != null
      ? (error * 100).toFixed(1) + "% error"
      : "";
  const reason = reasonLabel(cell.reason_code);
  const spokenStatus = displayStatus.replaceAll(" · ", ", ");
  const aria = supported
    ? sourceLabel +
      ": " +
      spokenStatus +
      "; estimate " +
      estimate +
      (displayError ? "; " + displayError : "")
    : sourceLabel + ": " + spokenStatus + (reason ? "; " + reason : "");
  return {
    statusLabel: displayStatus,
    estimateLabel: estimate,
    errorLabel: displayError,
    reasonLabel: reason,
    ariaLabel: aria,
    supported,
    inputCarried,
  };
}

export function buildFactRowView(
  fact: CrossDatasetFact,
  sources: SourceSummary[],
  current: FactCatalogParams = DEFAULT_PARAMS,
): FactRowView {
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
      sources.map((source) => [source.source_id, sourceRowView(fact, source)]),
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
): FactSourceDetailView {
  const row = sourceRowView(fact, source);
  const cell = fact.sources[source.source_id];
  if (!cell) {
    return {
      ...row,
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
      inputBasis: presentableText(source.presentation?.input_basis),
      sourceProvenance: presentableText(source.provenance),
    };
  }
  const exposureLabels: Record<string, string> = {
    direct_calibration_target: "Direct calibration target (in-sample)",
    used_in_imputation_or_reweighting:
      "Used in source weighting/reweighting (not independent)",
    external_validation: "External validation",
    unknown_exposure: "Not evaluated",
  };
  return {
    ...row,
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
    standardErrorLabel: formatFactValue(cell.standard_error, fact.unit),
    marginOfError90Label: formatFactValue(cell.margin_of_error_90, fact.unit),
    estimateBasisLabel: estimateBasisLabel(cell.estimate_basis),
    estimateSource: estimateSourceView(cell.estimate_source),
    inputBasis: presentableText(source.presentation?.input_basis),
    sourceProvenance: presentableText(source.provenance),
  };
}

export function buildFactDetailView(
  fact: CrossDatasetFact,
  sources: SourceSummary[],
): FactDetailView {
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
      sources.map((source) => [source.source_id, sourceDetailView(fact, source)]),
    ),
  };
}
