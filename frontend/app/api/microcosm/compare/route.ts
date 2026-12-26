import { NextResponse } from "next/server";

import { requestedCountry } from "@/lib/api/request-country";
import { scrub } from "@policyengine/calibration-tree/latest-artifact";
import { classifyStoredReleaseError } from "@/lib/microcosm/collector-store";
import { loadStoredComparison } from "@/lib/microcosm/stored-staging";

export const revalidate = 21_600;
export const runtime = "nodejs";
export const maxDuration = 300;

export async function GET(request: Request) {
  const url = new URL(request.url);
  const a = url.searchParams.get("a");
  // Empty: the default release's current build. a is required for a real diff.
  const b = url.searchParams.get("b") ?? "";
  const country = requestedCountry(url.searchParams);
  if (country instanceof Response) return country;
  try {
    if (!a) {
      return NextResponse.json(
        { detail: "Provide two releases to compare via ?a=&b=." },
        { status: 400 },
      );
    }
    const comparison = await loadStoredComparison(a, b, revalidate, country);
    return NextResponse.json(scrub(comparison));
  } catch (error) {
    const { status, body } = classifyStoredReleaseError(error);
    return NextResponse.json(body, { status });
  }
}
