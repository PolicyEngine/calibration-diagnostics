import { NextResponse } from "next/server";

import { requestedCountry } from "@/lib/api/request-country";
import { calibrationTreeRequestState } from "@/lib/microcosm/calibration-tree-request";
import { scrub } from "@policyengine/calibration-tree/latest-artifact";
import { classifyStoredReleaseError } from "@/lib/microcosm/collector-store";
import { isSha256 } from "@policyengine/calibration-tree/calibration-tree-artifact";
import {
  loadStoredStagingTargetChangeDataset,
  loadStoredStagingTargetChangeDatasetFromBuild,
} from "@/lib/microcosm/stored-staging";
import type { TargetChangeMode } from "@policyengine/calibration-tree/target-change";
import { buildTargetChangeTree } from "@/lib/microcosm/target-change-tree";

export const dynamic = "force-dynamic";
export const revalidate = 0;
export const runtime = "nodejs";
export const maxDuration = 300;

export interface StagingTargetChangeTreeRouteDependencies {
  loadReleaseDataset: typeof loadStoredStagingTargetChangeDataset;
  loadBuildDataset: typeof loadStoredStagingTargetChangeDatasetFromBuild;
}

export function createStagingTargetChangeTreeHandler(
  dependencies: StagingTargetChangeTreeRouteDependencies = {
    loadReleaseDataset: loadStoredStagingTargetChangeDataset,
    loadBuildDataset: loadStoredStagingTargetChangeDatasetFromBuild,
  },
) {
  return async function GET(request: Request) {
    const params = new URL(request.url).searchParams;
    const country = requestedCountry(params);
    if (country instanceof Response) return country;
    const runId = params.get("run")?.trim();
    const releaseId = params.get("release")?.trim();
    const currentBuildArtifactId = params.get("build")?.trim();
    const requestedMode = params.get("mode")?.trim() || "reported";
    if (!runId) {
      return NextResponse.json(
        { detail: "Provide a staging run id via ?run=." },
        { status: 400 },
      );
    }
    if (releaseId && currentBuildArtifactId) {
      return NextResponse.json(
        { detail: "Specify either a current release or a current build, not both." },
        { status: 400 },
      );
    }
    if (
      (!releaseId && !currentBuildArtifactId) ||
      (currentBuildArtifactId != null && !isSha256(currentBuildArtifactId))
    ) {
      return NextResponse.json(
        { detail: "Provide an exact current release id or build artifact id." },
        { status: 400 },
      );
    }
    if (requestedMode !== "reported" && requestedMode !== "shared") {
      return NextResponse.json(
        { detail: "Comparison mode must be reported or shared." },
        { status: 400 },
      );
    }
    const mode = requestedMode as TargetChangeMode;
    try {
      const dataset = currentBuildArtifactId
        ? await dependencies.loadBuildDataset(
            runId,
            currentBuildArtifactId,
            country,
          )
        : await dependencies.loadReleaseDataset(runId, releaseId!, country);
      if (!dataset) {
        return NextResponse.json(
          {
            available: false,
            reason: "This staging run has not uploaded calibration diagnostics yet.",
          },
          { headers: { "Cache-Control": "no-store" } },
        );
      }
      return NextResponse.json(
        scrub(
          buildTargetChangeTree(
            dataset,
            calibrationTreeRequestState(params),
            mode,
          ),
        ),
        { headers: { "Cache-Control": "no-store" } },
      );
    } catch (error) {
      const { status, body } = classifyStoredReleaseError(error);
      return NextResponse.json(body, { status });
    }
  };
}

export const GET = createStagingTargetChangeTreeHandler();
