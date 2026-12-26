// The collector's calibration tree store, which the release and staging
// calibration views read instead of Hugging Face. The collector keeps there,
// beside each build's tree:
//
// - a copy of each build's original files, by build ID
//   (`calibration-tree-sources/<country>/<build ID>/`);
// - a copy of each country's `releases.json`;
// - copies of the files of every run in the country's staging repository
//   (`staging-run-files/<country>/`).
//
// The readers here give the answers the package's Hugging Face readers give
// for the same files: they read the copies and pass them to the same package
// functions. Nothing here reads Hugging Face. A copy the store does not hold
// is reported as missing; it is never fetched from Hugging Face instead.
import { get } from "@vercel/blob";

import {
  calibrationReleaseFromManifest,
  isReleaseId,
  type CalibrationReleaseLocation,
} from "@policyengine/calibration-tree/calibration-release-locator";
import type { CalibrationTreeBlobClient } from "@policyengine/calibration-tree/calibration-tree-blob";
import { readCalibrationTreeManifest } from "@policyengine/calibration-tree/calibration-tree-blob";
import {
  releaseDirectoryOf,
  type CalibrationTreeManifest,
} from "@policyengine/calibration-tree/calibration-tree-manifest";
import {
  readStoredPromotionRecord,
  type Promotion,
} from "@policyengine/calibration-tree/calibration-tree-promotion-records";
import { readStoredReleasesRecord } from "@policyengine/calibration-tree/calibration-tree-releases-record";
import {
  CALIBRATION_TREE_SOURCE_FILE_NAMES,
  readCalibrationTreeSourceJson,
  type CalibrationTreeSourceFile,
} from "@policyengine/calibration-tree/calibration-tree-source-files";
import {
  CountryNotConfiguredError,
  type MicrocosmCountry,
} from "@policyengine/calibration-tree/countries";
import {
  assertSafeReleaseId,
  buildCalibration,
  calibrationAsReleased,
  classifyApiError,
  InvalidReleaseIdError,
  loadRelease,
  loadReleases,
  releaseRole,
  UK_LOCAL_CALIBRATION_DIR_ENV,
  type Calibration,
  type ReleaseEntry,
} from "@policyengine/calibration-tree/latest-artifact";
import { parseReleaseCutTag } from "@policyengine/calibration-tree/release-cut";
import {
  buildFolderId,
  currentDefaultBuild,
  isBuildFolderId,
  parseBuildFolderId,
  recordedBuilds,
  type ReleasesRecord,
} from "@policyengine/calibration-tree/release-record";

import {
  CURRENT_BUILD_NOT_STORED_STATUS,
  currentBuildNotStoredBody,
  currentBuildNotStoredDetail,
  type CurrentBuildNotStoredBody,
} from "@/lib/microcosm/current-build-state";
import {
  parseVerificationResult,
  type VerificationResult,
} from "@/lib/microcosm/verification-result";

type JsonObject = Record<string, unknown>;

/**
 * The one Blob client the store readers use. Reads pass no token, so they use
 * the deployment's own Blob credentials, as the tree manifest's reads do.
 * Tests replace `get`.
 */
export const collectorStoreBlob = {
  get: ((...args: Parameters<typeof get>) => get(...args)) as typeof get,
};

// The package's manifest reader takes a whole client; it only reads.
const manifestClient: CalibrationTreeBlobClient = {
  get: (...args) => collectorStoreBlob.get(...args),
  put: () => {
    throw new Error("The dashboard never writes the calibration tree manifest.");
  },
};

/** A copy the collector's store does not hold. */
export class StoredCopyMissingError extends Error {}

/** The tree manifest, read as the package reads it, through the store client. */
export async function readStoreManifest(): Promise<{ manifest: CalibrationTreeManifest }> {
  return readCalibrationTreeManifest({ client: manifestClient });
}

/** A build's copy of one original file, as the package's Hugging Face reader parses it; null without one. */
export function readBuildCopy(
  country: MicrocosmCountry,
  buildArtifactId: string,
  file: CalibrationTreeSourceFile,
) {
  return readCalibrationTreeSourceJson({
    country,
    buildArtifactId,
    file,
    client: collectorStoreBlob,
  });
}

