import { expect, test } from "bun:test";

import { stagingTargetDetailPresentation } from "@/components/microcosm/staging-target-detail-presentation";
import { microcosmStagingTargetChangeSourceParameters } from "@/lib/api/hooks/use-microcosm";
import {
  calibrationBuildManifestState,
  comparisonMapBuilds,
  isStagingSelection,
  publishedReleaseSelection,
  stagingComparisonBaseline,
  type ComparisonMapBuildSources,
} from "./calibration-selection";
import { shortDateTime, type ViewerZone } from "./viewer-time";
import { targetChangeModeHelp } from "./target-change-visualization";

test("recognizes obsolete staging selectors without treating releases as staging", () => {
  expect(isStagingSelection("staging:uk-candidate")).toBe(true);
  expect(isStagingSelection("latest")).toBe(false);
  expect(isStagingSelection("")).toBe(false);
  expect(isStagingSelection(undefined)).toBe(false);
});

test("published-release pages discard staging candidate selectors", () => {
  expect(publishedReleaseSelection("staging:uk-candidate")).toBe("");
  expect(publishedReleaseSelection("populace-uk-2023-release")).toBe(
    "populace-uk-2023-release",
  );
  expect(publishedReleaseSelection(undefined)).toBe("");
});

test("distinguishes build-manifest loading, error, empty, and ready states", () => {
  expect(calibrationBuildManifestState({
    hasData: false,
    isLoading: true,
    hasError: false,
    buildCount: 0,
  })).toBe("loading");
  expect(calibrationBuildManifestState({
    hasData: false,
    isLoading: false,
    hasError: true,
    buildCount: 0,
  })).toBe("error");
  expect(calibrationBuildManifestState({
    hasData: true,
    isLoading: false,
    hasError: false,
    buildCount: 0,
  })).toBe("empty");
  expect(calibrationBuildManifestState({
    hasData: true,
    isLoading: false,
    hasError: false,
    buildCount: 2,
  })).toBe("ready");
  expect(calibrationBuildManifestState({
    hasData: true,
    isLoading: false,
    hasError: true,
    buildCount: 2,
  })).toBe("ready");
});

// Each release's current build, by its build folder ID.
const DENSE_RELEASE = "microcosm-uk-2024-25-dense";
const DENSE_BUILD = "uk-local-candidate-f100-s42-20261019T000432Z-ee5c2dbe";
const DENSE_CURRENT = `${DENSE_RELEASE}/${DENSE_BUILD}`;
const NATIONAL_RELEASE = "microcosm-uk-2024-25-national";
const NATIONAL_BUILD = "uk-frs-calibration-attempt-20261019T083323Z-6cba5d71";
const NATIONAL_CURRENT = `${NATIONAL_RELEASE}/${NATIONAL_BUILD}`;

const PUBLISHED_BUILDS = [
  { buildArtifactId: "national-build", kind: "release" as const, releaseId: NATIONAL_CURRENT },
  { buildArtifactId: "dense-build", kind: "release" as const, releaseId: DENSE_CURRENT },
  { buildArtifactId: "candidate-build", kind: "staging" as const, releaseId: null },
];
const NO_PICKS = { from: null, to: null };
const NOTHING_LOADED: ComparisonMapBuildSources = {
  builds: [],
  defaultCurrentBuildArtifactId: undefined,
  comparisonReleaseId: undefined,
  candidateBuildArtifactId: undefined,
};
// A local-area candidate the collector has not built a tree for yet.
const MANIFEST_LOADED: ComparisonMapBuildSources = {
  builds: PUBLISHED_BUILDS,
  defaultCurrentBuildArtifactId: "national-build",
  comparisonReleaseId: undefined,
  candidateBuildArtifactId: undefined,
};
const COMPARISON_LOADED: ComparisonMapBuildSources = {
  ...MANIFEST_LOADED,
  comparisonReleaseId: DENSE_CURRENT,
};

