import { shortDateTime, type ViewerZone } from "@/lib/microcosm/viewer-time";

// Older dashboard links used `staging:<run_id>` on published-release pages.
// Those pages now discard the obsolete selector; staging candidates are
// reviewed only on the Staging candidates page.
export const STAGING_SELECTION_PREFIX = "staging:";

export function isStagingSelection(selection: string | null | undefined): boolean {
  return typeof selection === "string" && selection.startsWith(STAGING_SELECTION_PREFIX);
}

/** Keep published-release selectors off pages that do not review staging runs. */
export function publishedReleaseSelection(
  selection: string | null | undefined,
): string {
  return isStagingSelection(selection) ? "" : (selection ?? "");
}

export type CalibrationBuildManifestState =
  | "loading"
  | "error"
  | "empty"
  | "ready";

export function calibrationBuildManifestState(options: {
  hasData: boolean;
  isLoading: boolean;
  hasError: boolean;
  buildCount: number;
}): CalibrationBuildManifestState {
  if (options.hasData) return options.buildCount > 0 ? "ready" : "empty";
  if (options.isLoading) return "loading";
  return options.hasError ? "error" : "loading";
}

interface ComparableCalibrationBuild {
  buildArtifactId: string;
  kind: "release" | "staging";
  releaseId: string | null;
}

/** The builds the user picked in the comparison map; null until they pick. */
export interface ComparisonMapBuildPicks {
  from: string | null;
  /** The empty string is the "To" selector's live-candidate option. */
  to: string | null;
}

export interface ComparisonMapBuildSources {
  /** Published builds, newest first. */
  builds: readonly ComparableCalibrationBuild[];
  /** The default release's current build's tree, from `/microcosm/releases`. */
  defaultCurrentBuildArtifactId: string | null | undefined;
  /** The release `/microcosm/staging/compare` names; undefined until it responds. */
  comparisonReleaseId: string | undefined;
  /**
   * `/microcosm/staging/compare` answered without naming a build, such as a
   * local-area candidate whose local-area release's current build has no
   * stored tree: "From" then has no default.
   */
  comparisonFailed?: boolean;
  /** The selected staging run's published build, when it has one. */
  candidateBuildArtifactId: string | undefined;
}

/**
 * The builds the Staging comparison map's "From" and "To" selectors show.
 * They are worked out on every render from the user's picks, never stored
 * as defaults, because the build manifest usually responds before
 * `/microcosm/staging/compare`: "From" starts at the default release's
 * current build and moves to the build the candidate is compared with once
 * the comparison names it. A pick that is not a published build is ignored.
 * Without picks:
 *
 * - "From" is the published build the comparison names, or none while the
 *   build list doesn't hold it, and none once the comparison has failed, so
 *   the default release's build never stands in for the build the candidate
 *   is compared with; before the comparison responds, the default release's
 *   current build, otherwise the newest build;
 * - "To" is the selected run's published build, otherwise the live candidate.
 */
export function comparisonMapBuilds(
  picks: ComparisonMapBuildPicks,
  sources: ComparisonMapBuildSources,
): { from: string; to: string } {
  const isPublished = (buildArtifactId: string | null): buildArtifactId is string =>
    buildArtifactId != null &&
    sources.builds.some((build) => build.buildArtifactId === buildArtifactId);
  const comparisonBuild = sources.comparisonReleaseId
    ? sources.builds.find(
        (build) => build.kind === "release" && build.releaseId === sources.comparisonReleaseId,
      )
    : undefined;
  const defaultFrom = sources.comparisonFailed
    ? ""
    : sources.comparisonReleaseId
      ? comparisonBuild?.buildArtifactId ?? ""
      : sources.defaultCurrentBuildArtifactId ??
        sources.builds[0]?.buildArtifactId ??
        "";
  return {
    from: isPublished(picks.from) ? picks.from : defaultFrom,
    to: picks.to === "" || isPublished(picks.to)
      ? picks.to
      : sources.candidateBuildArtifactId ?? "",
  };
}

/** The current build `/microcosm/staging/compare` compared a candidate with. */
export interface ComparedCurrentBuild {
  /** The build folder ID (`<release>/<build>`). */
  release_id: string;
  release: string;
  build: string;
  /** The run's pipeline builds local-area candidates. */
  local_area_candidate: boolean;
}

export interface StagingComparisonBaseline {
  /** Names the side compared with: the table column and the map's labels. */
  releaseLabel: string;
  tabLabel: string;
}

/** A published build the comparison map's "From" selector offers. */
export interface ComparisonFromBuild {
  kind: "release" | "staging";
  releaseId: string | null;
  stagingRunId: string | null;
  createdAt: string | null;
  updatedAt: string | null;
}

/**
 * A From build the user picked, named by its date and run ID: "Build Oct 17,
 * 01:02 PM · uk-frs-calibration-attempt-…". A release build has no staging
 * run, so its release ID stands in. The date is when the build was published
 * (createdAt, else updatedAt), in the viewer's zone and the format the Staging
 * page dates its runs with, and is left out when the publisher could not date
 * the build.
 */
function pickedFromBuildBaseline(
  build: ComparisonFromBuild,
  zone: ViewerZone | null,
): StagingComparisonBaseline {
  const buildId = build.kind === "staging" ? build.stagingRunId : build.releaseId;
  const publishedAt = build.createdAt ?? build.updatedAt;
  const name = [publishedAt ? shortDateTime(publishedAt, zone) : null, buildId]
    .filter((part) => part)
    .join(" · ");
  return {
    releaseLabel: `Build ${name}`,
    tabLabel: `Change from build ${name}`,
  };
}

/**
 * How the Staging page names the side a candidate is compared with: the
 * release whose current build `/microcosm/staging/compare` compared it with,
 * as `<release> · current`, unless the user picked another build in the
 * comparison map's "From" selector: that build is named by its date and run
 * ID instead. Picking the compared build itself keeps the release's name.
 *
 * `comparedReleaseId` is the build the comparison used (its `a.release_id`).
 */
export function stagingComparisonBaseline(
  comparisonRelease: ComparedCurrentBuild | null | undefined,
  pickedFromBuild?: ComparisonFromBuild | null,
  comparedReleaseId?: string,
  zone: ViewerZone | null = null,
): StagingComparisonBaseline {
  const defaultReleaseId = comparedReleaseId ?? comparisonRelease?.release_id;
  if (
    pickedFromBuild &&
    !(pickedFromBuild.kind === "release" &&
      pickedFromBuild.releaseId === defaultReleaseId)
  ) {
    return pickedFromBuildBaseline(pickedFromBuild, zone);
  }
  if (comparisonRelease) {
    const name = `${comparisonRelease.release} · current`;
    return { releaseLabel: name, tabLabel: `Change from ${name}` };
  }
  // Until the comparison responds, or when the request named the release.
  return {
    releaseLabel: "Current release",
    tabLabel: "Change from current release",
  };
}