function copyMissing(
  country: MicrocosmCountry,
  buildArtifactId: string,
  file: CalibrationTreeSourceFile,
): StoredCopyMissingError {
  return new StoredCopyMissingError(
    `The collector's store holds no copy of ${CALIBRATION_TREE_SOURCE_FILE_NAMES[file]} ` +
      `for ${country} build ${buildArtifactId}.`,
  );
}

// An optional file, read as the Hugging Face reader read it: absent, or
// unreadable, is an empty object.
async function optionalCopy(
  country: MicrocosmCountry,
  buildArtifactId: string,
  file: CalibrationTreeSourceFile,
): Promise<JsonObject> {
  try {
    return (await readBuildCopy(country, buildArtifactId, file))?.payload ?? {};
  } catch {
    return {};
  }
}

// --- the local UK calibration folder ------------------------------------
// A developer can point MICROCOSM_UK_LOCAL_CALIBRATION_DIR at a build's files.
// The package reads that folder itself, with no request, so the readers below
// hand such requests to it.

function readsLocalCalibration(country: MicrocosmCountry): boolean {
  return country === "uk" && Boolean(process.env[UK_LOCAL_CALIBRATION_DIR_ENV]?.trim());
}

// --- release builds ------------------------------------------------------

/**
 * A requested release, resolved through the country's stored releases.json:
 * the build to show and whether the record names it as its release's
 * current build.
 */
export interface RequestedBuild {
  /** The build folder ID (`<release>/<build>`), or an older single-folder release ID. */
  id: string;
  /** Null for an older single-folder release ID. */
  release: string | null;
  build: string | null;
  /** releases.json names this build as its release's current build. */
  current: boolean;
}

/** A release's current build whose calibration tree the store doesn't hold yet. */
export class CurrentBuildNotStoredError extends Error {
  readonly country: MicrocosmCountry;
  readonly release: string;
  readonly build: string;

  constructor(country: MicrocosmCountry, release: string, build: string) {
    super(currentBuildNotStoredDetail(release, build));
    this.name = "CurrentBuildNotStoredError";
    this.country = country;
    this.release = release;
    this.build = build;
  }

  body(): CurrentBuildNotStoredBody {
    return currentBuildNotStoredBody(this.country, this.release, this.build);
  }
}

/** A request that names no build: `latest`, or a release without a current build. */
export class StoredReleaseNotFoundError extends Error {}

/**
 * A build route's answer for an error: a current build without a stored tree
 * gets its own answer (409), a request that names no build is not found
 * (404), and every other error is answered as `classifyApiError` answers it.
 */
export function classifyStoredReleaseError(error: unknown): {
  status: number;
  body: ReturnType<typeof classifyApiError>["body"] | CurrentBuildNotStoredBody;
} {
  if (error instanceof CurrentBuildNotStoredError) {
    return { status: CURRENT_BUILD_NOT_STORED_STATUS, body: error.body() };
  }
  if (error instanceof StoredReleaseNotFoundError) {
    return { status: 404, body: { detail: error.message } };
  }
  return classifyApiError(error);
}

/**
 * Which build a request names, from the stored releases.json: an empty
 * request is the default release's current build; a release the record
 * names is that release's current build; a build folder ID or an older
 * single-folder release ID is that build. `latest` names no build. A country
 * whose record names no default release's current build is not configured.
 */
