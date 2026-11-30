import type {
  CrossDatasetGroup,
  CrossDatasetSummary,
  EstimateSource,
  PerformanceBuckets,
  SourcePresentation,
  SourceScore,
  SourceSummary,
  TagEvidence,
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
  // The source's own description of its inputs (sourcePresentation).
  inputBasis?: string;
  // "System year 2025 · Input period EU-SILC 2023, income reference year 2022".
  periodsLabel?: string;
  // "Model EUROMOD BE_2025 · Dataset eu_silc_be".
  versionsLabel?: string;
  // The source's credit and licence line for its figures, and the report it
  // names when its address is known.
  credit?: string;
  reportUrl?: string;
  // The summary measure's label (the mean of the source's capped fact-level
  // gaps); null when the measure is withheld (see summaryMeasureWithheld), and
  // then the card shows no bucket bar.
  scoreLabel: string | null;
  // "22 of 726 facts compared", shown alone in place of a withheld summary
  // measure (no coverage percentage beside it).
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

// The one `presentation.kind` bundles write: totals reproduced from a
// published report (a JRC EUROMOD country report's Annex 3), not produced by a
// run of ours.
export const PUBLISHED_TOTALS_KIND = "published_totals";

// The input basis of every EUROMOD-on-EU-SILC figure, verbatim.
export const EUROMOD_ON_SILC_INPUT_BASIS =
  "EUROMOD totals simulated on uprated EU-SILC survey input, not administrative statistics.";

// Shown for reproduced report totals whose source names no survey input.
export const SILC_INCOME_YEAR_NOT_RECORDED = "SILC income year not recorded in this bundle";

export const CC_BY_LICENCE = "CC BY 4.0";
export const CC_BY_4_0_URL = "https://creativecommons.org/licenses/by/4.0/";

// A source's presentation as the dashboard uses it: the bundle's block, plus
// the report's web address when the API adds one (SourcePresentation).
export type ResolvedPresentation = SourcePresentation;

// The published Belgian run: the public dataset's be/latest.json names it,
// and it is the only run under be/ there (both read 2026-11-30). It predates
// `presentation`, and its bundle bytes stay as published.
export const PUBLISHED_BELGIUM_RUN_ID = "evaluation-f28ca06a0b0d2baf13c87f2f";

// The 2025 Belgian report, as the Chronicle package manifest of
// jrc-euromod-be-baseline-statistics-2025 records its address.
const BE_2025_REPORT_URL =
  "https://euromod-web.jrc.ec.europa.eu/sites/default/files/2025-02/Y15_CR_BE_final.pdf";

// One compared figure of a legacy source, as its report prints it, in the
// shape a reported-totals bundle gives each figure: the report cell it was
// read from (with the report's Simulated flag), its system year, and its gap
// tags with the report text they rest on, by the rules in
// integrations/euromod_jrc_2026/tags.yaml. `estimate_basis` is set only where
// the report flags the row Simulated = N. The API merges it into the figure's
// cell (resolve.ts).
export interface LegacyFigure {
  estimate_source: Readonly<EstimateSource>;
  estimate_basis?: string;
  policy_period: string;
  gap_tags: readonly string[];
  tag_evidence: Readonly<TagEvidence>;
  external_survey_based_stated: boolean;
  external_scope_beyond_private_households_stated: boolean;
}

interface LegacySource {
  presentation: Readonly<ResolvedPresentation>;
  // By Chronicle fact key.
  figures: ReadonlyMap<string, Readonly<LegacyFigure>>;
}

function legacyBelgianFigure(
  table: string,
  row: number,
  variable: string,
  simulated: "Y" | "N",
  valuePage: number,
  printedValue: string,
  source: string,
  sourcePage: number,
): LegacyFigure {
  return {
    estimate_source: {
      report_url: BE_2025_REPORT_URL,
      table,
      table_row: row,
      variable,
      simulated,
      pdf_page: valuePage,
      printed_value: printedValue,
      printed_unit: "million national currency per year",
    },
    ...(simulated === "N" ? { estimate_basis: "input_carried" } : {}),
    policy_period: "calendar_year:2023",
    // The report's Source cell names a source and its Comments cell is "-",
    // so those cells state no gap type for the row (the same cells, and the
    // same tags, as these rows in the 2026 report).
    gap_tags: [],
    tag_evidence: { pdf_page: sourcePage, source, comments: "-" },
    external_survey_based_stated: false,
    external_scope_beyond_private_households_stated: false,
  };
}

// The labels of the published Belgian run's EUROMOD source, for that run and
// source ID only, and only while the bundle gives the source no presentation
// of its own. Each value comes from a record of that source or its report:
// - the four compared figures are the run's only euromod_be2025_jrc_silc
//   cells with an estimate (its fact pages on the public dataset), the
//   `a3_*_euromod_2023` rows its checkpoint builder compares
//   (microcosm-be-lineage out/v04b/evaluation/build_source_checkpoints.py,
//   v0.4 basis), so the system year is 2023;
// - the input period is the report's Table 3.1 (PDF page 97): "SILC 2022 -
//   Income Year 2021", database BE_2022_c1;
// - each figure's row, flag and printed value are the report's Tables A3.4
//   and A3.6 (PDF pages 120 and 127), and its Source and Comments cells the
//   "Continued..." blocks of Tables A3.3 and A3.5 (PDF pages 118, 124 and
//   125). The report flags unemployment benefits (bun) Simulated = N, which
//   the bundle's cell, labelled engine_simulated by that builder, does not
//   say; the figure is marked carried from the input.
const LEGACY_SOURCES: ReadonlyMap<string, ReadonlyMap<string, LegacySource>> = new Map([
  [
    PUBLISHED_BELGIUM_RUN_ID,
    new Map([
      [
        "euromod_be2025_jrc_silc",
        {
          presentation: {
            kind: PUBLISHED_TOTALS_KIND,
            input_basis: EUROMOD_ON_SILC_INPUT_BASIS,
            system_year: "2023",
            input_period: "EU-SILC 2022 (BE_2022_c1), income reference year 2021",
            silc_income_year: "2021",
            credit:
              "EUROMOD figures published by the JRC and the Belgian EUROMOD national team in " +
              "EUROMOD Country Report – Belgium 2021–2024, Annex 3 (Publications Office of the " +
              "European Union, 2025). © European Union, 2025, CC BY 4.0. Reproduced from the " +
              "report; we did not run EUROMOD. Changes: rows selected, printed millions of euro " +
              "restated in euro, and each figure compared with a Chronicle fact.",
            report_url: BE_2025_REPORT_URL,
          },
          figures: new Map([
            [
              // National income tax, 2023.
              "ledger.aggregate_fact.v2:e35b8d71102bd58be984a589",
              legacyBelgianFigure("A3.4", 1, "tin_s", "Y", 120, "77,531", "NBB", 118),
            ],
            [
              // Employee social insurance contributions, 2023.
              "ledger.aggregate_fact.v2:7aca74cb9682a09df9fbcb9c",
              legacyBelgianFigure("A3.4", 4, "tscee_s", "Y", 120, "28,861", "NBB", 118),
            ],
            [
              // Child benefits, 2023.
              "ledger.aggregate_fact.v2:d6604366320f01b3dd7b64c4",
              legacyBelgianFigure("A3.6", 14, "bch_s", "Y", 127, "7,454", "NBB", 124),
            ],
            [
              // Unemployment benefits, 2023.
              "ledger.aggregate_fact.v2:efa9548b7a6b3f75a328d879",
              legacyBelgianFigure("A3.6", 20, "bun", "N", 127, "11,706", "RVA", 125),
            ],
          ]),
        },
      ],
    ]),
  ],
]);

function legacySource(runId: unknown, sourceId: unknown): LegacySource | undefined {
  if (typeof runId !== "string" || typeof sourceId !== "string") return undefined;
  return LEGACY_SOURCES.get(runId)?.get(sourceId);
}

// The dashboard's presentation for one source of one published run, if it
// keeps one.
export function legacySourcePresentation(
  runId: unknown,
  sourceId: unknown,
): Readonly<ResolvedPresentation> | undefined {
  return legacySource(runId, sourceId)?.presentation;
}

// The dashboard's record of one compared figure of such a source, if any.
export function legacyFigure(
  runId: unknown,
  sourceId: unknown,
  factKey: unknown,
): Readonly<LegacyFigure> | undefined {
  if (typeof factKey !== "string") return undefined;
  return legacySource(runId, sourceId)?.figures.get(factKey);
}

// A source's presentation: the block the API serves for it (the bundle's own,
// or the dashboard's for a legacy source of a published run, resolve.ts),
// else nothing.
export function sourcePresentation(source: SourceSummary): ResolvedPresentation {
  const own = source.presentation;
  return own != null && typeof own === "object" && !Array.isArray(own) ? own : {};
}

// An https address worth linking; anything else is left out.
export function httpsUrl(value: unknown): string | undefined {
  const text = presentableText(value);
  return text && /^https:\/\//i.test(text) ? text : undefined;
}

// The number of facts a source was compared on: those with a relative gap,
// or every compared fact when the bundle does not count those separately.
export function comparedFactCount(
  score: Pick<SourceScore, "scored" | "relative_error_count">,
): number {
  return score.relative_error_count ?? score.scored;
}

// A source whose figures are totals reproduced from a published report (for
// example EUROMOD on EU-SILC from a JRC country report), as its presentation
// declares with `kind`. An input basis or a credit alone does not make one.
export function isReportedTotalsSource(source: SourceSummary): boolean {
  return sourcePresentation(source).kind === PUBLISHED_TOTALS_KIND;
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
  // The report the credit names, when the dashboard records its address.
  reportUrl?: string;
}

// The input period line of a source's figures: "Input period ..." from its
// presentation, or, for reproduced report totals that name none,
// SILC_INCOME_YEAR_NOT_RECORDED.
export function inputPeriodText(source: SourceSummary): string | undefined {
  const inputPeriod = presentableText(sourcePresentation(source).input_period);
  if (inputPeriod) return `Input period ${inputPeriod}`;
  return isReportedTotalsSource(source) ? SILC_INCOME_YEAR_NOT_RECORDED : undefined;
}

// The lines a source's card shows under its name, from its presentation (see
// sourcePresentation) and the source's model and dataset versions. Each line
// is left out when the presentation gives nothing for it.
export function sourcePresentationLines(source: SourceSummary): SourcePresentationLines {
  const presentation = sourcePresentation(source);
  const systemYear = presentableText(presentation.system_year);
  const modelVersion = presentableText(source.model_version);
  const datasetVersion = presentableText(source.dataset_version);
  const join = (parts: (string | null | undefined)[]) =>
    parts.filter(Boolean).join(" · ") || undefined;
  return {
    inputBasis: presentableText(presentation.input_basis),
    periodsLabel: join([
      systemYear ? `System year ${systemYear}` : null,
      inputPeriodText(source),
    ]),
    versionsLabel: join([
      modelVersion ? `Model ${modelVersion}` : null,
      datasetVersion ? `Dataset ${datasetVersion}` : null,
    ]),
    credit: presentableText(presentation.credit),
    reportUrl: httpsUrl(presentation.report_url),
  };
}

// "JRC and the French EUROMOD national team, CC BY 4.0": the credit each
// figure carries, cut from the source's full credit. A credit worded another
// way is kept whole, so a figure never goes uncredited.
export function shortCredit(credit: unknown): string | undefined {
  const text = presentableText(credit);
  if (!text) return undefined;
  const team = /\bJRC and the (\S+) EUROMOD national team\b/.exec(text);
  if (!team || !text.includes(CC_BY_LICENCE)) return text;
  return `JRC and the ${team[1]} EUROMOD national team, ${CC_BY_LICENCE}`;
}

export interface TextSegment {
  text: string;
  href?: string;
}

// A full credit cut into text and links: "CC BY 4.0" links to the licence,
// and the report's title ("EUROMOD Country Report – France 2022–2025") links
// to the report when its https address is known. A credit that names no
// report title gets a "Report (PDF)" link after it instead.
export function creditSegments(credit: string, reportUrl?: string): TextSegment[] {
  const links: { start: number; end: number; href: string }[] = [];
  const licence = credit.indexOf(CC_BY_LICENCE);
  if (licence >= 0) {
    links.push({ start: licence, end: licence + CC_BY_LICENCE.length, href: CC_BY_4_0_URL });
  }
  const report = httpsUrl(reportUrl);
  const title = report ? /EUROMOD Country Report – [^,(]+?(?=,| Annex|\(|$)/.exec(credit) : null;
  const titleEnd = title ? title.index + title[0].length : -1;
  const overlapsLicence =
    title != null && licence >= 0 && title.index < licence + CC_BY_LICENCE.length && titleEnd > licence;
  if (report && title && !overlapsLicence) {
    links.push({ start: title.index, end: titleEnd, href: report });
  }
  links.sort((left, right) => left.start - right.start);
  const segments: TextSegment[] = [];
  let cursor = 0;
  for (const link of links) {
    if (link.start > cursor) segments.push({ text: credit.slice(cursor, link.start) });
    segments.push({ text: credit.slice(link.start, link.end), href: link.href });
    cursor = link.end;
  }
  if (cursor < credit.length) segments.push({ text: credit.slice(cursor) });
  if (report && !(title && !overlapsLicence)) {
    segments.push({ text: " " }, { text: "Report (PDF)", href: report });
  }
  return segments;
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

// "22 of 726 facts compared": a withheld source's count, shown alone.
function comparedFactsLabel(count: number, universe: number): string {
  if (count === 0) return "No compared facts";
  return `${count.toLocaleString("en-US")} of ${universe.toLocaleString("en-US")} facts compared`;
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

// A reported-totals source publishes no buckets (its card and group cells
// show no bar), so a missing value reads as empty.
function performanceBuckets(
  value: PerformanceBuckets | undefined,
): TargetPerformanceBuckets {
  return {
    withinBounds: value?.within_bounds ?? 0,
    outsideBounds: value?.outside_bounds ?? 0,
    farOutsideBounds: value?.far_outside_bounds ?? 0,
    unavailable: value?.unavailable ?? 0,
    total: value?.total ?? 0,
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
    const buckets = filteredCell ? filteredCell.performance_buckets : source.performance_buckets;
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
      comparedLabel: comparedFactsLabel(comparable, coverageUniverse),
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
      "Source or Comments cell, or a sentence of its text that we record, names a scope, and " +
      "unsourced external where it names no source. A figure reads “The report states no gap " +
      "type” when its Source and Comments cells, and any sentence of the report’s text " +
      "recorded for it, state none of these."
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
