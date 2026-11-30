import type {
  CrossDatasetFact,
  CrossDatasetGroup,
  CrossDatasetGroupsDocument,
  CrossDatasetSummary,
  FactSourceCell,
  SourcePresentation,
  SourceSummary,
} from "./artifact";
import {
  PUBLISHED_TOTALS_KIND,
  httpsUrl,
  legacyFigure,
  legacySourcePresentation,
} from "./presentation";

// What the Cross-dataset API serves, built from the bundle as read (the
// bundle's bytes never change). Each source gets its resolved presentation:
// the bundle's own block, or, for a legacy source of a published run whose
// bundle gives it none, the dashboard's record (presentation.ts). A source
// whose resolved kind is published_totals (reported totals, each figure
// compared on its own) is served with no display score, mean gap or
// performance buckets, in the summary and in every group, as a bundle built
// with `kind` already publishes it; its presentation carries the report's
// https address when its figures name one.

function isRecord(value: unknown): value is Record<string, unknown> {
  return value != null && typeof value === "object" && !Array.isArray(value);
}

// The bundle's own presentation block, when it is an object.
function ownPresentation(source: SourceSummary): SourcePresentation | undefined {
  return isRecord(source.presentation) ? source.presentation : undefined;
}

// The dashboard's presentation for a source, when the bundle gives the source
// none of its own and the dashboard keeps one for that run and source ID.
function dashboardPresentation(
  runId: string,
  source: SourceSummary,
): SourcePresentation | undefined {
  return ownPresentation(source) ? undefined : legacySourcePresentation(runId, source.source_id);
}

function resolveSource(
  runId: string,
  source: SourceSummary,
  figureReportUrl: string | undefined,
): SourceSummary {
  const presentation = ownPresentation(source) ?? dashboardPresentation(runId, source);
  if (presentation?.kind !== PUBLISHED_TOTALS_KIND) return source;
  const reportUrl = httpsUrl(presentation.report_url) ?? httpsUrl(figureReportUrl);
  // The served source keeps every other field, including its counts.
  const { performance_buckets: _withheld, ...rest } = source;
  return {
    ...rest,
    presentation: reportUrl ? { ...presentation, report_url: reportUrl } : { ...presentation },
    score: { ...source.score, display_score: null, loss: null },
  };
}

// The summary as the API serves it. `figureReportUrls` maps a source ID to
// the report address its figures name (CrossDatasetArtifactReader
// .figureReportUrl), used when the source's presentation names none.
export function resolveSummary(
  summary: CrossDatasetSummary,
  figureReportUrls: Readonly<Record<string, string | undefined>> = {},
): CrossDatasetSummary {
  return {
    ...summary,
    sources: summary.sources.map((source) =>
      resolveSource(
        summary.run_id,
        source,
        Object.prototype.hasOwnProperty.call(figureReportUrls, source.source_id)
          ? figureReportUrls[source.source_id]
          : undefined,
      ),
    ),
  };
}

// The IDs of the sources whose summary measures the API withholds: those
// whose resolved presentation kind is published_totals.
export function withheldSourceIds(summary: CrossDatasetSummary): Set<string> {
  return new Set(
    summary.sources
      .filter((source) => {
        const presentation =
          ownPresentation(source) ?? dashboardPresentation(summary.run_id, source);
        return presentation?.kind === PUBLISHED_TOTALS_KIND;
      })
      .map((source) => source.source_id),
  );
}

// Groups as the API serves them: a withheld source's cell keeps its counts
// and reasons, with no display score, mean gap or performance buckets.
export function resolveGroupList(
  groups: readonly CrossDatasetGroup[],
  withheld: ReadonlySet<string>,
): CrossDatasetGroup[] {
  if (!withheld.size) return [...groups];
  return groups.map((group) => {
    if (!Object.keys(group.sources).some((sourceId) => withheld.has(sourceId))) return group;
    return {
      ...group,
      sources: Object.fromEntries(
        Object.entries(group.sources).map(([sourceId, cell]) => {
          if (!withheld.has(sourceId)) return [sourceId, cell];
          const { display_score: _score, loss: _loss, performance_buckets: _buckets, ...rest } =
            cell;
          return [sourceId, rest];
        }),
      ),
    };
  });
}

export function resolveGroups(
  document: CrossDatasetGroupsDocument,
  withheld: ReadonlySet<string>,
): CrossDatasetGroupsDocument {
  return { ...document, groups: resolveGroupList(document.groups, withheld) };
}

// One figure's cell with the dashboard's record of it merged in, when the
// cell has an estimate: the figure labels a reported-totals bundle writes on
// each figure (input basis, credit, SILC income year, system year), the
// report cell it was read from, and its gap tags with their report text. The
// bundle's own fields win, except `estimate_basis` where the report flags the
// row Simulated = N.
function resolveLegacyCell(
  cell: FactSourceCell,
  presentation: SourcePresentation,
  figure: NonNullable<ReturnType<typeof legacyFigure>>,
): FactSourceCell {
  if (cell.execution_method == null || cell.execution_method === "none") return cell;
  const labels: Partial<FactSourceCell> = {};
  if (presentation.input_basis) labels.input_basis = presentation.input_basis;
  if (presentation.credit) labels.credit = presentation.credit;
  if (presentation.silc_income_year) labels.silc_income_year = presentation.silc_income_year;
  return {
    ...labels,
    policy_period: figure.policy_period,
    estimate_source: { ...figure.estimate_source },
    gap_tags: [...figure.gap_tags],
    tag_evidence: { ...figure.tag_evidence },
    external_survey_based_stated: figure.external_survey_based_stated,
    external_scope_beyond_private_households_stated:
      figure.external_scope_beyond_private_households_stated,
    ...cell,
    ...(figure.estimate_basis ? { estimate_basis: figure.estimate_basis } : {}),
  };
}

// Fact rows as the API serves them, given the bundle's summary as read: the
// figures of a legacy source of a published run gain the dashboard's record
// of them. Every other cell, and every row of any other run, is unchanged.
export function resolveFactRows(
  rows: readonly CrossDatasetFact[],
  summary: CrossDatasetSummary,
): CrossDatasetFact[] {
  const legacy = summary.sources.flatMap((source) => {
    const presentation = dashboardPresentation(summary.run_id, source);
    return presentation ? [{ sourceId: source.source_id, presentation }] : [];
  });
  if (!legacy.length) return [...rows];
  return rows.map((row) => {
    let sources: Record<string, FactSourceCell> | undefined;
    for (const { sourceId, presentation } of legacy) {
      const cell = row.sources[sourceId];
      const figure = legacyFigure(summary.run_id, sourceId, row.fact_key);
      if (!cell || !figure) continue;
      sources ??= { ...row.sources };
      sources[sourceId] = resolveLegacyCell(cell, presentation, figure);
    }
    return sources ? { ...row, sources } : row;
  });
}
