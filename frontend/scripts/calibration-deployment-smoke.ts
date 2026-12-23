import { parseArgs } from "node:util";

import {
  hasCapability,
  isCountry,
  isCountryNotConfiguredBody,
  selectableCountries,
  type MicrocosmCountry,
} from "@policyengine/calibration-tree/countries";

// Relative: the deploy job runs this script from the repository root.
import { isCurrentBuildNotStoredBody } from "../lib/microcosm/current-build-state";

type JsonObject = Record<string, unknown>;
type Fetcher = (url: string | URL, init?: RequestInit) => Promise<Response>;
const RETRY_BACKOFF_MS = [1000, 2000];

interface CalibrationDeploymentOptions {
  // The mounted dashboard root, e.g. https://candidate.vercel.app/calibration/dashboard.
  url: string;
  bypassSecret?: string;
  fetcher?: Fetcher;
  sleep?: (milliseconds: number) => Promise<void>;
}

interface CalibrationDeploymentReceipt {
  country: MicrocosmCountry;
  releaseId: string;
  stagingChecked: boolean;
  /** False when the default release's current build has no stored tree yet. */
  treeStored: boolean;
}

function record(value: unknown, label: string): JsonObject {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${label} must be a JSON object.`);
  }
  return value as JsonObject;
}

async function errorDetail(
  response: Response,
  options: CalibrationDeploymentOptions,
): Promise<string> {
  if (!response.headers.get("content-type")?.includes("application/json"))
    return "";
  try {
    const body: unknown = await response.json();
    if (!body || typeof body !== "object" || Array.isArray(body)) return "";
    const rawDetail = (body as JsonObject).detail;
    if (typeof rawDetail !== "string") return "";
    let detail = rawDetail;
    const credentials = [
      options.bypassSecret,
      ...Object.entries(process.env)
        .filter(([name]) => /(?:TOKEN|SECRET|KEY)$/.test(name))
        .map(([, value]) => value),
    ];
    for (const credential of credentials) {
      if (credential) detail = detail.split(credential).join("[redacted]");
    }
    return detail
      .replace(/\bhf_[A-Za-z0-9_-]+\b/g, "[redacted]")
      .replace(/\bBearer\s+\S+/gi, "[redacted]")
      .replace(/[\u0000-\u001f\u007f]/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 200);
  } catch {
    // Invalid/HTML error responses must not interfere with 5xx retries.
    return "";
  }
}

async function requestJson(
  options: CalibrationDeploymentOptions,
  path: string,
  country: string,
  label: string,
  expectedStatus: number | readonly number[] = 200,
): Promise<JsonObject> {
  const expectedStatuses = typeof expectedStatus === "number"
    ? [expectedStatus]
    : expectedStatus;
  const url = new URL(options.url);
  if (url.username || url.password || url.search || url.hash) {
    throw new Error(
      "Use a dashboard root URL without credentials, query, or fragment.",
    );
  }
  url.pathname = `${url.pathname.replace(/\/$/, "")}/api/microcosm${path}`;
  url.searchParams.set("country", country);
  const fetcher = options.fetcher ?? ((input, init) => fetch(input, init));
  const sleep =
    options.sleep ??
    ((milliseconds) =>
      new Promise<void>((resolve) => setTimeout(resolve, milliseconds)));
  for (let attempt = 0; attempt <= RETRY_BACKOFF_MS.length; attempt += 1) {
    let response: Response;
    try {
      response = await fetcher(url, {
        headers: options.bypassSecret
          ? { "x-vercel-protection-bypass": options.bypassSecret }
          : {},
        cache: "no-store",
        // Never forward a preview's bypass credential to a redirect destination.
        redirect: "error",
        signal: AbortSignal.timeout(60_000),
      });
    } catch {
      if (attempt < RETRY_BACKOFF_MS.length) {
        await sleep(RETRY_BACKOFF_MS[attempt]);
        continue;
      }
      // Fetch exceptions can contain credentials or arbitrary response text.
      throw new Error(
        `${country} ${label} failed after 3 attempts due to a network error.`,
      );
    }
    if (
      response.status >= 500 &&
      response.status <= 599 &&
      attempt < RETRY_BACKOFF_MS.length
    ) {
      await sleep(RETRY_BACKOFF_MS[attempt]);
      continue;
    }
    if (!expectedStatuses.includes(response.status)) {
      const detail = await errorDetail(response, options);
      throw new Error(
        `${country} ${label} returned HTTP ${response.status}${detail ? `: ${detail}` : "."}`,
      );
    }
    if (!response.headers.get("content-type")?.includes("application/json")) {
      throw new Error(`${country} ${label} did not return JSON.`);
    }
    let body: unknown;
    try {
      body = await response.json();
    } catch (error) {
      if (error instanceof SyntaxError) {
        throw new Error(`${country} ${label} did not return valid JSON.`);
      }
      if (attempt < RETRY_BACKOFF_MS.length) {
        await sleep(RETRY_BACKOFF_MS[attempt]);
        continue;
      }
      throw new Error(
        `${country} ${label} failed after 3 attempts due to a network error.`,
      );
    }
    return record(body, `${country} ${label}`);
  }
  throw new Error(`${country} ${label} exceeded its request attempts.`);
}

export async function verifyCalibrationDeployment(
  options: CalibrationDeploymentOptions,
): Promise<CalibrationDeploymentReceipt[]> {
  const receipts: CalibrationDeploymentReceipt[] = [];
  // The registry defines supported countries, including private releases;
  // adding a country automatically extends deployment qualification.
  for (const country of selectableCountries()) {
    if (!hasCapability(country, "calibration")) continue;
    // 409: the default release's current build has no stored tree yet, which
    // passes only when the inventory names that build as that current build.
    let summary = await requestJson(
      options,
      "",
      country,
      "calibration summary",
      [200, 409],
    );
    if (isCurrentBuildNotStoredBody(summary)) {
      const releaseId = summary.release_id;
      const inventory = await requestJson(
        options,
        "/releases",
        country,
        "release inventory",
      );
      const currentBuilds = inventory.current_builds;
      const current = Array.isArray(currentBuilds)
        ? currentBuilds
            .map((entry: unknown) => record(entry, `${country} release inventory current build`))
            .find((entry) => entry.release_id === releaseId && entry.is_default === true)
        : undefined;
      if (
        summary.country !== country ||
        inventory.default_release_id !== releaseId ||
        inventory.latest_release_id !== releaseId ||
        !current
      ) {
        throw new Error(
          `${country} release inventory does not name ${releaseId}, whose tree isn't stored yet, ` +
            "as its default release's current build.",
        );
      }
      if (current.build_artifact_id === null) {
        const stagingChecked = await verifyStaging(options, country);
        receipts.push({ country, releaseId, stagingChecked, treeStored: false });
        continue;
      }
      // The collector stored the tree between the two requests: check the
      // build as a stored one.
      summary = await requestJson(options, "", country, "calibration summary");
    }
    const calibration = record(
      summary.calibration,
      `${country} calibration summary`,
    );
    const identity = record(
      calibration.country,
      `${country} calibration summary country`,
    );
    const releaseId = summary.release_id;
    if (
      typeof releaseId !== "string" ||
      !releaseId.trim() ||
      calibration.available !== true ||
      identity.code !== country ||
      typeof calibration.total_targets !== "number" ||
      !Number.isSafeInteger(calibration.total_targets) ||
      calibration.total_targets <= 0
    ) {
      throw new Error(
        `${country} calibration summary is unavailable or inconsistent.`,
      );
    }

    const inventory = await requestJson(
      options,
      "/releases",
      country,
      "release inventory",
    );
    const releases = inventory.releases;
    if (
      inventory.default_release_id !== releaseId ||
      inventory.latest_release_id !== releaseId ||
      !Array.isArray(releases) ||
      !releases.some((entry: unknown) => {
        const release = record(entry, `${country} release inventory entry`);
        return (
          release.release_id === releaseId && release.has_calibration === true
        );
      })
    ) {
      throw new Error(
        `${country} release inventory does not contain its selected release.`,
      );
    }

    const stagingChecked = await verifyStaging(options, country);
    receipts.push({ country, releaseId, stagingChecked, treeStored: true });
  }
  return receipts;
}