test("the comparison map's From build follows the comparison when it arrives after the build manifest", () => {
  // Each render's selector values, in the order the page usually loads.
  expect(comparisonMapBuilds(NO_PICKS, NOTHING_LOADED)).toEqual({ from: "", to: "" });
  // The build manifest responds first: the default release's current build.
  expect(comparisonMapBuilds(NO_PICKS, MANIFEST_LOADED)).toEqual({
    from: "national-build",
    to: "",
  });
  // `/microcosm/staging/compare` then names the local-area release's current build.
  const shown = comparisonMapBuilds(NO_PICKS, COMPARISON_LOADED);
  expect(shown).toEqual({ from: "dense-build", to: "" });
  // So the "Change from <local-area release> · current" tab's live comparison
  // reads the local-area build, not the national one.
  expect(microcosmStagingTargetChangeSourceParameters(DENSE_CURRENT, shown.from)).toEqual({
    build: "dense-build",
  });
});

test("the comparison map's From build is the same when the comparison arrives first", () => {
  expect(comparisonMapBuilds(NO_PICKS, { ...NOTHING_LOADED, comparisonReleaseId: DENSE_CURRENT }))
    .toEqual({ from: "", to: "" });
  expect(comparisonMapBuilds(NO_PICKS, COMPARISON_LOADED).from).toBe("dense-build");
});

test("a build the user picks holds while the comparison loads or changes", () => {
  const picked = { from: "national-build", to: null };
  expect(comparisonMapBuilds(picked, MANIFEST_LOADED).from).toBe("national-build");
  expect(comparisonMapBuilds(picked, COMPARISON_LOADED).from).toBe("national-build");
  // A pick that is no longer a published build gives way to the default.
  expect(comparisonMapBuilds({ from: "withdrawn-build", to: null }, COMPARISON_LOADED).from)
    .toBe("dense-build");
});

test("the To selector starts at the run's published build and keeps a pick of the live candidate", () => {
  const withCandidateBuild = { ...COMPARISON_LOADED, candidateBuildArtifactId: "candidate-build" };
  expect(comparisonMapBuilds(NO_PICKS, withCandidateBuild).to).toBe("candidate-build");
  // The empty value is the selector's live-candidate option.
  expect(comparisonMapBuilds({ from: null, to: "" }, withCandidateBuild).to).toBe("");
  expect(comparisonMapBuilds({ from: null, to: "national-build" }, withCandidateBuild).to)
    .toBe("national-build");
  expect(comparisonMapBuilds({ from: null, to: "withdrawn-build" }, withCandidateBuild).to)
    .toBe("candidate-build");
});

test("before the comparison responds, From starts at the default release's current build", () => {
  // US, Belgium and UK national candidates before the comparison responds.
  expect(comparisonMapBuilds(NO_PICKS, MANIFEST_LOADED).from).toBe("national-build");
  expect(comparisonMapBuilds(NO_PICKS, {
    ...MANIFEST_LOADED,
    defaultCurrentBuildArtifactId: null,
  }).from).toBe("national-build");
});

test("a compared build missing from the build list gives From no default", () => {
  // The comparison names the local-area release's current build, but the
  // client's build list doesn't hold it yet (a copy older than the store's):
  // the national build must not stand in for it.
  const notListed = {
    ...MANIFEST_LOADED,
    builds: PUBLISHED_BUILDS.filter((build) => build.buildArtifactId !== "dense-build"),
    comparisonReleaseId: DENSE_CURRENT,
  };
  expect(comparisonMapBuilds(NO_PICKS, notListed).from).toBe("");
  expect(comparisonMapBuilds({ from: "national-build", to: null }, notListed).from)
    .toBe("national-build");
});

test("when the comparison fails, From starts at no build, never the default release's current build", () => {
  // A local-area candidate whose local-area release's current build has no
  // stored tree: the comparison answers 409, and the national build must not
  // stand in for the local-area one.
  const failed = { ...MANIFEST_LOADED, comparisonFailed: true };
  expect(comparisonMapBuilds(NO_PICKS, failed).from).toBe("");
  // A build the user picks still holds.
  expect(comparisonMapBuilds({ from: "national-build", to: null }, failed).from)
    .toBe("national-build");
});