export async function requestedBuildFolderId(
  country: MicrocosmCountry,
  requested: string,
): Promise<RequestedBuild> {
  const record = await loadStoredReleasesRecord(0, country);
  if (!requested) {
    const current = record ? currentDefaultBuild(record) : null;
    if (!current) throw new CountryNotConfiguredError(country, "no_published_release");
    return { id: current.id, release: current.release, build: current.build, current: true };
  }
  const named = record && Object.hasOwn(record.releases, requested)
    ? record.releases[requested]
    : null;
  if (named) {
    if (named.current == null) {
      throw new StoredReleaseNotFoundError(`Release ${requested} has no current build.`);
    }
    return {
      id: buildFolderId(requested, named.current),
      release: requested,
      build: named.current,
      current: true,
    };
  }
  const folder = parseBuildFolderId(requested);
  if (folder) {
    const release = record && Object.hasOwn(record.releases, folder.release)
      ? record.releases[folder.release]
      : null;
    return { id: requested, ...folder, current: release?.current === folder.build };
  }
  if (!isReleaseId(requested)) {
    // A malformed ID is refused as invalid; `latest`, which assertSafeReleaseId
    // lets through, names no build.
    assertSafeReleaseId(requested, "release");
    throw new StoredReleaseNotFoundError(`${country} has no release ${requested}.`);
  }
  return { id: requested, release: null, build: null, current: false };
}

/**
 * Where a requested build's files are, from the tree manifest. A current
 * build the manifest has no entry for yet is CurrentBuildNotStoredError,
 * never another build's location.
 */
function storedBuildLocation(
  manifest: CalibrationTreeManifest,
  country: MicrocosmCountry,
  requested: RequestedBuild,
): CalibrationReleaseLocation {
  const stored = manifest.countries[country]?.builds.some(
    (build) => build.kind === "release" && build.releaseId === requested.id,
  );
  if (!stored && requested.current && requested.release && requested.build) {
    throw new CurrentBuildNotStoredError(country, requested.release, requested.build);
  }
  return calibrationReleaseFromManifest(manifest, country, requested.id);
}

async function locateStoredBuild(
  country: MicrocosmCountry,
  requested: RequestedBuild,
): Promise<CalibrationReleaseLocation> {
  const { manifest } = await readStoreManifest();
  return storedBuildLocation(manifest, country, requested);
}

/** Where a requested release's build's files are, resolved through the stored releases.json. */
export async function resolveStoredRelease(
  country: MicrocosmCountry,
  requestedRelease: string,
): Promise<CalibrationReleaseLocation> {
  return locateStoredBuild(country, await requestedBuildFolderId(country, requestedRelease));
}

interface StoredReleaseCalibration {
  calibration: Calibration;
  location: CalibrationReleaseLocation;
}

interface ReleaseCacheEntry {
  promise: Promise<StoredReleaseCalibration>;
  expiresAt: number;
}

const releaseCache = new Map<string, ReleaseCacheEntry>();
const RELEASE_CACHE_LIMIT = 8;

async function loadStoredReleaseUncached(
  requested: RequestedBuild,
  country: MicrocosmCountry,
): Promise<StoredReleaseCalibration> {
  const location = await locateStoredBuild(country, requested);
  const id = location.releaseId;
  const directory = location.releaseDirectory;
  // isReleaseId refuses `latest`, which names no folder.
  if (!isReleaseId(directory) && !isBuildFolderId(directory)) {
    throw new InvalidReleaseIdError("Invalid release directory id");
  }
  const build = location.buildArtifactId;
  const [diagnostics, buildManifest, releaseManifest, demographics] = await Promise.all([
    readBuildCopy(country, build, "calibrationDiagnostics"),
    optionalCopy(country, build, "buildManifest"),
    optionalCopy(country, build, "releaseManifest"),
    optionalCopy(country, build, "demographics"),
  ]);
  if (!diagnostics) throw copyMissing(country, build, "calibrationDiagnostics");
  const calibration = buildCalibration(
    diagnostics.payload,
    id,
    // Null only for an entry written before publication times were recorded.
    location.updatedAt,
    buildManifest,
    releaseManifest,
    demographics,
    country,
    "huggingface_immutable",
    diagnostics.sha256,
    location.hfCommitSha,
  );
  return { calibration: calibrationAsReleased(calibration, id, directory), location };
}

/** A release build's calibration, with the request it resolved and where its files are. */
export interface StoredReleaseBuild {
  calibration: Calibration;
  /** Null for the local UK calibration folder. */
  requested: RequestedBuild | null;
  /** Null for the local UK calibration folder. */
  location: CalibrationReleaseLocation | null;
}

