import type {
  CrossDatasetGroup,
  CrossDatasetSummary,
  PerformanceBuckets,
  SourceSummary,
} from "./artifact";
import type { Country } from "@/components/layout/country-context";

export const CROSS_DATASET_PAGE_TITLE = "Cross-dataset comparison";

export const GROUP_DIMENSIONS = [
  { key: "ledger_source", label: "Chronicle source" },
  { key: "period", label: "Period" },
  { key: "geography", label: "Geography" },
] as const;

// The artifact and fact catalog retain all supported dimensions even when a
// dimension is not offered in the overview's grouping control.
export type GroupDimension =
  | (typeof GROUP_DIMENSIONS)[number]["key"]
  | "concept"
  | "period_treatment"
  | "calibration_exposure";

export interface LabeledCount {
  key: string;
  label: string;
  count: number;
}

export interface TargetPerformanceBuckets {
  withinBounds: number;
  outsideBounds: number;
  farOutsideBounds: number;
  unavailable: number;
  total: number;
}

export interface SourceOverview {
  sourceId: string;
  label: string;
  datasetVersion?: string;
  modelVersion?: string;
  // The bundle's own description of the source's inputs (presentation block).
  inputBasis?: string;
  // "System year 2025 · Input period EU-SILC 2023, income reference year 2022".
  periodsLabel?: string;
  // "Model EUROMOD BE_2025 · Dataset eu_silc_be".
  versionsLabel?: string;
  scoreLabel: string;
  coverageRateLabel: string;
  scoreScopeLabel: string;
  performanceBuckets: TargetPerformanceBuckets;
  coverageLabel: string;
  coveredCount: number;
  unsupportedCount: number;
  topUnsupportedReasons: LabeledCount[];
  periodTreatments: LabeledCount[];
  calibrationExposures: LabeledCount[];
}

export type OverviewGeographyFilter = string;
export type OverviewSampleFilter = string;

export interface OverviewFilterOption {
  key: string;
  label: string;
}

export interface SourceOverviewFilter {
  geography: OverviewGeographyFilter;
  sample: OverviewSampleFilter;
}

export interface GroupSourceView {
  scoreLabel: string;
  performanceBuckets: TargetPerformanceBuckets;
  coverageRateLabel: string;
  coverageLabel: string;
  evaluableCount: number;
  scoredCount: number;
  unsupportedCount: number;
  topUnsupportedReasons: LabeledCount[];
  factHref: string;
}

export interface GroupRowView {
  dimension: GroupDimension;
  key: string;
  label: string;
  factCount: number;
  sources: Record<string, GroupSourceView>;
}

export type CrossDatasetUiState = "loading" | "error" | "empty" | "ready";

export function crossDatasetUiState(input: {
  isLoading?: boolean;
  error?: unknown;
  summary?: CrossDatasetSummary;
}): CrossDatasetUiState {
  if (input.isLoading) return "loading";
  if (input.error || !input.summary) return "error";
  return input.summary.sources.length > 0 ? "ready" : "empty";
}

