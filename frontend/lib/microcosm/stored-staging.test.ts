// Which current build the Staging page compares a candidate with, read from
// the collector's store: the country's stored releases.json names each
// release's current build, and the candidate's copied run manifest names its
// pipeline.
import { afterEach, expect, test } from "bun:test";

import diagnosticsFixture from "@/lib/microcosm/fixtures/zz-release/calibration_diagnostics.json";
import { resolveStoredStagingComparisonRelease } from "@/lib/microcosm/stored-staging";
import { FakeCollectorStore } from "@/lib/microcosm/test-support/fake-collector-store";
import { stagingRunManifest } from "@/lib/microcosm/test-support/staging-run-fixture";

const NATIONAL = "microcosm-uk-2024-25-national-compared";
const NATIONAL_CURRENT = "uk-frs-calibration-attempt-20261219T200441Z-ec078bb0";
const LOCAL_AREA = "microcosm-uk-2024-25-dense-compared";
const LOCAL_AREA_CURRENT = "uk-local-candidate-f100-s42-20261219T095552Z-512d2059";
// Published after the local-area release's current build, and never made
// current: the newest published local-area build is not the compared one.
const LOCAL_AREA_NEWER = "uk-local-candidate-f100-s42-20261222T010000Z-0c0ffee0";

const LOCAL_AREA_RUN = "uk-local-candidate-f100-s42-20261223T000000Z-1a2b3c4d";
const NATIONAL_RUN = "uk-frs-calibration-attempt-20261223T000000Z-5e6f7a8b";

let restore: (() => void) | null = null;

afterEach(() => {
  restore?.();
  restore = null;
});

function runManifest(runId: string, pipelineId: string) {
  return {
    ...stagingRunManifest(runId, null),
    pipeline: { id: pipelineId, version: "2026.12" },
  };
}

function ukStore(): FakeCollectorStore {
  const store = new FakeCollectorStore();
  for (const releaseId of [
    `${NATIONAL}/${NATIONAL_CURRENT}`,
    `${LOCAL_AREA}/${LOCAL_AREA_CURRENT}`,
    `${LOCAL_AREA}/${LOCAL_AREA_NEWER}`,
  ]) {
    store.addBuild({
      country: "uk",
      kind: "release",
      releaseId,
      files: { calibrationDiagnostics: diagnosticsFixture },
    });
  }
  const build = (publishedAt: string) => ({ published_at: publishedAt, withdrawn: false });
  store.addReleasesRecord("uk", {
    schema_version: 1,
    default: NATIONAL,
    releases: {
      [NATIONAL]: {
        role: "national",
        current: NATIONAL_CURRENT,
        builds: { [NATIONAL_CURRENT]: build("2026-12-19T20:04:41Z") },
      },
      [LOCAL_AREA]: {
        role: "local_area",
        current: LOCAL_AREA_CURRENT,
        builds: {
          [LOCAL_AREA_CURRENT]: build("2026-12-19T09:55:52Z"),
          [LOCAL_AREA_NEWER]: build("2026-12-22T01:00:00Z"),
        },
      },
    },
  });
  store.addStagingRun({
    country: "uk",
    runId: LOCAL_AREA_RUN,
    files: { "run_manifest.json": runManifest(LOCAL_AREA_RUN, "uk-local-candidate") },
  });
  store.addStagingRun({
    country: "uk",
    runId: NATIONAL_RUN,
    files: { "run_manifest.json": runManifest(NATIONAL_RUN, "uk_national_calibration") },
  });
  restore = store.install();
  return store;
}

test("a local-area candidate is compared with the local-area release's current build", async () => {
  ukStore();

  const compared = await resolveStoredStagingComparisonRelease(LOCAL_AREA_RUN, "uk").catch(
    (error: unknown) => error,
  );

  expect(compared).toEqual({
    release_id: `${LOCAL_AREA}/${LOCAL_AREA_CURRENT}`,
    release: LOCAL_AREA,
    build: LOCAL_AREA_CURRENT,
    local_area_candidate: true,
  });
});

test("a national candidate is compared with the default release's current build", async () => {
  ukStore();

  const compared = await resolveStoredStagingComparisonRelease(NATIONAL_RUN, "uk").catch(
    (error: unknown) => error,
  );

  expect(compared).toEqual({
    release_id: `${NATIONAL}/${NATIONAL_CURRENT}`,
    release: NATIONAL,
    build: NATIONAL_CURRENT,
    local_area_candidate: false,
  });
});