/**
 * One release build's calibration, as the package's `loadRelease` builds it,
 * from the store's copies of its original files. The request is resolved
 * through the stored releases.json on every call (`requestedBuildFolderId`),
 * and the calibration is cached under the build it names, so an empty
 * request or a release name follows its release's current build.
 */
export async function loadStoredReleaseBuild(
  releaseId: string,
  revalidate: number,
  country: MicrocosmCountry = "us",
): Promise<StoredReleaseBuild> {
  if (readsLocalCalibration(country)) {
    // The folder serves the empty request and its own build; other releases
    // come from the store.
    const local = await loadRelease("", revalidate, country);
    if (!releaseId || releaseId === local.release_id) {
      return { calibration: local, requested: null, location: null };
    }
  }
  const requested = await requestedBuildFolderId(country, releaseId);
  const cacheSeconds = Math.max(revalidate, 1);
  const cacheKey = `${country}:${requested.id}:${cacheSeconds}`;
  const now = Date.now();
  for (const [key, entry] of releaseCache) {
    if (entry.expiresAt <= now) releaseCache.delete(key);
  }
  let promise = releaseCache.get(cacheKey)?.promise;
  if (!promise) {
    const loading = loadStoredReleaseUncached(requested, country);
    promise = loading;
    releaseCache.set(cacheKey, { promise: loading, expiresAt: now + cacheSeconds * 1000 });
    while (releaseCache.size > RELEASE_CACHE_LIMIT) {
      const oldest = releaseCache.keys().next().value;
      if (typeof oldest !== "string") break;
      releaseCache.delete(oldest);
    }
  }
  try {
    return { ...(await promise), requested };
  } catch (error) {
    if (releaseCache.get(cacheKey)?.promise === promise) releaseCache.delete(cacheKey);
    throw error;
  }
}

/** One release build's calibration (`loadStoredReleaseBuild`'s). */
export async function loadStoredRelease(
  releaseId: string,
  revalidate: number,
  country: MicrocosmCountry = "us",
): Promise<Calibration> {
  return (await loadStoredReleaseBuild(releaseId, revalidate, country)).calibration;
}

// --- each release's current build, and the shown build's result -----------

/** A release's current build, as the releases route lists it. */
export interface StoredCurrentBuild {
  release: string;
  role: string;
  build: string;
  /** The build folder ID: `<release>/<build>`. */
  release_id: string;
  is_default: boolean;
  /** The tree manifest entry's build ID; null while the store holds no tree. */
  build_artifact_id: string | null;
}

/**
 * The builds a releases.json marks current, the default release's first and
 * the rest by release name, each with its stored tree if there is one.
 */
export function currentBuildsOf(
  record: ReleasesRecord | null,
  manifest: CalibrationTreeManifest,
  country: MicrocosmCountry,
): StoredCurrentBuild[] {
  if (!record) return [];
  const storedTrees = new Map(
    (manifest.countries[country]?.builds ?? []).flatMap((build) =>
      build.kind === "release" && build.releaseId
        ? [[build.releaseId, build.buildArtifactId] as const]
        : [],
    ),
  );
  return recordedBuilds(record)
    .filter((build) => build.current)
    .map((build) => ({
      release: build.release,
      role: build.role,
      build: build.build,
      release_id: build.id,
      is_default: build.inDefaultRelease,
      build_artifact_id: storedTrees.get(build.id) ?? null,
    }))
    // recordedBuilds orders by release name; the default release goes first.
    .sort((left, right) => Number(right.is_default) - Number(left.is_default));
}

/** Each release's current build, from the stored releases.json and the tree manifest. Not cached. */
export async function loadStoredCurrentBuilds(
  country: MicrocosmCountry,
): Promise<StoredCurrentBuild[]> {
  const [record, { manifest }] = await Promise.all([
    loadStoredReleasesRecord(0, country),
    readStoreManifest(),
  ]);
  return currentBuildsOf(record, manifest, country);
}

