// The build routes' answer for a release's current build whose calibration
// tree the collector's store doesn't hold yet. That happens in the minutes
// between a promotion and the collector storing the new build's tree; the
// routes answer it as its own state, never with another build. Isomorphic:
// the routes write it, the pages and the deployment check read it.

export const CURRENT_BUILD_NOT_STORED = "current_build_not_stored";
/** Not a server failure: the state clears itself once the collector stores the tree. */
export const CURRENT_BUILD_NOT_STORED_STATUS = 409;

export interface CurrentBuildNotStoredBody {
  error: typeof CURRENT_BUILD_NOT_STORED;
  country: string;
  release: string;
  build: string;
  /** The build folder ID: `<release>/<build>`. */
  release_id: string;
  detail: string;
}

export function currentBuildNotStoredDetail(release: string, build: string): string {
  return `No stored calibration tree yet: ${release} · ${build}`;
}

export function currentBuildNotStoredBody(
  country: string,
  release: string,
  build: string,
): CurrentBuildNotStoredBody {
  return {
    error: CURRENT_BUILD_NOT_STORED,
    country,
    release,
    build,
    release_id: `${release}/${build}`,
    detail: currentBuildNotStoredDetail(release, build),
  };
}

export function isCurrentBuildNotStoredBody(value: unknown): value is CurrentBuildNotStoredBody {
  if (value == null || typeof value !== "object" || Array.isArray(value)) return false;
  const body = value as Record<string, unknown>;
  return (
    body.error === CURRENT_BUILD_NOT_STORED &&
    ["country", "release", "build", "release_id", "detail"].every(
      (field) => typeof body[field] === "string",
    )
  );
}
