import { expect, test } from "bun:test";

import type { StagingComparison } from "@policyengine/calibration-tree/staging-artifact";
import type { StoredStagingComparisonRelease } from "@/lib/microcosm/stored-staging";
import { createStagingCompareHandler } from "./route";

const DENSE_RELEASE = "microcosm-uk-2024-25-dense";
const DENSE_CURRENT_BUILD = "uk-local-candidate-f100-s42-20261018T000432Z-0a0b0c0d";
const LOCAL_CANDIDATE_RUN = "uk-local-candidate-f100-s42-20261019T000432Z-ee5c2dbe";
const US_NATIONAL_RELEASE = "microcosm-us-2024-national";
const US_CURRENT_BUILD = "populace-us-2024-spm-receipts-20260923";

// The route passes a loaded comparison through unchanged, so the stub
// carries only the field the Staging page reads to name the compared
// release, not a whole comparison.
function loadedComparison(runId: string, releaseId: string): StagingComparison {
  return {
    available: true,
    run_id: runId,
    a: { release_id: releaseId },
  } as unknown as StagingComparison;
}

function handler(resolved: StoredStagingComparisonRelease) {
  const calls: { resolved: string[]; loaded: Array<[string, string, string]> } = {
    resolved: [],
    loaded: [],
  };
  const get = createStagingCompareHandler({
    resolveComparisonRelease: async (runId, country) => {
      calls.resolved.push(`${country}:${runId}`);
      return resolved;
    },
    loadComparison: async (runId, releaseId, _revalidate, country) => {
      calls.loaded.push([country, runId, releaseId]);
      return loadedComparison(runId, releaseId);
    },
  });
  return { get, calls };
}

test("a US candidate's comparison names the default release's current build", async () => {
  const resolved: StoredStagingComparisonRelease = {
    release_id: `${US_NATIONAL_RELEASE}/${US_CURRENT_BUILD}`,
    release: US_NATIONAL_RELEASE,
    build: US_CURRENT_BUILD,
    local_area_candidate: false,
  };
  const { get, calls } = handler(resolved);
  const response = await get(new Request("http://dashboard.test/api/microcosm/staging/compare?country=us&run=us-run"));
  expect(await response.json()).toEqual({
    available: true,
    run_id: "us-run",
    a: { release_id: resolved.release_id },
    comparison_release: resolved,
  });
  expect(calls.loaded).toEqual([["us", "us-run", resolved.release_id]]);
});

test("a UK local-area candidate's comparison names the local-area release's current build", async () => {
  const resolved: StoredStagingComparisonRelease = {
    release_id: `${DENSE_RELEASE}/${DENSE_CURRENT_BUILD}`,
    release: DENSE_RELEASE,
    build: DENSE_CURRENT_BUILD,
    local_area_candidate: true,
  };
  const { get, calls } = handler(resolved);
  const response = await get(new Request(
    `http://dashboard.test/api/microcosm/staging/compare?country=uk&run=${LOCAL_CANDIDATE_RUN}`,
  ));
  expect(await response.json()).toEqual({
    available: true,
    run_id: LOCAL_CANDIDATE_RUN,
    a: { release_id: resolved.release_id },
    comparison_release: resolved,
  });
  expect(calls.resolved).toEqual([`uk:${LOCAL_CANDIDATE_RUN}`]);
  expect(calls.loaded).toEqual([["uk", LOCAL_CANDIDATE_RUN, resolved.release_id]]);
});

test("an explicitly requested release is compared as requested", async () => {
  const { get, calls } = handler({
    release_id: `${DENSE_RELEASE}/${DENSE_CURRENT_BUILD}`,
    release: DENSE_RELEASE,
    build: DENSE_CURRENT_BUILD,
    local_area_candidate: true,
  });
  const response = await get(new Request(
    `http://dashboard.test/api/microcosm/staging/compare?country=uk&run=${LOCAL_CANDIDATE_RUN}&release=some-release`,
  ));
  expect(calls.resolved).toEqual([]);
  expect(calls.loaded).toEqual([["uk", LOCAL_CANDIDATE_RUN, "some-release"]]);
  expect((await response.json()).comparison_release).toBeNull();
});