/** How a build last became current, from the collector's promotion record. */
export interface StoredPromotion {
  change: Promotion["change"];
  accepted_at: string;
  previous_current: string | null;
  forced_reason: string | null;
}

/** The shown build's verification result and promotion record; each null when the store holds none. */
export interface StoredBuildResult {
  verification: VerificationResult | null;
  /** Why the stored report can't be shown; null when it can, or when there is none. */
  verification_problem: string | null;
  promotion: StoredPromotion | null;
  /** Why the stored promotion record can't be shown; null when it can, or when there is none. */
  promotion_problem: string | null;
}

function readProblem(fileName: string, error: unknown): string {
  return `${fileName} could not be read: ${error instanceof Error ? error.message : String(error)}`;
}

/**
 * The verification result and promotion record of the build a page shows,
 * read on each request, apart from the calibration's cache, so a report or
 * record written after the build was first opened is shown. A report or a
 * record that can't be read or breaks its rules is named in
 * `verification_problem` or `promotion_problem`; neither fails the page.
 */
export async function loadStoredBuildResult(
  country: MicrocosmCountry,
  location: Pick<CalibrationReleaseLocation, "buildArtifactId" | "releaseId">,
): Promise<StoredBuildResult> {
  const folder = parseBuildFolderId(location.releaseId);
  const [report, record] = await Promise.all([
    readBuildCopy(country, location.buildArtifactId, "verificationReport").then(
      (copy) => (copy ? parseVerificationResult(copy.payload) : null),
      (error: unknown) => ({
        result: null,
        problem: readProblem(CALIBRATION_TREE_SOURCE_FILE_NAMES.verificationReport, error),
      }),
    ),
    folder
      ? readStoredPromotionRecord({
          country,
          release: folder.release,
          build: folder.build,
          client: collectorStoreBlob,
        }).then(
          (stored) => ({ stored, problem: null }),
          (error: unknown) => ({
            stored: null,
            problem: readProblem("Promotion record", error),
          }),
        )
      : { stored: null, problem: null },
  ]);
  const promotion = record.stored;
  return {
    verification: report?.result ?? null,
    verification_problem: report?.problem ?? null,
    promotion: promotion
      ? {
          change: promotion.promotion.change,
          accepted_at: promotion.acceptedAt,
          previous_current: promotion.promotion.previous_current,
          forced_reason: promotion.promotion.forced_reason,
        }
      : null,
    promotion_problem: record.problem,
  };
}

/** A release build's stored `parent_build_manifest.json`; null when the build has none. */
export async function loadStoredParentBuildManifest(
  location: CalibrationReleaseLocation,
  country: MicrocosmCountry,
): Promise<JsonObject | null> {
  return (await readBuildCopy(country, location.buildArtifactId, "parentBuildManifest"))
    ?.payload ?? null;
}

// --- the release inventory ----------------------------------------------

/**
 * The country's `releases.json` from the store's copy: null when the copy
 * says the repository has none. A country the collector has stored no copy
 * for yet fails, as an unreadable `releases.json` fails the Hugging Face
 * reader: it is never taken for a repository without one.
 */
export async function loadStoredReleasesRecord(
  _revalidate: number,
  country: MicrocosmCountry,
): Promise<ReleasesRecord | null> {
  if (readsLocalCalibration(country)) return null;
  const stored = await readStoredReleasesRecord({ country, client: collectorStoreBlob });
  if (stored.state === "record") return stored.record;
  if (stored.state === "no_record") return null;
  throw new StoredCopyMissingError(
    `The collector's store holds no copy of ${country}'s releases.json yet.`,
  );
}

// As the package's release listing dates and orders a release id: by the
// trailing YYYYMMDD[THHMMSSZ] it ends in.
function releaseDate(id: string): string {
  const match = /(\d{8}(?:T\d{6}Z)?)$/.exec(id);
  return match ? match[1] : id;
}

