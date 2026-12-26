import { expect, test } from "bun:test";

import { ApiError } from "@/lib/api/client";
import { createExplorerState } from "@policyengine/calibration-tree/calibration-explorer";

import {
  LATEST_RELEASE_STALE_TIME_MS,
  PUBLISHED_RELEASE_STALE_TIME_MS,
} from "@/lib/api/cache-policy";

import {
  fetchCalibrationTreePartsConcurrently,
  microcosmCalibrationTreeIndexQueryOptions,
  microcosmComparisonTargetDetailQueryOptions,
  microcosmComparisonTreeIndexQueryOptions,
  microcosmStagingCalibrationTreeQueryOptions,
  microcosmStagingTargetChangeSourceParameters,
  releaseSelectOptions,
  retryBuildRun,
} from "./use-microcosm";

test("calibration tree part requests start without waiting for earlier parts", async () => {
  const started: string[] = [];
  const resolve = new Map<string, () => void>();
  let completed = false;

  const loading = fetchCalibrationTreePartsConcurrently(
    ["filter-index", "target-summary-0001", "tier-1"],
    (part) => {
      started.push(part);
      return new Promise<void>((done) => resolve.set(part, done));
    },
  );
  void loading.then(() => {
    completed = true;
  });

  expect(started).toEqual(["filter-index", "target-summary-0001", "tier-1"]);
  resolve.get("tier-1")!();
  resolve.get("filter-index")!();
  await Promise.resolve();
  expect(completed).toBe(false);

  resolve.get("target-summary-0001")!();
  await loading;
  expect(completed).toBe(true);
});

test("mutable staging calibration trees refresh every 30 seconds", () => {
  const options = microcosmStagingCalibrationTreeQueryOptions(
    createExplorerState(),
    "run-a",
    "us",
  );

  expect(options.staleTime).toBe(30 * 1000);
  expect(options.refetchInterval).toBe(30 * 1000);
  expect(options.queryKey).toContain("run-a");
});

test("immutable comparison queries include both ordered build identities and mode", () => {
  const current = "a".repeat(64);
  const candidate = "b".repeat(64);
  const options = microcosmComparisonTreeIndexQueryOptions(
    current,
    candidate,
    "shared",
    "us",
  );

  expect(options.queryKey).toEqual([
    "microcosm",
    "calibration-comparison-tree",
    "us",
    current,
    candidate,
    "shared",
    "index",
  ]);
});

test("comparison target-detail queries are keyed by immutable build and ordinal", () => {
  const build = "c".repeat(64);
  const options = microcosmComparisonTargetDetailQueryOptions("uk", build, 17);

  expect(options.queryKey).toEqual([
    "microcosm",
    "calibration-comparison-target-detail",
    "uk",
    build,
    17,
  ]);
});

test("live candidates compare with the selected immutable staging build", () => {
  const build = "d".repeat(64);

  expect(
    microcosmStagingTargetChangeSourceParameters("latest-release", build),
  ).toEqual({ build });
  expect(
    microcosmStagingTargetChangeSourceParameters("latest-release"),
  ).toEqual({ release: "latest-release" });
});

test("the release picker keeps a withdrawn build selectable and labels it Withdrawn", () => {
  const release = "microcosm-uk-2024-25-national";
  const entry = (build: string, withdrawn: boolean) => ({
    release_id: `${release}/${build}`,
    date: "20261019T083323Z",
    files: [],
    has_calibration: true,
    release,
    build,
    withdrawn,
  });
  const withdrawn = entry("uk-frs-calibration-attempt-20261014T214443Z-d12ff9b3", true);
  const current = entry("uk-frs-calibration-attempt-20261019T083323Z-6cba5d71", false);
  const options = releaseSelectOptions({
    latest_release_id: current.release_id,
    updated_at: null,
    releases: [current, withdrawn],
    all_releases: [current, withdrawn],
  });
  const label = (id: string) => options.find((option) => option.value === id)?.label ?? "";
  expect(label(withdrawn.release_id)).toEndWith(" · Withdrawn");
  expect(label(current.release_id)).not.toContain("Withdrawn");
});

