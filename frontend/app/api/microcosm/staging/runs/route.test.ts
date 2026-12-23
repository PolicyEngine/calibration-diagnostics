import { expect, test } from "bun:test";

import {
  type BuildTimeline,
  buildTimeline,
} from "@/lib/microcosm/build-monitor";
import type { CollectorTimelines } from "@/lib/microcosm/build-runs";
import {
  INVESTIGATION_NOW_MS,
  UK_BLOCKED_RUN_ID,
  UK_COMPLETED_HUGGING_FACE_RUN_ID,
  US_ABANDONED_HUGGING_FACE_RUN_ID,
  US_FAILED_RUN_ID,
  US_FINISHED_HUGGING_FACE_RUN_ID,
  US_RUNNING_RUN_ID,
  ukBlockedCollectorDocuments,
  ukHuggingFaceRuns,
  usFailedCollectorDocuments,
  usHuggingFaceRuns,
  usRunningCollectorDocuments,
} from "@/lib/microcosm/test-support/collector-run-fixtures";
import type { MicrocosmCountry } from "@policyengine/calibration-tree/countries";
import type { StagingRunSummary } from "@policyengine/calibration-tree/staging-artifact";
import { loadStoredStagingRuns } from "@/lib/microcosm/stored-staging";
import { FakeCollectorStore } from "@/lib/microcosm/test-support/fake-collector-store";
import {
  stagedManifestFor,
  stagedVerificationReport,
} from "@/lib/microcosm/test-support/staged-bundle-fixture";
import { createStagingRunsHandler } from "./route";

type RunList = {
  available: boolean;
  source_repo: string;
  revision: string;
  truncated: boolean;
  runs: StagingRunSummary[];
  incompatible_runs: never[];
  staged_bundles: never[];
};

function huggingFaceList(runs: StagingRunSummary[]): RunList {
  return {
    available: true,
    source_repo: "policyengine/populace-us-staging",
    revision: "main",
    truncated: false,
    runs,
    incompatible_runs: [],
    staged_bundles: [],
  };
}

function handler(
  list: RunList,
  collector: (runIds: readonly string[]) => Promise<CollectorTimelines>,
) {
  const collectorRequests: { country: MicrocosmCountry; runIds: readonly string[] }[] = [];
  const get = createStagingRunsHandler({
    loadRuns: async () => list,
    loadCollectorTimelines: async (country, runIds) => {
      collectorRequests.push({ country, runIds });
      return collector(runIds);
    },
    now: () => INVESTIGATION_NOW_MS,
  });
  return { get, collectorRequests };
}

function timelines(...entries: BuildTimeline[]): Map<string, BuildTimeline> {
  return new Map(entries.map((timeline) => [timeline.run_id, timeline]));
}

async function listRuns(get: (request: Request) => Promise<Response>, country: string) {
  const response = await get(
    new Request(`http://dashboard.test/api/microcosm/staging/runs?country=${country}`),
  );
  expect(response.status).toBe(200);
  return (await response.json()) as {
    available: boolean;
    collector_note: string | null;
    runs: (StagingRunSummary & Record<string, unknown>)[];
  };
}

function byRunId(runs: Record<string, unknown>[]) {
  return Object.fromEntries(runs.map((run) => [run.run_id, run]));
}

test("US runs take the collector's state when the collector has their record", async () => {
  const { get, collectorRequests } = handler(
    huggingFaceList(usHuggingFaceRuns()),
    async () => ({
      timelines: timelines(
        buildTimeline(usFailedCollectorDocuments(), INVESTIGATION_NOW_MS),
        buildTimeline(usRunningCollectorDocuments(), INVESTIGATION_NOW_MS),
      ),
      note: null,
    }),
  );

  const body = await listRuns(get, "us");
  const runs = byRunId(body.runs);

  expect(collectorRequests).toEqual([
    {
      country: "us",
      runIds: [
        US_RUNNING_RUN_ID,
        US_FAILED_RUN_ID,
        US_ABANDONED_HUGGING_FACE_RUN_ID,
        US_FINISHED_HUGGING_FACE_RUN_ID,
      ],
    },
  ]);
  expect(body.collector_note).toBeNull();
  // Hugging Face's order and run list are kept.
  expect(body.runs.map((run) => run.run_id)).toEqual(
    usHuggingFaceRuns().map((run) => run.run_id),
  );
  expect(runs[US_FAILED_RUN_ID]).toMatchObject({
    state_source: "collector",
    status: "failed",
    stage: "release_gates",
    ended_at: "2026-10-20T06:37:45.000Z",
    hugging_face_status: "running",
    hugging_face_stage: "calibrating",
    hugging_face_updated_at: "2026-10-20T06:09:35+00:00",
  });
  expect(runs[US_RUNNING_RUN_ID]).toMatchObject({
    state_source: "collector",
    status: "running",
    stage: "reform_validation",
    heartbeat_at: "2026-10-22T17:16:45.000Z",
    hugging_face_stage: "calibrating",
    hugging_face_updated_at: "2026-10-21T18:59:03+00:00",
  });
  expect(runs[US_FINISHED_HUGGING_FACE_RUN_ID]).toMatchObject({
    state_source: "hugging_face",
    status: "passed",
    stage: "complete",
  });
});

test("runs only the collector knows are not added to the Candidate list", async () => {
  const collectorOnly = buildTimeline(
    { ...usRunningCollectorDocuments(), run_id: "collector-only-run" },
    INVESTIGATION_NOW_MS,
  );
  const { get } = handler(huggingFaceList(usHuggingFaceRuns()), async () => ({
    timelines: timelines(collectorOnly),
    note: null,
  }));

  const body = await listRuns(get, "us");

  expect(body.runs.map((run) => run.run_id)).not.toContain("collector-only-run");
  expect(body.runs).toHaveLength(usHuggingFaceRuns().length);
});