// A country with staging must list its staging runs. Whether it was checked.
async function verifyStaging(
  options: CalibrationDeploymentOptions,
  country: MicrocosmCountry,
): Promise<boolean> {
  if (!hasCapability(country, "staging")) return false;
  const staging = await requestJson(
    options,
    "/staging/runs",
    country,
    "staging inventory",
  );
  // The staging route returns 200 for unavailable private repositories.
  if (staging.available !== true || !Array.isArray(staging.runs)) {
    throw new Error(`${country} staging is unavailable.`);
  }
  return true;
}

// The first two-letter code no registration uses.
export function unregisteredCountryCode(): string {
  const letters = "xyzqabcdefghijklmnoprstuvw";
  for (const first of letters) {
    for (const second of letters) {
      const code = `${first}${second}`;
      if (!isCountry(code)) return code;
    }
  }
  throw new Error("Every two-letter country code is registered.");
}

// A country with no configured release must be refused as not configured,
// never answered with another country's release (on 2026-10-20 production
// answered ?country=nz with the US release).
export async function verifyUnconfiguredCountryRefused(
  options: CalibrationDeploymentOptions,
): Promise<string> {
  const code = unregisteredCountryCode();
  const body = await requestJson(
    options,
    "",
    code,
    "calibration summary for an unregistered country",
    404,
  );
  if (!isCountryNotConfiguredBody(body) || body.requested_country !== code) {
    throw new Error(
      `${code} calibration summary for an unregistered country is not a not-configured response.`,
    );
  }
  return code;
}

if (import.meta.main) {
  try {
    const { values } = parseArgs({
      options: {
        url: { type: "string" },
        "vercel-bypass-secret": { type: "string" },
      },
    });
    if (!values.url)
      throw new Error("--url must name the mounted dashboard root.");
    const receipts = await verifyCalibrationDeployment({
      url: values.url,
      bypassSecret: values["vercel-bypass-secret"],
    });
    for (const receipt of receipts) {
      console.log(
        receipt.treeStored
          ? `Validated ${receipt.country} calibration release ${receipt.releaseId}`
          : `Validated ${receipt.country} calibration release ${receipt.releaseId} (no stored calibration tree yet)`,
      );
    }
    const refused = await verifyUnconfiguredCountryRefused({
      url: values.url,
      bypassSecret: values["vercel-bypass-secret"],
    });
    console.log(`Validated that unregistered country ${refused} is not configured`);
  } catch (error) {
    console.error(
      error instanceof Error
        ? error.message
        : "Calibration qualification failed.",
    );
    process.exitCode = 1;
  }
}
