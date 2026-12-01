import { ArtifactError, CrossDatasetArtifactReader } from "./artifact";
import type { CrossDatasetSummary, FactSort } from "./artifact";
import { httpsUrl, isReportedTotalsSource, sourcePresentation } from "./presentation";
import { resolveFactRows, resolveGroupList, resolveSummary, withheldSourceIds } from "./resolve";

export interface ApiResponse {
  status: number;
  body: unknown;
}

// The report address a source's figures name. The summary needs only the
// manifest and summary.json, so a fact index or fact page that cannot be read
// leaves the source without its report link, never without its summary; the
// facts view still reports the unreadable page.
async function optionalFigureReportUrl(
  reader: CrossDatasetArtifactReader,
  sourceId: string,
): Promise<string | undefined> {
  try {
    return await reader.figureReportUrl(sourceId);
  } catch {
    return undefined;
  }
}

// The summary the API serves (resolve.ts): each source with its resolved
// presentation, a reported-totals source with no summary measures and, when
// its presentation names no report, the report address its figures name.
async function servedSummary(reader: CrossDatasetArtifactReader): Promise<CrossDatasetSummary> {
  const summary = await reader.summary();
  const resolved = resolveSummary(summary);
  const unlinked = resolved.sources.filter(
    (source) => isReportedTotalsSource(source) && !httpsUrl(sourcePresentation(source).report_url),
  );
  if (!unlinked.length) return resolved;
  const figureReportUrls = Object.fromEntries(
    await Promise.all(
      unlinked.map(
        async (source) =>
          [source.source_id, await optionalFigureReportUrl(reader, source.source_id)] as const,
      ),
    ),
  );
  return resolveSummary(summary, figureReportUrls);
}

function clientError(detail: string, status = 400): ApiResponse {
  return { status, body: { detail } };
}

function positiveInteger(value: string | null, fallback: number): number | null {
  if (value == null || value === "") return fallback;
  if (!/^\d+$/.test(value)) return null;
  const result = Number(value);
  return Number.isSafeInteger(result) && result > 0 ? result : null;
}

export async function crossDatasetApiResponse(
  requestUrl: string,
  reader: CrossDatasetArtifactReader,
): Promise<ApiResponse> {
  const params = new URL(requestUrl).searchParams;
  const view = params.get("view") || "summary";
  try {
    if (view === "summary") return { status: 200, body: await servedSummary(reader) };
    if (view === "groups") {
      const document = await reader.groups({
        dimension: params.get("dimension") || undefined,
        source: params.get("source") || undefined,
      });
      const withheld = withheldSourceIds(await reader.summary());
      return {
        status: 200,
        body: { ...document, groups: resolveGroupList(document.groups, withheld) },
      };
    }
    if (view === "source") {
      const sourceId = params.get("source")?.trim();
      if (!sourceId) return clientError("Provide a source via ?source=.");
      const source = await reader.source(sourceId);
      if (!source) return clientError(`Unknown source ${sourceId}.`, 404);
      const summary = await servedSummary(reader);
      return {
        status: 200,
        body: {
          source: summary.sources.find((item) => item.source_id === sourceId) ?? source.source,
          groups: resolveGroupList(source.groups, withheldSourceIds(await reader.summary())),
        },
      };
    }
    if (view === "facts") {
      const page = positiveInteger(params.get("page"), 1);
      const pageSize = positiveInteger(params.get("page_size"), 100);
      if (page == null) return clientError("page must be a positive integer.");
      if (pageSize == null || pageSize > 250) {
        return clientError("page_size must be between 1 and 250.");
      }
      const sort = params.get("sort") || "fact_key";
      if (!["fact_key", "label", "error_desc"].includes(sort)) {
        return clientError("sort must be fact_key, label, or error_desc.");
      }
      if (sort === "error_desc" && !params.get("source")) {
        return clientError("error_desc sorting requires ?source=.");
      }
      if (
        (params.get("status") || params.get("period_treatment") || params.get("calibration_exposure")) &&
        !params.get("source")
      ) {
        return clientError(
          "Filtering by status, period_treatment, or calibration_exposure also requires ?source=.",
        );
      }
      const factsPage = await reader.facts({
        page,
        pageSize,
        source: params.get("source") || undefined,
        status: params.get("status") || undefined,
        chronicleSource: params.get("ledger_source") || undefined,
        measure: params.get("measure") || undefined,
        period: params.get("period") || undefined,
        geography: params.get("geography") || undefined,
        periodTreatment: params.get("period_treatment") || undefined,
        calibrationExposure: params.get("calibration_exposure") || undefined,
        search: params.get("search") || undefined,
        sort: sort as FactSort,
      });
      return {
        status: 200,
        body: { ...factsPage, rows: resolveFactRows(factsPage.rows, await reader.summary()) },
      };
    }
    if (view === "fact") {
      const factKey = params.get("fact_key")?.trim();
      if (!factKey) return clientError("Provide a fact via ?fact_key=.");
      const fact = await reader.fact(factKey);
      if (!fact) return clientError(`Unknown fact ${factKey}.`, 404);
      const [served] = resolveFactRows([fact], await reader.summary());
      return { status: 200, body: { fact: served } };
    }
    return clientError(`Unknown Cross-dataset view ${view}.`);
  } catch (error) {
    if (error instanceof RangeError) return clientError(error.message);
    if (error instanceof ArtifactError) {
      return {
        status: 503,
        body: { detail: error.message, artifact_error: error.code },
      };
    }
    throw error;
  }
}