test("a collector failure returns the Hugging Face states with a note", async () => {
  const note =
    "The telemetry collector could not be read (Telemetry collector request failed (503).), so run states come from the Hugging Face staging repository.";
  const { get } = handler(huggingFaceList(usHuggingFaceRuns()), async () => ({
    timelines: new Map(),
    note,
  }));

  const body = await listRuns(get, "us");
  const runs = byRunId(body.runs);

  expect(body.available).toBe(true);
  expect(body.collector_note).toBe(note);
  expect(runs[US_FAILED_RUN_ID]).toMatchObject({
    state_source: "hugging_face",
    status: "stalled",
    stage: "calibrating",
    updated_at: "2026-10-20T06:09:35+00:00",
    hugging_face_status: "running",
  });
});

test("a UK list overlays the collector's record and keeps Hugging Face-only runs", async () => {
  const { get, collectorRequests } = handler(
    { ...huggingFaceList(ukHuggingFaceRuns()), source_repo: "policyengine/populace-uk-staging" },
    async () => ({
      timelines: timelines(
        buildTimeline(ukBlockedCollectorDocuments(), INVESTIGATION_NOW_MS),
      ),
      note: null,
    }),
  );

  const body = await listRuns(get, "uk");
  const runs = byRunId(body.runs);

  expect(collectorRequests.map((request) => request.country)).toEqual(["uk"]);
  expect(runs[UK_BLOCKED_RUN_ID]).toMatchObject({
    state_source: "collector",
    status: "blocked",
    stage: "gate_battery",
    hugging_face_differs: false,
  });
  expect(runs[UK_COMPLETED_HUGGING_FACE_RUN_ID]).toMatchObject({
    state_source: "hugging_face",
    status: "passed",
    hugging_face_status: "completed",
  });
});

test("the collector is told which listed runs Hugging Face records no end for", async () => {
  async function unfinishedRunIdsOf(country: string, runs: StagingRunSummary[]) {
    const requested: (readonly string[] | undefined)[] = [];
    const get = createStagingRunsHandler({
      loadRuns: async () => huggingFaceList(runs),
      loadCollectorTimelines: async (_country, _runIds, _nowMs, options) => {
        requested.push(options?.unfinishedRunIds);
        return { timelines: new Map(), note: null };
      },
      now: () => INVESTIGATION_NOW_MS,
    });
    await listRuns(get, country);
    return requested;
  }

  expect(await unfinishedRunIdsOf("us", usHuggingFaceRuns())).toEqual([
    [US_RUNNING_RUN_ID, US_FAILED_RUN_ID, US_ABANDONED_HUGGING_FACE_RUN_ID],
  ]);
  // Every UK fixture run records its end: one blocked, one completed.
  expect(await unfinishedRunIdsOf("uk", ukHuggingFaceRuns())).toEqual([[]]);
});

test("an unreadable staging repository asks the collector nothing", async () => {
  const { get, collectorRequests } = handler(
    { ...huggingFaceList([]), available: false },
    async () => {
      throw new Error("The collector must not be asked.");
    },
  );

  const body = await listRuns(get, "us");

  expect(body.available).toBe(false);
  expect(body.collector_note).toBeNull();
  expect(collectorRequests).toEqual([]);
});

test("the answer lists staged builds", async () => {
  // The route's own reader, against a fake collector store holding a run, a
  // staged build of the same ID and a staged build without a run.
  const runId = "populace-us-2026-routed-run-20261220T070000Z";
  const stagedOnlyId = "populace-us-2024-b2-20261220T090000Z-v20261220T093000Z";
  const store = new FakeCollectorStore();
  store.addStagingRun({
    country: "us",
    runId,
    files: {
      "progress.json": {
        schema_version: 1,
        run_id: runId,
        status: "passed",
        stage: "complete",
        started_at: "2026-12-20T07:00:00+00:00",
        updated_at: "2026-12-20T09:00:00+00:00",
      },
    },
  });
  for (const [bundleId, stagedAt] of [
    [runId, "2026-12-20T09:10:00.000Z"],
    [stagedOnlyId, "2026-12-20T10:00:00.000Z"],
  ]) {
    const report = stagedVerificationReport();
    store.addStagedBundle({
      country: "us",
      runId: bundleId,
      stagedManifest: stagedManifestFor(bundleId, { report }),
      report,
      stagedAt,
    });
  }
  const restore = store.install();
  const collectorRequests: (readonly string[])[] = [];
  try {
    const get = createStagingRunsHandler({
      loadRuns: loadStoredStagingRuns,
      loadCollectorTimelines: async (_country, runIds) => {
        collectorRequests.push(runIds);
        return { timelines: new Map(), note: null };
      },
      now: () => INVESTIGATION_NOW_MS,
    });

    const body = (await listRuns(get, "us")) as Awaited<ReturnType<typeof listRuns>> & {
      staged_bundles: { run_id: string; has_run: boolean; verdict: string | null }[];
    };

    expect(body.runs.map((run) => run.run_id)).toEqual([runId]);
    expect(
      (body.staged_bundles ?? []).map(({ run_id, has_run, verdict }) => ({ run_id, has_run, verdict })),
    ).toEqual([
      { run_id: stagedOnlyId, has_run: false, verdict: "failed" },
      { run_id: runId, has_run: true, verdict: "failed" },
    ]);
    // The collector's telemetry states are for runs only.
    expect(collectorRequests).toEqual([[runId]]);
  } finally {
    restore();
  }
});