test("the Staging page names the current build a candidate is compared with", () => {
  const unnamed = {
    releaseLabel: "Current release",
    tabLabel: "Change from current release",
  };
  // Before the comparison responds, and when the request named the release.
  expect(stagingComparisonBaseline(undefined)).toEqual(unnamed);
  expect(stagingComparisonBaseline(null)).toEqual(unnamed);
  expect(stagingComparisonBaseline(NATIONAL_COMPARISON)).toEqual({
    releaseLabel: `${NATIONAL_RELEASE} · current`,
    tabLabel: `Change from ${NATIONAL_RELEASE} · current`,
  });
  expect(stagingComparisonBaseline(LOCAL_AREA_COMPARISON)).toEqual({
    releaseLabel: `${DENSE_RELEASE} · current`,
    tabLabel: `Change from ${DENSE_RELEASE} · current`,
  });
});

// Published builds the comparison map's "From" selector offers, as the build
// manifest lists them.
const NATIONAL_BUILD_PUBLISHED_AT = "2026-10-19T08:41:07Z";
const NATIONAL_RELEASE_BUILD = {
  buildArtifactId: "national-build",
  kind: "release" as const,
  releaseId: NATIONAL_CURRENT,
  stagingRunId: null,
  createdAt: NATIONAL_BUILD_PUBLISHED_AT,
  updatedAt: NATIONAL_BUILD_PUBLISHED_AT,
};
const DENSE_RELEASE_BUILD = {
  ...NATIONAL_RELEASE_BUILD,
  buildArtifactId: "dense-build",
  releaseId: DENSE_CURRENT,
};
const EARLIER_CANDIDATE_RUN = "uk-frs-calibration-attempt-20261017T101500Z-3f9a1c2e";
const EARLIER_CANDIDATE_PUBLISHED_AT = "2026-10-17T13:02:44Z";
const EARLIER_CANDIDATE_BUILD = {
  buildArtifactId: "earlier-candidate-build",
  kind: "staging" as const,
  releaseId: null,
  stagingRunId: EARLIER_CANDIDATE_RUN,
  createdAt: EARLIER_CANDIDATE_PUBLISHED_AT,
  updatedAt: EARLIER_CANDIDATE_PUBLISHED_AT,
};
const LOCAL_AREA_COMPARISON = {
  release_id: DENSE_CURRENT,
  release: DENSE_RELEASE,
  build: DENSE_BUILD,
  local_area_candidate: true,
};
const NATIONAL_COMPARISON = {
  release_id: NATIONAL_CURRENT,
  release: NATIONAL_RELEASE,
  build: NATIONAL_BUILD,
  local_area_candidate: false,
};

// A local-area candidate is compared with the dense release; the user picks
// the national release build in "From".
const NATIONAL_BUILD_NAME =
  `${shortDateTime(NATIONAL_BUILD_PUBLISHED_AT, null)} · ${NATIONAL_CURRENT}`;

test("a release build the user picks in From is named by its date and release ID", () => {
  expect(stagingComparisonBaseline(LOCAL_AREA_COMPARISON, NATIONAL_RELEASE_BUILD)).toEqual({
    releaseLabel: `Build ${NATIONAL_BUILD_NAME}`,
    tabLabel: `Change from build ${NATIONAL_BUILD_NAME}`,
  });
});

test("the comparison map's mode help and target detail name the picked From build", () => {
  const { releaseLabel } = stagingComparisonBaseline(
    LOCAL_AREA_COMPARISON,
    NATIONAL_RELEASE_BUILD,
  );
  expect(targetChangeModeHelp(releaseLabel).reported).toEndWith(
    `subtract their contribution in the build ${NATIONAL_BUILD_NAME}.`,
  );
  const detail = stagingTargetDetailPresentation(null, null, null, releaseLabel);
  expect(detail.eyebrow).toBe(`Build ${NATIONAL_BUILD_NAME} calibration target`);
  expect(detail.metrics.map((metric) => metric.label)).toEqual([
    "Official target",
    `Build ${NATIONAL_BUILD_NAME} estimate`,
    "Candidate estimate",
    `Build ${NATIONAL_BUILD_NAME} error`,
    "Candidate release error",
    "Weighted target error change",
  ]);
});