function releaseSortKey(id: string): number {
  const match = /(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})Z)?$/.exec(id);
  if (!match) return 0;
  const [, year, month, day, hour = "00", minute = "00", second = "00"] = match;
  return Date.UTC(+year, +month - 1, +day, +hour, +minute, +second);
}

// The release builds of a repository without releases.json, as the tree
// manifest lists them. A build in its own folder (`<release>/<build>`) is
// listed only from releases.json, as before.
function manifestReleaseBuilds(manifest: CalibrationTreeManifest, country: MicrocosmCountry) {
  return (manifest.countries[country]?.builds ?? []).filter(
    (build) => build.kind === "release" && build.releaseId != null && !isBuildFolderId(build.releaseId),
  );
}

// A release build as the picker lists it, classified from its stored
// release manifest. A missing or unreadable manifest keeps the default
// classification, as the Hugging Face listing's best-effort read did.
async function manifestReleaseEntry(
  country: MicrocosmCountry,
  build: ReturnType<typeof manifestReleaseBuilds>[number],
  date: string,
): Promise<ReleaseEntry> {
  const releaseId = build.releaseId as string;
  const directory = releaseDirectoryOf(build) ?? releaseId;
  const entry: ReleaseEntry = {
    release_id: releaseId,
    date,
    files: [],
    has_calibration: true,
    dataset_role: null,
    is_default: true,
    is_local_area: false,
    ...(directory !== releaseId ? { release_directory: directory } : {}),
  };
  try {
    const manifestCopy = await readBuildCopy(country, build.buildArtifactId, "releaseManifest");
    if (manifestCopy) Object.assign(entry, releaseRole(manifestCopy.payload));
  } catch {
    // Best-effort: keep the default classification.
  }
  return entry;
}

/**
 * In place of the `releases/` folder listing of a repository without
 * releases.json: each release build the tree manifest holds in its own
 * release folder, newest first. Folders without calibration diagnostics have
 * no build in the manifest, so they are not listed.
 */
export async function loadStoredReleaseFolders(
  revalidate: number,
  country: MicrocosmCountry = "us",
): Promise<ReleaseEntry[]> {
  if (readsLocalCalibration(country)) return loadReleases(revalidate, country);
  const { manifest } = await readStoreManifest();
  const folders = manifestReleaseBuilds(manifest, country).filter(
    (build) => releaseDirectoryOf(build) === build.releaseId,
  );
  const entries = await Promise.all(
    folders.map((build) => manifestReleaseEntry(country, build, releaseDate(build.releaseId!))),
  );
  return entries.sort(
    (left, right) => releaseSortKey(right.release_id) - releaseSortKey(left.release_id),
  );
}

/**
 * In place of `loadPublishedCutReleases`: the published release builds the
 * folder listing above does not name, which are those read from another
 * release's folder (a tag of a release series). Roles come from each build's
 * stored release manifest.
 */
export async function loadStoredTaggedReleases(
  _revalidate: number,
  country: MicrocosmCountry,
  manifest: CalibrationTreeManifest,
  folders: readonly ReleaseEntry[],
): Promise<ReleaseEntry[]> {
  if (readsLocalCalibration(country)) return [];
  const calibratedFolders = new Set(
    folders.filter((folder) => folder.has_calibration).map((folder) => folder.release_id),
  );
  const tagged = manifestReleaseBuilds(manifest, country).filter(
    (build) =>
      releaseDirectoryOf(build) !== build.releaseId || !calibratedFolders.has(build.releaseId!),
  );
  return Promise.all(
    tagged.map((build) =>
      manifestReleaseEntry(
        country,
        build,
        parseReleaseCutTag(build.releaseId!)?.cutAt ?? releaseDate(build.releaseId!),
      ),
    ),
  );
}

/** The tree manifest entry of a staging run's tree; null when the run has none. */
export function stagingTreeEntry(
  manifest: CalibrationTreeManifest,
  country: MicrocosmCountry,
  runId: string,
) {
  return (
    manifest.countries[country]?.builds.find(
      (build) => build.kind === "staging" && build.stagingRunId === runId,
    ) ?? null
  );
}
