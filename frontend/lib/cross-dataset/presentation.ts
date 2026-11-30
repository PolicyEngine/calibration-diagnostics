import type {
  CrossDatasetGroup,
  CrossDatasetSummary,
  PerformanceBuckets,
  SourcePresentation,
  SourceScore,
  SourceSummary,
} from "./artifact";
import type { Country } from "@/components/layout/country-context";

export const CROSS_DATASET_PAGE_TITLE = "Cross-dataset comparison";

// A source with at least one but fewer compared facts than this shows no
// summary measure (no mean of fact-level gaps and no bucket bar): its figures
// are compared one by one. A display convention, not a statistical bound.
export const MIN_COMPARED_FACTS = 30;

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
  // The bundle's credit and licence line for the source's figures.
  credit?: string;
  // The summary measure's label (the mean of the source's capped fact-level
  // gaps); null when the measure is withheld (see summaryMeasureWithheld), and
  // then the card shows no bucket bar.
  scoreLabel: string | null;
  // "22 compared facts", shown in place of a withheld summary measure.
  comparedLabel: string;
  // Why a withheld source shows no summary measure; absent otherwise.
  summaryNote?: string;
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
  // Null when the source's summary measure is withheld; the group matrix
  // then gives the source no column.
  scoreLabel: string | null;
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

function sourcePresentation(source: SourceSummary): SourcePresentation {
  return source.presentation != null && typeof source.presentation === "object"
    ? source.presentation
    : {};
}

// The number of facts a source was compared on: those with a relative gap,
// or every compared fact when the bundle does not count those separately.
export function comparedFactCount(
  score: Pick<SourceScore, "scored" | "relative_error_count">,
): number {
  return score.relative_error_count ?? score.scored;
}

// A source whose figures are totals reproduced from a published report (for
// example EUROMOD on EU-SILC from a JRC country report): its presentation
// block states their input basis or credits the report's authors.
export function isReportedTotalsSource(source: SourceSummary): boolean {
  const presentation = sourcePresentation(source);
  return (
    presentableText(presentation.input_basis) != null ||
    presentableText(presentation.credit) != null
  );
}

// Whether the page withholds the source's summary measure (the mean of its
// fact-level gaps and its bucket bar), in its card, in every filtered card
// and in every group cell: always for reported totals, and for a source with
// at least one but fewer than MIN_COMPARED_FACTS compared facts across the
// whole bundle. A source with no compared facts has no measure to withhold.
export function summaryMeasureWithheld(source: SourceSummary): boolean {
  if (isReportedTotalsSource(source)) return true;
  const count = comparedFactCount(source.score);
  return count > 0 && count < MIN_COMPARED_FACTS;
}

export function showsSummaryMeasure(source: SourceSummary): boolean {
  return !summaryMeasureWithheld(source);
}

// A page with any withheld source compares figures without ranking sources:
// it numbers no source, never says lower is better, and words fact-level
// differences as gaps. Other pages keep their wording.
export function usesNeutralWording(sources: readonly SourceSummary[]): boolean {
  return sources.some(summaryMeasureWithheld);
}

export interface SourcePresentationLines {
  inputBasis?: string;
  periodsLabel?: string;
  versionsLabel?: string;
  credit?: string;
}

// The lines a source's card shows under its name, from the bundle's
// `presentation` block and the source's model and dataset versions. Each line
// is left out when the bundle gives nothing for it.
export function sourcePresentationLines(source: SourceSummary): SourcePresentationLines {
  const presentation = sourcePresentation(source);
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
    credit: presentableText(presentation.credit),
  };
}

// Each distinct acknowledgement the page's sources carry, in source order, to
// be shown once on the page however many sources share it.
export function sourceAcknowledgements(sources: readonly SourceSummary[]): string[] {
  const seen = new Set<string>();
  for (const source of sources) {
    const text = presentableText(sourcePresentation(source).acknowledgement);
    if (text) seen.add(text);
  }
  return [...seen];
}