test("a staging build the user picks in From is named by its date and run ID", () => {
  // A national candidate; the user picks an earlier candidate's published build.
  const candidateBuildName =
    `${shortDateTime(EARLIER_CANDIDATE_PUBLISHED_AT, null)} · ${EARLIER_CANDIDATE_RUN}`;
  expect(stagingComparisonBaseline(NATIONAL_COMPARISON, EARLIER_CANDIDATE_BUILD)).toEqual({
    releaseLabel: `Build ${candidateBuildName}`,
    tabLabel: `Change from build ${candidateBuildName}`,
  });
});

test("a picked From build the publisher could not date is named by its run ID alone", () => {
  expect(stagingComparisonBaseline(NATIONAL_COMPARISON, {
    ...EARLIER_CANDIDATE_BUILD,
    createdAt: null,
    updatedAt: null,
  }).releaseLabel).toBe(`Build ${EARLIER_CANDIDATE_RUN}`);
});

test("without a pick, or with a pick of the compared release's build, the labels name the compared release", () => {
  const localArea = stagingComparisonBaseline(LOCAL_AREA_COMPARISON);
  expect(localArea.releaseLabel).toBe(`${DENSE_RELEASE} · current`);
  expect(stagingComparisonBaseline(LOCAL_AREA_COMPARISON, null)).toEqual(localArea);
  expect(stagingComparisonBaseline(LOCAL_AREA_COMPARISON, undefined)).toEqual(localArea);
  expect(stagingComparisonBaseline(LOCAL_AREA_COMPARISON, DENSE_RELEASE_BUILD)).toEqual(localArea);
  expect(stagingComparisonBaseline(NATIONAL_COMPARISON, NATIONAL_RELEASE_BUILD)).toEqual(
    stagingComparisonBaseline(NATIONAL_COMPARISON),
  );
});

test("a national candidate's pick of its compared release's build keeps the release's labels", () => {
  // For a request that names its release, `/microcosm/staging/compare`
  // answers `comparison_release` null, so the compared build is known only
  // from the response's `a.release_id`.
  const current = stagingComparisonBaseline(undefined);
  expect(stagingComparisonBaseline(undefined, NATIONAL_RELEASE_BUILD, NATIONAL_CURRENT))
    .toEqual(current);
  // Another build is still named by its date and run ID.
  expect(stagingComparisonBaseline(undefined, EARLIER_CANDIDATE_BUILD, NATIONAL_CURRENT)
    .releaseLabel).toBe(
    `Build ${shortDateTime(EARLIER_CANDIDATE_PUBLISHED_AT, null)} · ${EARLIER_CANDIDATE_RUN}`,
  );
});

test("a picked From build's date reads in the viewer's zone", () => {
  const newYork: ViewerZone = { timeZone: "America/New_York", locale: "en-US" };
  // Published at 13:02:44 UTC on October 17, 09:02 in New York.
  expect(
    stagingComparisonBaseline(NATIONAL_COMPARISON, EARLIER_CANDIDATE_BUILD, undefined, newYork)
      .tabLabel.replace(/\u202f/g, " "),
  ).toBe(`Change from build Oct 17, 09:02 AM · ${EARLIER_CANDIDATE_RUN}`);
  // A second zone, so a runtime in New York cannot pass without the zone.
  const london: ViewerZone = { timeZone: "Europe/London", locale: "en-GB" };
  expect(
    stagingComparisonBaseline(NATIONAL_COMPARISON, EARLIER_CANDIDATE_BUILD, undefined, london)
      .tabLabel.replace(/\u202f/g, " "),
  ).toBe(`Change from build 17 Oct, 14:02 · ${EARLIER_CANDIDATE_RUN}`);
});
