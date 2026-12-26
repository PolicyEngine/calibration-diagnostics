import { NextResponse } from "next/server";

import {
  countryNotConfiguredResponse,
  requiredCountry,
} from "@/lib/api/request-country";
import { withBasePath } from "@/lib/base-path";
import { getCalibrationTreeBlob } from "@policyengine/calibration-tree/calibration-tree-blob";
import { immutableCalibrationTreePartResponse } from "@/lib/microcosm/calibration-tree-http";
import {
  isCalibrationTreePart,
  isSha256,
  type CalibrationTreePart,
} from "@policyengine/calibration-tree/calibration-tree-artifact";
import { CountryNotConfiguredError } from "@policyengine/calibration-tree/countries";
import {
  classifyStoredReleaseError,
  CurrentBuildNotStoredError,
  resolveStoredRelease,
  StoredReleaseNotFoundError,
} from "@/lib/microcosm/collector-store";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 300;

const IMMUTABLE_CACHE_HEADERS = {
  "Cache-Control": "public, max-age=31536000, immutable",
  "Vercel-CDN-Cache-Control": "public, max-age=31536000",
  "X-Content-Type-Options": "nosniff",
};

const ALIAS_CACHE_HEADERS = {
  "Cache-Control": "public, max-age=0, must-revalidate",
  "Vercel-CDN-Cache-Control": "public, max-age=60, stale-if-error=86400",
};

function partParameter(url: URL): CalibrationTreePart | null {
  const value = url.searchParams.get("part");
  return value && isCalibrationTreePart(value) ? value : null;
}

export interface CalibrationTreeRouteDependencies {
  getBlob: typeof getCalibrationTreeBlob;
  resolveRelease: typeof resolveStoredRelease;
}

export function createCalibrationTreeHandler(
  dependencies: CalibrationTreeRouteDependencies = {
    getBlob: getCalibrationTreeBlob,
    resolveRelease: resolveStoredRelease,
  },
) {
  return async function GET(request: Request) {
    const url = new URL(request.url);
    const country = requiredCountry(url.searchParams);
    if (country instanceof Response) return country;
    const part = partParameter(url);
    if (!part) {
      return NextResponse.json(
        { detail: "A valid calibration tree part is required." },
        { status: 400 },
      );
    }
    const release = url.searchParams.get("release");
    const build = url.searchParams.get("build");
    if (release && build) {
      return NextResponse.json(
        { detail: "Specify either release or build, not both." },
        { status: 400 },
      );
    }

    if (!build) {
      try {
        // Empty: the default release's current build. A release name is its
        // current build, from the stored releases.json.
        const location = await dependencies.resolveRelease(country, release ?? "");
        const destination = new URL(
          withBasePath("/api/microcosm/tree"),
          url.origin,
        );
        destination.search = url.search;
        destination.searchParams.delete("release");
        destination.searchParams.set("build", location.buildArtifactId);
        return new NextResponse(null, {
          status: 307,
          headers: {
            ...ALIAS_CACHE_HEADERS,
            Location: `${destination.pathname}${destination.search}`,
            "X-Microcosm-Release": location.releaseId,
            "X-HF-Commit": location.hfCommitSha,
            "X-Calibration-Build": location.buildArtifactId,
          },
        });
      } catch (error) {
        if (error instanceof CountryNotConfiguredError) {
          return countryNotConfiguredResponse(error);
        }
        if (error instanceof CurrentBuildNotStoredError) {
          const { status, body } = classifyStoredReleaseError(error);
          return NextResponse.json(body, {
            status,
            headers: { "Cache-Control": "no-store" },
          });
        }
        console.error("Calibration release resolution failed:", error);
        const missing =
          error instanceof StoredReleaseNotFoundError ||
          (release &&
            error instanceof Error &&
            error.message.includes("was not found"));
        return NextResponse.json(
          {
            detail: missing
              ? "Calibration release was not found."
              : "Calibration release is unavailable.",
          },
          {
            status: missing ? 404 : 503,
            headers: { "Cache-Control": "no-store" },
          },
        );
      }
    }

    if (!isSha256(build)) {
      return NextResponse.json(
        { detail: "Invalid calibration build artifact id." },
        { status: 400 },
      );
    }
    try {
      const result = await dependencies.getBlob({
        country,
        buildArtifactId: build,
        part,
        ifNoneMatch: request.headers.get("if-none-match") ?? undefined,
      });
      if (!result) {
        return NextResponse.json(
          { detail: "Calibration tree has not been published." },
          { status: 404, headers: { "Cache-Control": "no-store" } },
        );
      }
      const headers = {
        ...IMMUTABLE_CACHE_HEADERS,
        ETag: result.blob.etag,
        "X-Calibration-Build": build,
      };
      if (result.statusCode === 304) {
        return new NextResponse(null, { status: 304, headers });
      }
      return immutableCalibrationTreePartResponse(request, result, headers);
    } catch (error) {
      console.error("Calibration tree Blob read failed:", error);
      return NextResponse.json(
        { detail: "Calibration tree storage is unavailable." },
        { status: 503, headers: { "Cache-Control": "no-store" } },
      );
    }
  };
}

export const GET = createCalibrationTreeHandler();