function number(value: string | null | undefined): number | null {
  if (value == null) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function formatMeanGap(value: string | null | undefined, neutral: boolean): string {
  const parsed = number(value);
  if (neutral) {
    return parsed == null ? "No compared facts" : `${(parsed * 100).toFixed(1)}% mean gap`;
  }
  return parsed == null ? "Not scored" : `${(parsed * 100).toFixed(1)}% mean error`;
}

function comparedFactsLabel(count: number): string {
  if (count === 0) return "No compared facts";
  return `${count.toLocaleString("en-US")} compared ${count === 1 ? "fact" : "facts"}`;
}

function summaryNote(source: SourceSummary): string {
  return isReportedTotalsSource(source)
    ? "Totals reproduced from a published report: each figure is compared on its own, with no summary measure."
    : `Fewer than ${MIN_COMPARED_FACTS} compared facts: each figure is compared on its own, with no summary measure.`;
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
  const neutral = usesNeutralWording(summary.sources);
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
    const comparable = comparedFactCount(score);
    const coverageUniverse = filterActive
      ? (filteredGroup?.fact_count ?? 0)
      : summary.fact_count;
    const withheld = summaryMeasureWithheld(source);
    return {
      sourceId: source.source_id,
      label: sourceDisplayLabel(source),
      datasetVersion: source.dataset_version,
      modelVersion: source.model_version,
      ...sourcePresentationLines(source),
      scoreLabel: withheld ? null : formatMeanGap(score.loss, neutral),
      comparedLabel: comparedFactsLabel(comparable),
      summaryNote: withheld ? summaryNote(source) : undefined,
      coverageRateLabel: formatCoverageRate(covered, coverageUniverse),
      scoreScopeLabel: neutral
        ? `Mean capped gap across ${comparable.toLocaleString("en-US")} compared facts`
        : `Mean capped error across ${comparable.toLocaleString("en-US")} comparable facts`,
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

// Sources in the bundle's order (the bundle sorts them by source ID), never
// by any measure.
export function orderSourceSummaries(sources: SourceSummary[]): SourceSummary[] {
  return [...sources];
}

// The labels of the four bucket-bar segments and its legend.
export interface PerformanceSegmentLabels {
  withinBounds: string;
  outsideBounds: string;
  farOutsideBounds: string;
  unavailable: string;
}

export function performanceSegmentLabels(neutral: boolean): PerformanceSegmentLabels {
  return neutral
    ? {
        withinBounds: "Within 10%",
        outsideBounds: "10–25% gap",
        farOutsideBounds: "Over 25% gap",
        unavailable: "No mapping / no comparable figure",
      }
    : {
        withinBounds: "Within 10%",
        outsideBounds: "10–25% error",
        farOutsideBounds: "Over 25% error",
        unavailable: "No mapping / no comparable error",
      };
}

// The accessible name of a source's bucket bar, overall or for one group.
export function performanceBarLabel(
  sourceLabel: string,
  neutral: boolean,
  groupLabel?: string,
): string {
  const base = neutral
    ? `${sourceLabel} distribution of fact-level gaps`
    : `${sourceLabel} target performance distribution`;
  return groupLabel ? `${base} for ${groupLabel}` : base;
}

// The overview page's copy. A page with a withheld source (usesNeutralWording)
// lists sources without numbers, drops "Lower is better" and words fact-level
// differences as gaps; any other page keeps the wording it had.
export interface OverviewCopy {
  neutralWording: boolean;
  // Whether each source card carries its position as a number.
  numberedSources: boolean;
  description: string;
  // The explainer's opening sentences, before the Microcosm sample note.
  explainerLead: string;
  sourcesTitle: string;
  groupTitle: string;
  groupDescription: string;
  segmentLabels: PerformanceSegmentLabels;
  // The bucket legend and the group matrix show only when some source has a
  // summary measure.
  showLegend: boolean;
  showGroupMatrix: boolean;
}

export function overviewCopy(
  sources: readonly SourceSummary[],
  jurisdictionLabel: string,
): OverviewCopy {
  const neutral = usesNeutralWording(sources);
  const anySummary = sources.some(showsSummaryMeasure);
  if (!neutral) {
    return {
      neutralWording: false,
      numberedSources: true,
      description:
        `Every model or standalone dataset is classified against the complete Chronicle fact ` +
        `catalog published for ${jurisdictionLabel}. Error measures closeness only among ` +
        `comparable facts executed by the current adapter, using the same fact-level ` +
        `100%-capped approach as the calibration fit view.`,
      explainerLead:
        "The reported value is the fact-level mean absolute relative error, with each fact’s " +
        "error capped at 100% before averaging. Lower is better.",
      sourcesTitle: "Model and dataset performance",
      groupTitle: "Error by Chronicle group",
      groupDescription:
        "Each cell shows fact-level mean error after capping each comparable fact at 100%. " +
        "Select a grouping to inspect the underlying facts and why others were not evaluated in this run.",
      segmentLabels: performanceSegmentLabels(false),
      showLegend: anySummary,
      showGroupMatrix: anySummary,
    };
  }
  const anyReported = sources.some(isReportedTotalsSource);
  const summaryClause = anySummary
    ? " A source with a summary measure shows the mean of its fact-level gaps, each capped " +
      "at 100% as in the calibration fit view."
    : "";
  const withheldSentence =
    `A source with fewer than ${MIN_COMPARED_FACTS} compared facts, or whose figures are ` +
    "totals reproduced from a published report, has no summary measure: each of its figures " +
    "is compared on its own with its Chronicle fact.";
  const tagSentence = anyReported
    ? " Fact details show each reproduced figure’s gap tags, which record what the report " +
      "itself says about its own external comparison: definitional or coverage where its " +
      "Source or Comments cell names a scope, unsourced external where it names no source, " +
      "and unclassified where it names no reason."
    : "";
  return {
    neutralWording: true,
    numberedSources: false,
    description:
      `Every model or standalone dataset is compared with the complete Chronicle fact catalog ` +
      `published for ${jurisdictionLabel}.${summaryClause}`,
    explainerLead:
      (anySummary
        ? "For a source with a summary measure, the value shown is the mean absolute relative " +
          "gap across its compared facts, each fact’s gap capped at 100% before averaging. "
        : "") +
      withheldSentence +
      tagSentence,
    sourcesTitle: "Sources compared with Chronicle facts",
    groupTitle: "Mean gap by Chronicle group",
    groupDescription:
      "For each source with a summary measure, each cell shows the mean fact-level gap after " +
      "capping each compared fact at 100%. Select a grouping to inspect the underlying facts " +
      "and why others were not evaluated in this run.",
    segmentLabels: performanceSegmentLabels(true),
    showLegend: anySummary,
    showGroupMatrix: anySummary,
  };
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

// The fact catalog filtered to one source's cells.
export function sourceFactsHref(sourceId: string, country: Country = "us"): string {
  const params = new URLSearchParams();
  params.set("country", country);
  params.set("view", "facts");
  params.set("source", sourceId);
  return `/microcosm/datasets?${params.toString()}`;
}

function sourceGroupView(
  group: CrossDatasetGroup,
  dimension: GroupDimension,
  source: SourceSummary,
  country: Country,
  neutral: boolean,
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
    // A group cell never shows a withheld source's mean: for a source whose
    // facts sit in one group, the cell would repeat the withheld measure.
    scoreLabel: summaryMeasureWithheld(source) ? null : formatMeanGap(cell.loss, neutral),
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

// One row per group of `dimension`, with a cell for every source given. The
// wording follows the sources given, so pass every source on the page; the
// matrix then shows columns only for sources with a summary measure.
export function buildGroupRows(
  groups: CrossDatasetGroup[],
  dimension: GroupDimension,
  sources: SourceSummary[],
  country: Country = "us",
): GroupRowView[] {
  const neutral = usesNeutralWording(sources);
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
          sourceGroupView(group, dimension, source, country, neutral),
        ]),
      ),
    }))
    .sort((left, right) => right.factCount - left.factCount || left.label.localeCompare(right.label));
}