test("the picker's first option is the default release's current build", () => {
  const release = "microcosm-uk-2024-25-national";
  const build = "uk-frs-calibration-attempt-20261014T214443Z-d12ff9b3";
  const current = {
    release_id: `${release}/${build}`,
    date: "20261014T214443Z",
    files: [],
    has_calibration: true,
    release,
    build,
    withdrawn: false,
  };
  const [currentOption] = releaseSelectOptions({
    latest_release_id: current.release_id,
    default_release_id: current.release_id,
    updated_at: null,
    releases: [current],
    all_releases: [current],
  });
  expect(currentOption.value).toBe("");
  expect(currentOption.label).toStartWith("Current · ");
  expect(currentOption.label).toContain(build);
});

test("the picker offers each release's current build by the release's name", () => {
  const national = "microcosm-us-2024-national";
  const local = "microcosm-us-2024-local";
  const entry = (release: string, build: string) => ({
    release_id: `${release}/${build}`,
    date: "20261017T030317Z",
    files: [],
    has_calibration: true,
    release,
    build,
    withdrawn: false,
  });
  const nationalCurrent = entry(national, "populace-us-2024-spm-20260915");
  const localCurrent = entry(local, "populace-us-2024-buildo-acs-local-766b7c7-20261017T030317Z");
  const localNewer = entry(local, "populace-us-2024-buildo-acs-local-15dab735d-20261219T042828Z");
  const currentBuild = (
    item: typeof nationalCurrent,
    role: string,
    isDefault: boolean,
  ) => ({
    release: item.release,
    role,
    build: item.build,
    release_id: item.release_id,
    is_default: isDefault,
    build_artifact_id: "a".repeat(64),
  });
  const options = releaseSelectOptions({
    latest_release_id: nationalCurrent.release_id,
    default_release_id: nationalCurrent.release_id,
    updated_at: null,
    current_builds: [
      currentBuild(nationalCurrent, "national", true),
      currentBuild(localCurrent, "local_area", false),
    ],
    releases: [localNewer, localCurrent, nationalCurrent],
    all_releases: [localNewer, localCurrent, nationalCurrent],
  });
  expect(options.slice(1, 3)).toEqual([
    { value: national, label: `${national} · current` },
    { value: local, label: `${local} · current` },
  ]);
  const label = (id: string) => options.find((option) => option.value === id)?.label ?? "";
  expect(label(localCurrent.release_id)).toEndWith(" · current");
  expect(label(localNewer.release_id)).not.toContain("current");
});

test("a release name is kept for the current request's time", () => {
  const staleTime = (release?: string) =>
    microcosmCalibrationTreeIndexQueryOptions(release, "us").staleTime;
  // A release name follows its release's current build, as the empty request does.
  expect(staleTime("microcosm-us-2024-local")).toBe(LATEST_RELEASE_STALE_TIME_MS);
  expect(staleTime(undefined)).toBe(LATEST_RELEASE_STALE_TIME_MS);
  // A build folder never changes.
  expect(staleTime("microcosm-us-2024-local/populace-us-2024-local-20261017T030317Z")).toBe(
    PUBLISHED_RELEASE_STALE_TIME_MS,
  );
});

test("a run detail the server did not find is not asked for again", () => {
  // A link to a run that no source holds says so at once.
  expect(retryBuildRun(0, new ApiError("Run no-such-run was not found.", 404, null))).toBe(false);
  // Other failures are retried as every query is: up to twice.
  expect(retryBuildRun(0, new ApiError("Telemetry collector request failed (503).", 502, null))).toBe(true);
  expect(retryBuildRun(1, new Error("network"))).toBe(true);
  expect(retryBuildRun(2, new Error("network"))).toBe(false);
});
