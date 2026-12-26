import { BASE_PATH } from "@/lib/base-path";
import {
  isCountryNotConfiguredBody,
  type CountryNotConfiguredBody,
} from "@policyengine/calibration-tree/countries";
import {
  isCurrentBuildNotStoredBody,
  type CurrentBuildNotStoredBody,
} from "@/lib/microcosm/current-build-state";

const EXPLICIT_API_BASE = process.env.NEXT_PUBLIC_API_URL?.trim();

type ParamValue = string | number | boolean | undefined | null | (string | number)[];

// The microcosm data is served by the Next.js API routes, which read live from
// Hugging Face and run on the same origin in dev and prod.
function apiUrl(path: string): URL {
  if (EXPLICIT_API_BASE) return new URL(path, EXPLICIT_API_BASE);
  const origin =
    typeof window === "undefined"
      ? `http://127.0.0.1:${process.env.PORT ?? "3000"}`
      : window.location.origin;
  // Next.js API route handlers live under the app basePath; the native Python
  // function is routed back to root by a rewrite (see next.config.ts), so all
  // API calls resolve through `${origin}${BASE_PATH}/api`.
  return new URL(`${BASE_PATH}/api${path}`, origin);
}

function appendParams(url: URL, params: Record<string, ParamValue>): void {
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== undefined && item !== null) url.searchParams.append(key, String(item));
      }
    } else {
      url.searchParams.set(key, String(value));
    }
  }
}

// A non-OK API response. `notConfigured` is the route's explicit
// not-configured body when the requested country has no configured release,
// and `currentBuildNotStored` its body for a release's current build whose
// tree the collector doesn't hold yet, so views can show either state
// instead of a generic failure.
export class ApiError extends Error {
  readonly status: number;
  readonly notConfigured: CountryNotConfiguredBody | null;
  readonly currentBuildNotStored: CurrentBuildNotStoredBody | null;

  constructor(
    message: string,
    status: number,
    notConfigured: CountryNotConfiguredBody | null,
    currentBuildNotStored: CurrentBuildNotStoredBody | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.notConfigured = notConfigured;
    this.currentBuildNotStored = currentBuildNotStored;
  }
}

export function countryNotConfiguredError(error: unknown): CountryNotConfiguredBody | null {
  return error instanceof ApiError ? error.notConfigured : null;
}

export function currentBuildNotStoredError(error: unknown): CurrentBuildNotStoredBody | null {
  return error instanceof ApiError ? error.currentBuildNotStored : null;
}

// Every query's retry rule: a country without a configured release, or a
// current build whose tree isn't stored yet, is an answer, not a failure, so
// it isn't retried; any other failure is retried twice.
export function retryFailedQuery(failureCount: number, error: unknown): boolean {
  return (
    countryNotConfiguredError(error) == null &&
    currentBuildNotStoredError(error) == null &&
    failureCount < 2
  );
}

export async function apiGet<T>(
  path: string,
  params?: Record<string, ParamValue>,
): Promise<T> {
  const url = apiUrl(path);
  if (params) appendParams(url, params);
  const res = await fetch(url.toString());
  if (!res.ok) {
    const body = await res.text();
    let detail = body;
    let notConfigured: CountryNotConfiguredBody | null = null;
    let currentBuildNotStored: CurrentBuildNotStoredBody | null = null;
    try {
      const parsed = JSON.parse(body);
      if (typeof parsed.detail === "string") detail = parsed.detail;
      if (isCountryNotConfiguredBody(parsed)) notConfigured = parsed;
      if (isCurrentBuildNotStoredBody(parsed)) currentBuildNotStored = parsed;
    } catch {
      // Keep the raw response text.
    }
    if (
      detail.trim().startsWith("<!DOCTYPE html") ||
      detail.trim().startsWith("<html") ||
      detail.includes("__next_error__")
    ) {
      detail = `API error ${res.status}: the server returned an HTML error page instead of JSON.`;
    }
    if (detail.length > 600) detail = `${detail.slice(0, 600)}...`;
    throw new ApiError(
      detail || `API error ${res.status}`,
      res.status,
      notConfigured,
      currentBuildNotStored,
    );
  }
  return res.json();
}