function titleCase(value: string): string {
  const words = value.replaceAll("_", " ");
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

// A bundle string worth showing: a non-empty string after trimming. The bundle
// is data, so anything else (absent, blank, another type) is left out.
export function presentableText(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  return trimmed ? trimmed : undefined;
}

export interface SourcePresentationLines {
  inputBasis?: string;
  periodsLabel?: string;
  versionsLabel?: string;
}

// The lines a source's card shows under its name, from the bundle's
// `presentation` block and the source's model and dataset versions. Each line
// is left out when the bundle gives nothing for it.
export function sourcePresentationLines(source: SourceSummary): SourcePresentationLines {
  const presentation =
    source.presentation != null && typeof source.presentation === "object"
      ? source.presentation
      : {};
  const systemYear = presentableText(presentation.system_year);
  const inputPeriod = presentableText(presentation.input_period);
  const modelVersion = presentableText(source.model_version);
  const datasetVersion = presentableText(source.dataset_version);
  const join = (parts: (string | null)[]) => parts.filter(Boolean).join(" · ") || undefined;
  return {
    inputBasis: presentableText(presentation.input_basis),
    periodsLabel: join([
      systemYear ? `System year ${systemYear}` : null,
      inputPeriod ? `Input period ${inputPeriod}` : null,
    ]),
    versionsLabel: join([
      modelVersion ? `Model ${modelVersion}` : null,
      datasetVersion ? `Dataset ${datasetVersion}` : null,
    ]),
  };
}

function number(value: string | null | undefined): number | null {
  if (value == null) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function formatError(value: string | null | undefined): string {
  const parsed = number(value);
  return parsed == null ? "Not scored" : `${(parsed * 100).toFixed(1)}% mean error`;
}

function formatCoverageRate(covered: number, total: number): string {
  return total > 0
    ? `${((covered / total) * 100).toFixed(1)}% coverage`
    : "0.0% coverage";
}

function performanceBuckets(
  value: PerformanceBuckets,
): TargetPerformanceBuckets {
  return {
    withinBounds: value.within_bounds,
    outsideBounds: value.outside_bounds,
    farOutsideBounds: value.far_outside_bounds,
    unavailable: value.unavailable,
    total: value.total,
  };
}

function labeledCounts(
  values: Record<string, number>,
  labels: Record<string, string> = {},
): LabeledCount[] {
  return Object.entries(values)
    .filter(([, count]) => count > 0)
    .map(([key, count]) => ({
      key,
      label: labels[key] ?? titleCase(key),
      count,
    }))
    .sort((left, right) => right.count - left.count || left.label.localeCompare(right.label));
}

function groupCellCount(group: CrossDatasetGroup, sourceId: string): number {
  const cell = group.sources[sourceId];
  if (!cell) return 0;
  return cell.evaluable + Object.values(cell.reason_codes).reduce((sum, value) => sum + value, 0);
}

function sourceCategories(
  groups: CrossDatasetGroup[],
  dimension: "period_treatment" | "calibration_exposure",
  sourceId: string,
): LabeledCount[] {
  return groups
    .filter((group) => group.dimension === dimension)
    .map((group) => ({
      key: group.key,
      label: group.label,
      count: groupCellCount(group, sourceId),
    }))
    .filter((item) => item.count > 0)
    .sort((left, right) => right.count - left.count || left.label.localeCompare(right.label));
}

export function buildSourceOverviews(
  summary: CrossDatasetSummary,
  groups: CrossDatasetGroup[],
  filter: Partial<SourceOverviewFilter> = {},
): SourceOverview[] {
  return orderSourceSummaries(summary.sources).map((source) => {
    const geography = filter.geography ?? "all";
    const sample = filter.sample ?? "all";
    const filterActive = geography !== "all" || sample !== "all";
    const sampleKey = sample === "all" ? null : sample;
    const filteredGroup =
      geography === "all" && sampleKey == null
        ? null
        : groups.find((group) => {
            if (geography !== "all" && sampleKey != null) {
              return (
                group.dimension === "geography_populace_calibration_sample" &&
                group.key === `${geography}|${sampleKey}`
              );
            }
            if (geography !== "all") {
              return group.dimension === "geography" && group.key === geography;
            }
            return (
              group.dimension === "populace_calibration_sample" &&
              group.key === sampleKey
            );
          });
    const filteredCell =
      filteredGroup?.sources[source.source_id] ??
      (filterActive
        ? {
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
          }
        : undefined);
    const score = filteredCell ?? source.score;
    const buckets = filteredCell?.performance_buckets ?? source.performance_buckets;
    const covered = filteredCell?.evaluable ?? source.score.covered;
    const comparable = score.relative_error_count ?? score.scored;
    const coverageUniverse = filterActive
      ? (filteredGroup?.fact_count ?? 0)
      : summary.fact_count;
    return {
      sourceId: source.source_id,
      label: sourceDisplayLabel(source),
      datasetVersion: source.dataset_version,
      modelVersion: source.model_version,
      ...sourcePresentationLines(source),
      scoreLabel: formatError(score.loss),
      coverageRateLabel: formatCoverageRate(covered, coverageUniverse),
      scoreScopeLabel: `Mean capped error across ${comparable.toLocaleString("en-US")} comparable facts`,
      performanceBuckets: performanceBuckets(buckets),
      coverageLabel: `${covered.toLocaleString("en-US")} of ${coverageUniverse.toLocaleString("en-US")} facts`,
      coveredCount: covered,
      unsupportedCount: Math.max(0, source.capability_count - source.result_count),
      topUnsupportedReasons: labeledCounts(source.reason_codes).slice(0, 3),
      periodTreatments: sourceCategories(groups, "period_treatment", source.source_id),
      calibrationExposures: sourceCategories(
        groups,
        "calibration_exposure",
        source.source_id,
      ),
    };
  });
}

export function sourceDisplayLabel(source: SourceSummary): string {
  return source.label;
}

export function sourceCompactLabel(source: SourceSummary): string {
  return source.label;
}

export function orderSourceSummaries(sources: SourceSummary[]): SourceSummary[] {
  return [...sources];
}

function optionsForDimension(
  groups: CrossDatasetGroup[],
  dimension: string,
): OverviewFilterOption[] {
  const options = new Map<string, string>();
  for (const group of groups) {
    if (group.dimension === dimension && !options.has(group.key)) {
      options.set(group.key, group.label);
    }
  }
  return [...options].map(([key, label]) => ({ key, label }));
}

export function availableGroupDimensions(
  groups: CrossDatasetGroup[],
): (typeof GROUP_DIMENSIONS)[number][] {
  return GROUP_DIMENSIONS.filter((option) =>
    groups.some((group) => group.dimension === option.key),
  );
}

export function geographyFilterOptions(
  groups: CrossDatasetGroup[],
): OverviewFilterOption[] {
  return optionsForDimension(groups, "geography");
}

// Microcosm calibration-sample membership, one option per sample. Only a
// bundle with a Microcosm source has these groups, so an empty list also means
// the page's Microcosm-only copy and Sample control do not apply.
export function sampleFilterOptions(
  groups: CrossDatasetGroup[],
): OverviewFilterOption[] {
  return optionsForDimension(groups, "populace_calibration_sample");
}

const DIMENSION_QUERY_KEYS: Record<GroupDimension, string> = {
  ledger_source: "ledger_source",
  concept: "measure",
  period: "period",
  geography: "geography",
  period_treatment: "period_treatment",
  calibration_exposure: "calibration_exposure",
};

export function groupFactsHref(
  dimension: GroupDimension,
  key: string,
  sourceId: string,
  country: Country = "us",
): string {
  const params = new URLSearchParams();
  params.set("country", country);
  params.set("view", "facts");
  params.set("source", sourceId);
  params.set(DIMENSION_QUERY_KEYS[dimension], key);
  return `/microcosm/datasets?${params.toString()}`;
}

function sourceGroupView(
  group: CrossDatasetGroup,
  dimension: GroupDimension,
  source: SourceSummary,
  country: Country,
): GroupSourceView {
  const cell = group.sources[source.source_id] ?? {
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
  };
  const sourceSpecific =
    dimension === "period_treatment" || dimension === "calibration_exposure";
  const total = sourceSpecific ? groupCellCount(group, source.source_id) : group.fact_count;
  const unsupported = Math.max(0, total - cell.evaluable);
  return {
    scoreLabel: formatError(cell.loss),
    performanceBuckets: performanceBuckets(cell.performance_buckets),
    coverageRateLabel: formatCoverageRate(cell.evaluable, total),
    coverageLabel: `${cell.evaluable.toLocaleString("en-US")} / ${total.toLocaleString("en-US")}`,
    evaluableCount: cell.evaluable,
    scoredCount: cell.scored,
    unsupportedCount: unsupported,
    topUnsupportedReasons: labeledCounts(cell.reason_codes).slice(0, 2),
    factHref: groupFactsHref(dimension, group.key, source.source_id, country),
  };
}

export function buildGroupRows(
  groups: CrossDatasetGroup[],
  dimension: GroupDimension,
  sources: SourceSummary[],
  country: Country = "us",
): GroupRowView[] {
  return groups
    .filter((group) => group.dimension === dimension)
    .map((group) => ({
      dimension,
      key: group.key,
      label: group.label,
      factCount: group.fact_count,
      sources: Object.fromEntries(
        sources.map((source) => [
          source.source_id,
          sourceGroupView(group, dimension, source, country),
        ]),
      ),
    }))
    .sort((left, right) => right.factCount - left.factCount || left.label.localeCompare(right.label));
}
