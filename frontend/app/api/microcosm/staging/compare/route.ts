import { NextResponse } from "next/server";

import { requestedCountry } from "@/lib/api/request-country";
import { hasCapability, type MicrocosmCountry } from "@policyengine/calibration-tree/countries";
import {
  scrub,
} from "@policyengine/calibration-tree/latest-artifact";
import { classifyStoredReleaseError } from "@/lib/microcosm/collector-store";
import {
  loadStoredStagingComparison,
  resolveStoredStagingComparisonRelease,
  type StoredStagingComparisonRelease,
} from "@/lib/microcosm/stored-staging";

type StagingComparison = Awaited<ReturnType<typeof loadStoredStagingComparison>>;

export const dynamic = "force-dynamic";
export const revalidate = 0;
export const runtime = "nodejs";
export const maxDuration = 300;

export interface StagingCompareRouteDependencies {
  resolveComparisonRelease(
    runId: string,
    country: MicrocosmCountry,
  ): Promise<StoredStagingComparisonRelease>;
  loadComparison(
    runId: string,
    releaseId: string,
    revalidate: number,
    country: MicrocosmCountry,
  ): Promise<StagingComparison>;
}

export function createStagingCompareHandler(
  dependencies: StagingCompareRouteDependencies = {
    resolveComparisonRelease: resolveStoredStagingComparisonRelease,
    loadComparison: loadStoredStagingComparison,
  },
) {
  return async function GET(request: Request) {
    const url = new URL(request.url);
    const country = requestedCountry(url.searchParams);
    if (country instanceof Response) return country;
    const runId = url.searchParams.get("run")?.trim();
    let release = url.searchParams.get("release")?.trim() ?? "";
    if (!runId && hasCapability(country, "staging")) {
      return NextResponse.json({ detail: "Provide a staging run id via ?run=." }, { status: 400 });
    }
    try {
      // No release: the current build the run is compared with, from the
      // stored releases.json (the local-area release's for a local-area
      // candidate, the default release's for any other). The answer names
      // it; it is null when the request named the release.
      let comparisonRelease: StoredStagingComparisonRelease | null = null;
      if (!release && hasCapability(country, "staging")) {
        comparisonRelease = await dependencies.resolveComparisonRelease(runId ?? "", country);
        release = comparisonRelease.release_id;
      }
      const comparison = await dependencies.loadComparison(runId ?? "", release, revalidate, country);
      return NextResponse.json(
        scrub({ ...comparison, comparison_release: comparisonRelease }),
        { headers: { "Cache-Control": "no-store" } },
      );
    } catch (error) {
      const { status, body } = classifyStoredReleaseError(error);
      return NextResponse.json(body, { status, headers: { "Cache-Control": "no-store" } });
    }
  };
}

export const GET = createStagingCompareHandler();
