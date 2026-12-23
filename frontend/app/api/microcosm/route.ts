import { NextResponse } from "next/server";
import { requestedCountry } from "@/lib/api/request-country";
import { withBasePath } from "@/lib/base-path";

import {
  asObject,
  hfResolveUrl,
  latestMicrocosmCalibrationHighlights,
  latestMicrocosmCalibrationSummary,
  microcosmRepo,
  scrub,
} from "@policyengine/calibration-tree/latest-artifact";
import {
  classifyStoredReleaseError,
  loadStoredBuildResult,
  loadStoredReleaseBuild,
} from "@/lib/microcosm/collector-store";

export const revalidate = 21_600;
export const runtime = "nodejs";
export const maxDuration = 300;

interface MicrocosmRouteDependencies {
  loadRelease: typeof loadStoredReleaseBuild;
  loadBuildResult: typeof loadStoredBuildResult;
}

export function createMicrocosmHandler(
  dependencies: MicrocosmRouteDependencies = {
    loadRelease: loadStoredReleaseBuild,
    loadBuildResult: loadStoredBuildResult,
  },
) {
  return async function GET(request: Request) {
    const params = new URL(request.url).searchParams;
    // Empty: the default release's current build.
    const release = params.get("release") ?? "";
    const country = requestedCountry(params);
    if (country instanceof Response) return country;
    try {
      const { calibration: cal, requested, location } = await dependencies.loadRelease(
        release,
        revalidate,
        country,
      );
      // An empty request or a release name: the build releases.json names
      // current, resolved on this request.
      const isCurrentRequest = !release || release === requested?.release;
      const currentRelease = requested?.current ? requested.release : null;
      const result = location
        ? await dependencies.loadBuildResult(country, location)
        : {
            verification: null,
            verification_problem: null,
            promotion: null,
            promotion_problem: null,
          };
      const calibration = latestMicrocosmCalibrationSummary(cal);
      const highlights = latestMicrocosmCalibrationHighlights(cal, 15);
      const prefix = `releases/${cal.release_directory ?? cal.release_id}`;
      const sourceUrl = (path: string) =>
        hfResolveUrl(path, country, cal.hf_commit_sha ?? undefined);
      return NextResponse.json(
        scrub({
          source_repo: microcosmRepo(country),
          repo_type: "dataset",
          revision: cal.hf_commit_sha,
          source:
            cal.source === "local_filesystem"
              ? "local_filesystem"
              : "huggingface_immutable",
          selection_mode: isCurrentRequest
            ? "release_record"
            : "historical_release_tag",
          release_id: cal.release_id,
          current_release: currentRelease,
          updated_at: cal.updated_at,
          source_artifacts:
            cal.source === "local_filesystem"
              ? []
              : [
                  ...(isCurrentRequest
                    ? [{
                        name: "releases_record",
                        path: "releases.json",
                        url: new URL(
                          withBasePath(`/api/microcosm/releases?country=${country}`),
                          request.url,
                        ).toString(),
                      }]
                    : []),
                  { name: "build_manifest", path: `${prefix}/build_manifest.json`, url: sourceUrl(`${prefix}/build_manifest.json`) },
                  { name: "release_manifest", path: `${prefix}/release_manifest.json`, url: sourceUrl(`${prefix}/release_manifest.json`) },
                  { name: "calibration_diagnostics", path: `${prefix}/calibration_diagnostics.json`, url: sourceUrl(`${prefix}/calibration_diagnostics.json`) },
                  { name: "demographics", path: `${prefix}/demographics.json`, url: sourceUrl(`${prefix}/demographics.json`) },
                ],
          limitations: [
            cal.source === "local_filesystem"
              ? "This page reads the configured local calibration artifacts."
              : isCurrentRequest
                ? `This page resolves ${release ? `release ${release}'s` : "the default release's"} current build through ${microcosmRepo(country)}'s releases.json, then reads the collector's copies of that build's files at immutable commit ${cal.hf_commit_sha}.`
                : `This page resolves release ${cal.release_id} to immutable Hugging Face commit ${cal.hf_commit_sha} and reads the collector's copies of its files.`,
            "Loss values are the calibrator's own metric for this release; their scale is not comparable across releases that calibrate to different target surfaces.",
          ],
          build_manifest: cal.build_manifest,
          release_manifest: cal.release_manifest,
          gates: asObject(cal.build_manifest.gates),
          verification: result.verification,
          verification_problem: result.verification_problem,
          promotion: result.promotion,
          promotion_problem: result.promotion_problem,
          calibration,
          highlights,
        }),
      );
    } catch (error) {
      const { status, body } = classifyStoredReleaseError(error);
      return NextResponse.json(body, { status });
    }
  };
}

export const GET = createMicrocosmHandler();
