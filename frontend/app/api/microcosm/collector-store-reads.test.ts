// The release and staging calibration views read the collector's calibration
// tree store, never Hugging Face. Each test runs a route's own handler, with
// its real readers, against a fake store served to `@vercel/blob`; every
// request to Hugging Face is recorded and fails.
import { afterEach, beforeEach, expect, test } from "bun:test";

import diagnosticsFixture from "@/lib/microcosm/fixtures/zz-release/calibration_diagnostics.json";
import releaseManifestFixture from "@/lib/microcosm/fixtures/zz-release/release_manifest.json";
import { clearBuildRunCaches, loadBuildRun, loadBuildRuns } from "@/lib/microcosm/build-runs";
import {
  FakeCollectorStore,
  fakeDocumentSha256,
  type FakeBuild,
} from "@/lib/microcosm/test-support/fake-collector-store";
import { loadStoredStagingTargetChangeDataset } from "@/lib/microcosm/stored-staging";
import { storedPromotionRecordPath } from "@policyengine/calibration-tree/calibration-tree-promotion-records";
import {
  stagingDiagnosticsFixture,
  stagingRunManifest,
} from "@/lib/microcosm/test-support/staging-run-fixture";

import { GET as overview } from "./route";
import { GET as parentBuild } from "./parent-build/route";
import { GET as releases } from "./releases/route";
import { GET as compareStaging } from "./staging/compare/route";
import { GET as stagingRun } from "./staging/run/route";
import { GET as stagingRuns } from "./staging/runs/route";
import { GET as stagingTargetChangeTree } from "./staging/target-change-tree/route";
import { GET as stagingTargetTree } from "./staging/target-tree/route";
import { GET as targetDiagnostics } from "./target-diagnostics/route";
import { GET as targetInvestigation } from "./target-investigation/route";

const COLLECTOR_SETTINGS = [
  "MICROCOSM_TELEMETRY_COLLECTOR_URL",
  "MICROCOSM_BUILD_MONITOR_COLLECTOR_ONLY",
] as const;
const originalCollectorSettings = Object.fromEntries(
  COLLECTOR_SETTINGS.map((name) => [name, process.env[name]]),
);

// A US release build in its own folder, named by releases.json. Each test
// uses its own country and IDs where caches could carry an answer over.
const US_RELEASE = "populace-us-2026-store";
const US_BUILD = "populace-us-2026-store-b1-20261020T000000Z";
const US_RELEASE_ID = `${US_RELEASE}/${US_BUILD}`;
const US_BUILD_MANIFEST = {
  schema_version: 1,
  build_id: US_BUILD,
  gates: { target_compilation: { status: "passed", dropped_target_names: [] } },
};
const US_RELEASES_RECORD = {
  schema_version: 1,
  default: US_RELEASE,
  releases: {
    [US_RELEASE]: {
      role: "national",
      current: US_BUILD,
      builds: { [US_BUILD]: { published_at: "2026-10-20T00:00:00Z", withdrawn: false } },
    },
  },
};
const PARENT_BUILD_MANIFEST = {
  build_id: "populace-us-2026-parent-20261019T000000Z",
  staging: { enabled: true, run_id: "populace-us-build-20261019T000000Z-1a2b3c4d" },
};

// A US staging run whose calibration diagnostics were uploaded with its
// telemetry (a schema 1 run reads `runs/<id>/calibration_diagnostics.json`).
const US_RUN = "populace-us-2026-store-run-20261020T010000Z";
const US_CANDIDATE = "populace-us-2026-store-candidate";

function usRunProgress(status: string, updatedAt = "2026-10-20T02:00:00+00:00") {
  return {
    schema_version: 1,
    run_id: US_RUN,
    candidate_release_id: US_CANDIDATE,
    status,
    stage: status === "passed" ? "complete" : "calibrating",
    started_at: "2026-10-20T01:00:00+00:00",
    updated_at: updatedAt,
  };
}

const US_RUN_MANIFEST = {
  schema_version: 1,
  run_id: US_RUN,
  candidate_release_id: US_CANDIDATE,
  pipeline: { id: "us_fiscal_refresh", version: "2026.10" },
  artifacts: {
    calibration_diagnostics: {
      path: "calibration_diagnostics.json",
      staging_path: `runs/${US_RUN}/calibration_diagnostics.json`,
    },
  },
};

const US_EVENTS = [
  { time: "2026-10-20T01:00:00+00:00", stage: "start", status: "running", message: "started" },
  { time: "2026-10-20T01:30:00+00:00", stage: "calibrating", status: "running", message: "fit" },
]
  .map((event) => JSON.stringify(event))
  .join("\n");

const US_CALIBRATION_PROGRESS = {
  schema_version: 1,
  run_id: US_RUN,
  events: [
    { time: "2026-10-20T01:40:00+00:00", epoch: 10, epochs: 100, loss: 0.5 },
    { time: "2026-10-20T01:50:00+00:00", epoch: 20, epochs: 100, loss: 0.25 },
  ],
};

function usStore(
  runStatus = "passed",
  releaseFiles: FakeBuild["files"] = {},
): FakeCollectorStore {
  const store = new FakeCollectorStore();
  store.addBuild({
    country: "us",
    kind: "release",
    releaseId: US_RELEASE_ID,
    files: {
      calibrationDiagnostics: diagnosticsFixture,
      buildManifest: US_BUILD_MANIFEST,
      releaseManifest: releaseManifestFixture,
      demographics: { households: 2500 },
      parentBuildManifest: PARENT_BUILD_MANIFEST,
      ...releaseFiles,
    },
  });
  store.addReleasesRecord("us", US_RELEASES_RECORD);
  store.addBuild({
    country: "us",
    kind: "staging",
    stagingRunId: US_RUN,
    label: US_CANDIDATE,
    hfRepo: "policyengine/populace-us-staging",
    files: { calibrationDiagnostics: diagnosticsFixture },
  });
  store.addStagingRun({
    country: "us",
    runId: US_RUN,
    files: {
      "progress.json": usRunProgress(runStatus),
      "run_manifest.json": US_RUN_MANIFEST,
      "events.ndjson": US_EVENTS,
      "calibration_progress.json": US_CALIBRATION_PROGRESS,
    },
  });
  return store;
}

let restore: (() => void) | null = null;

function serve(store: FakeCollectorStore): FakeCollectorStore {
  restore = store.install();
  return store;
}

beforeEach(() => {
  clearBuildRunCaches();
  // No collector: the Candidate tab shows the states the copied files record.
  for (const name of COLLECTOR_SETTINGS) delete process.env[name];
});

afterEach(() => {
  restore?.();
  restore = null;
  for (const name of COLLECTOR_SETTINGS) {
    const original = originalCollectorSettings[name];
    if (original == null) delete process.env[name];
    else process.env[name] = original;
  }
  clearBuildRunCaches();
});

function request(path: string): Request {
  return new Request(`https://dashboard.example/calibration/dashboard/api/microcosm${path}`);
}

test("the Overview page reads the default release's current build from the store", async () => {
  const store = serve(usStore());

  const response = await overview(request("?country=us"));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body).toMatchObject({
    release_id: US_RELEASE_ID,
    revision: store.manifest.countries.us!.builds[0].hfCommitSha,
    source: "huggingface_immutable",
    build_manifest: US_BUILD_MANIFEST,
    release_manifest: releaseManifestFixture,
    gates: US_BUILD_MANIFEST.gates,
    calibration: { final_loss: 0.0125, n_records: 2500 },
  });
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the Targets page and the target investigation read the store", async () => {
  const store = serve(usStore());
  const query = `?country=us&release=${encodeURIComponent(US_RELEASE_ID)}`;

  const targets = await targetDiagnostics(request(`/target-diagnostics${query}`));
  const investigation = await targetInvestigation(request(`/target-investigation${query}`));

  expect(targets.status).toBe(200);
  expect((await targets.json()).release_id).toBe(US_RELEASE_ID);
  expect(investigation.status).toBe(200);
  expect(store.huggingFaceRequests).toEqual([]);
});

// A UK record whose default release's current build is `build`.
function ukRecord(release: string, build: string) {
  return {
    schema_version: 1,
    default: release,
    releases: {
      [release]: {
        role: "national",
        current: build,
        builds: { [build]: { published_at: "2026-10-20T00:00:00Z", withdrawn: false } },
      },
    },
  };
}

test("a release whose diagnostics the store has no copy of is unavailable, without asking Hugging Face", async () => {
  const store = new FakeCollectorStore();
  store.addBuild({
    country: "uk",
    kind: "release",
    releaseId: "microcosm-uk-2026-uncopied/uncopied-20261020T000000Z",
    files: { buildManifest: { schema_version: 1 } },
  });
  store.addReleasesRecord("uk", ukRecord("microcosm-uk-2026-uncopied", "uncopied-20261020T000000Z"));
  serve(store);

  const response = await overview(request("?country=uk"));

  expect(response.status).toBe(502);
  expect((await response.json()).detail).toContain("calibration_diagnostics.json");
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a build without an update time has none, rather than one read from Hugging Face", async () => {
  const store = new FakeCollectorStore();
  store.addBuild({
    country: "uk",
    kind: "release",
    releaseId: "microcosm-uk-2024-25-undated/undated-20261020T000000Z",
    updatedAt: null,
    files: { calibrationDiagnostics: diagnosticsFixture },
  });
  store.addReleasesRecord("uk", ukRecord("microcosm-uk-2024-25-undated", "undated-20261020T000000Z"));
  serve(store);

  const response = await overview(request("?country=uk"));

  expect(response.status).toBe(200);
  expect((await response.json()).updated_at ?? null).toBeNull();
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the release list comes from the stored releases.json", async () => {
  const store = serve(usStore());

  const response = await releases(request("/releases?country=us"));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.latest_release_id).toBe(US_RELEASE_ID);
  expect(body.all_releases).toEqual([
    expect.objectContaining({
      release_id: US_RELEASE_ID,
      release: US_RELEASE,
      build: US_BUILD,
      has_calibration: true,
      withdrawn: false,
    }),
  ]);
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a country whose stored copy says it has no releases.json lists the manifest's release builds", async () => {
  const store = new FakeCollectorStore();
  const older = "microcosm-be-2025-store-a1b2c3d-20260823T134247Z";
  const newer = "microcosm-be-2026-store-b2c3d4e-20260823T204826Z";
  store.addBuild({
    country: "be",
    kind: "release",
    releaseId: older,
    files: {
      calibrationDiagnostics: diagnosticsFixture,
      releaseManifest: { dataset_role: "non_default_local_area" },
    },
  });
  store.addBuild({
    country: "be",
    kind: "release",
    releaseId: newer,
    files: { calibrationDiagnostics: diagnosticsFixture, releaseManifest: releaseManifestFixture },
  });
  store.addReleasesRecord("be", null);
  serve(store);

  const response = await releases(request("/releases?country=be"));

  expect(response.status).toBe(200);
  const body = await response.json();
  // Without releases.json no build is current.
  expect(body.latest_release_id).toBeNull();
  expect(body.default_release_id).toBeNull();
  expect(body.current_builds).toEqual([]);
  expect(body.all_releases).toEqual([
    expect.objectContaining({
      release_id: newer,
      date: "20260823T204826Z",
      files: [],
      has_calibration: true,
      is_default: true,
      is_local_area: false,
    }),
    expect.objectContaining({
      release_id: older,
      date: "20260823T134247Z",
      dataset_role: "non_default_local_area",
      is_default: false,
      is_local_area: true,
    }),
  ]);
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a country the store has no releases.json copy for yet fails the release list", async () => {
  const store = new FakeCollectorStore();
  store.addBuild({
    country: "uk",
    kind: "release",
    releaseId: "microcosm-uk-2026-norecord-20261020T000000Z",
    files: { calibrationDiagnostics: diagnosticsFixture },
  });
  serve(store);

  const response = await releases(request("/releases?country=uk"));

  expect(response.status).toBe(502);
  expect((await response.json()).detail).toContain("releases.json");
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the inherited-calibration label reads the build's stored parent build manifest", async () => {
  const store = serve(usStore());

  const response = await parentBuild(
    request(`/parent-build?country=us&release=${encodeURIComponent(US_RELEASE_ID)}`),
  );

  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({
    release_id: US_RELEASE_ID,
    parent_build_id: PARENT_BUILD_MANIFEST.build_id,
    staging_run_id: PARENT_BUILD_MANIFEST.staging.run_id,
  });
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the Candidate tab lists the copied staging runs", async () => {
  const store = serve(usStore());

  const response = await stagingRuns(request("/staging/runs?country=us"));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body).toMatchObject({
    available: true,
    source_repo: "policyengine/populace-us-staging",
    revision: "main",
    truncated: false,
    incompatible_runs: [],
  });
  expect(body.runs).toEqual([
    expect.objectContaining({
      run_id: US_RUN,
      candidate_release_id: US_CANDIDATE,
      status: "passed",
      state_source: "hugging_face",
    }),
  ]);
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a copied run removed from Hugging Face leaves the Candidate list", async () => {
  const store = usStore();
  store.addStagingRun({
    country: "us",
    runId: "populace-us-2026-removed-run",
    removed: true,
    files: {
      "progress.json": { ...usRunProgress("failed"), run_id: "populace-us-2026-removed-run" },
    },
  });
  serve(store);

  const response = await stagingRuns(request("/staging/runs?country=us"));

  expect((await response.json()).runs.map((run: { run_id: string }) => run.run_id)).toEqual([
    US_RUN,
  ]);
});

test("a Candidate tab run reads its copied files and its stored calibration", async () => {
  const store = serve(usStore());

  const response = await stagingRun(request(`/staging/run?country=us&id=${US_RUN}`));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body).toMatchObject({
    available: true,
    source_repo: "policyengine/populace-us-staging",
    revision: "main",
    run_id: US_RUN,
    candidate_release_id: US_CANDIDATE,
    schema_version: 1,
    progress: { status: "passed", candidate_release_id: US_CANDIDATE },
    run_manifest: { artifacts: US_RUN_MANIFEST.artifacts },
    calibration_progress: { events: US_CALIBRATION_PROGRESS.events },
    has_calibration: true,
    calibration: {
      source: "huggingface_live",
      release_id: US_CANDIDATE,
      final_loss: 0.0125,
    },
    state: { state_source: "hugging_face", status: "passed" },
  });
  expect(body.events.map((event: { stage: string }) => event.stage)).toEqual([
    "start",
    "calibrating",
  ]);
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a run the store has no copy of has no documents and no calibration", async () => {
  const store = serve(usStore());

  const response = await stagingRun(request("/staging/run?country=us&id=populace-us-2026-unknown"));

  expect(response.status).toBe(200);
  expect(await response.json()).toMatchObject({
    available: true,
    run_id: "populace-us-2026-unknown",
    progress: null,
    run_manifest: null,
    events: [],
    has_calibration: false,
    calibration: null,
  });
  expect(store.huggingFaceRequests).toEqual([]);
});

// A UK run that staged its dataset bundle: its run manifest declares the
// bundle's receipt, and the receipt the bundle's diagnostics.
function stagedBundleRun(
  runId: string,
  diagnosticsSha256: string,
  status = "uploaded",
  repository = "policyengine/populace-uk-private",
) {
  const receipt = {
    status,
    run_id: runId,
    repository,
    prefix: `staged/${runId}`,
    revision: "a".repeat(40),
    files: { "calibration_diagnostics.json": { sha256: diagnosticsSha256 } },
  };
  const manifest = {
    ...stagingRunManifest(runId, null),
    artifacts: [
      {
        logical_name: "staged_dataset",
        artifact_kind: "sampling_receipt",
        contract_relative_path: "artifacts/staged_dataset.json",
        media_type: "application/json",
        sha256: fakeDocumentSha256(receipt),
        classification: "aggregate",
      },
    ],
  };
  return { "run_manifest.json": manifest, "artifacts/staged_dataset.json": receipt };
}

function ukStagingStore(
  runId: string,
  runFiles: Parameters<FakeCollectorStore["addStagingRun"]>[0]["files"] | null,
  options: { removed?: boolean } = {},
): FakeCollectorStore {
  const store = new FakeCollectorStore();
  store.addBuild({
    country: "uk",
    kind: "staging",
    stagingRunId: runId,
    label: `${runId}-candidate`,
    files: { calibrationDiagnostics: stagingDiagnosticsFixture() },
  });
  if (runFiles) store.addStagingRun({ country: "uk", runId, files: runFiles, ...options });
  else store.addStagingRun({ country: "uk", runId: `${runId}-other`, files: {} });
  return store;
}

async function runCalibration(runId: string) {
  const response = await stagingRun(request(`/staging/run?country=uk&id=${runId}`));
  expect(response.status).toBe(200);
  const body = await response.json();
  return { has_calibration: body.has_calibration, source: body.calibration?.source ?? null };
}

test("a staged bundle run's calibration names its staged bundle as the source", async () => {
  const runId = "uk-store-staged-run";
  const store = serve(
    ukStagingStore(runId, stagedBundleRun(runId, fakeDocumentSha256(stagingDiagnosticsFixture()))),
  );

  expect(await runCalibration(runId)).toEqual({
    has_calibration: true,
    source: "huggingface_staged_bundle",
  });
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a run's calibration needs the tree to hold the diagnostics its files declare", async () => {
  const diagnosticsSha256 = fakeDocumentSha256(stagingDiagnosticsFixture());
  const otherSha256 = "b".repeat(64);
  const cases: [string, Parameters<FakeCollectorStore["addStagingRun"]>[0]["files"], boolean][] = [
    ["uk-store-declared", { "run_manifest.json": stagingRunManifest("uk-store-declared", diagnosticsSha256) }, true],
    // The tree was built from earlier diagnostics than the run now declares.
    ["uk-store-newer", { "run_manifest.json": stagingRunManifest("uk-store-newer", otherSha256) }, false],
    ["uk-store-bundle-newer", stagedBundleRun("uk-store-bundle-newer", otherSha256), false],
    // A staging that failed lands no bundle.
    ["uk-store-bundle-failed", stagedBundleRun("uk-store-bundle-failed", diagnosticsSha256, "failed"), false],
    // Bundles are read only from the country's registered release repository.
    [
      "uk-store-bundle-elsewhere",
      stagedBundleRun("uk-store-bundle-elsewhere", diagnosticsSha256, "uploaded", "someone/else"),
      false,
    ],
  ];
  for (const [runId, files, shown] of cases) {
    const store = serve(ukStagingStore(runId, files));
    const calibration = await runCalibration(runId);
    restore?.();
    restore = null;

    expect({ runId, shown: calibration.has_calibration }).toEqual({ runId, shown });
    expect(store.huggingFaceRequests).toEqual([]);
  }
});

test("a run with a stored tree but no current copy of its files has no calibration", async () => {
  const runId = "uk-store-uncopied";
  for (const store of [
    ukStagingStore(runId, null),
    ukStagingStore(
      runId,
      { "run_manifest.json": stagingRunManifest(runId, fakeDocumentSha256(stagingDiagnosticsFixture())) },
      { removed: true },
    ),
  ]) {
    serve(store);
    const calibration = await runCalibration(runId);
    const tree = await stagingTargetTree(request(`/staging/target-tree?country=uk&run=${runId}`));
    restore?.();
    restore = null;

    expect(calibration.has_calibration).toBe(false);
    expect(tree.status).toBe(404);
  }
});

test("a finished run's target changes follow a replaced tree", async () => {
  const store = usStore();
  serve(store);
  const before = await loadStoredStagingTargetChangeDataset(US_RUN, US_RELEASE_ID, "us");
  store.addBuild({
    country: "us",
    kind: "staging",
    stagingRunId: US_RUN,
    label: US_CANDIDATE,
    variant: "rebuilt",
    replaceStagingRun: true,
    files: { calibrationDiagnostics: { ...diagnosticsFixture, n_records: 2501 } },
  });

  const after = await loadStoredStagingTargetChangeDataset(US_RUN, US_RELEASE_ID, "us");

  expect(before?.candidate.calibrationProvenance).not.toEqual(after?.candidate.calibrationProvenance);
});

test("a run's target changes follow a changed declaration under the same tree", async () => {
  const runId = "uk-store-redeclared";
  const diagnosticsSha256 = fakeDocumentSha256(stagingDiagnosticsFixture());
  const store = ukStagingStore(runId, {
    "run_manifest.json": stagingRunManifest(runId, diagnosticsSha256),
  });
  store.addBuild({
    country: "uk",
    kind: "release",
    releaseId: "microcosm-uk-2026-redeclared-20261020T000000Z",
    files: { calibrationDiagnostics: stagingDiagnosticsFixture() },
  });
  store.addReleasesRecord("uk", null);
  serve(store);
  const release = "microcosm-uk-2026-redeclared-20261020T000000Z";
  const before = await loadStoredStagingTargetChangeDataset(runId, release, "uk");
  // The run now declares other diagnostics than its tree holds.
  store.addStagingRun({
    country: "uk",
    runId,
    files: { "run_manifest.json": stagingRunManifest(runId, "b".repeat(64)) },
  });

  const after = await loadStoredStagingTargetChangeDataset(runId, release, "uk");

  expect(before).not.toBeNull();
  expect(after).toBeNull();
});

test("a store without the country's staging run copies says so", async () => {
  const store = new FakeCollectorStore();
  serve(store);

  const runs = await stagingRuns(request("/staging/runs?country=uk"));
  const run = await stagingRun(request("/staging/run?country=uk&id=uk-store-anything"));
  const builds = await loadBuildRuns("staging", "uk");

  expect(runs.status).toBe(200);
  expect(await runs.json()).toMatchObject({ available: false, runs: [] });
  expect(await run.json()).toMatchObject({ available: false, has_calibration: false });
  expect(builds.problems.map((problem) => problem.run_id)).toEqual(["hugging-face-history"]);
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the staging target tree is built from the run's stored diagnostics", async () => {
  const store = serve(usStore());

  const response = await stagingTargetTree(
    request(`/staging/target-tree?country=us&run=${US_RUN}`),
  );

  expect(response.status).toBe(200);
  expect(await response.json()).toMatchObject({ releaseId: US_CANDIDATE });
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a run without a stored tree has no staging target tree", async () => {
  const store = usStore();
  store.addStagingRun({
    country: "us",
    runId: "populace-us-2026-treeless",
    files: { "progress.json": { ...usRunProgress("running"), run_id: "populace-us-2026-treeless" } },
  });
  serve(store);

  const response = await stagingTargetTree(
    request("/staging/target-tree?country=us&run=populace-us-2026-treeless"),
  );

  expect(response.status).toBe(404);
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the staging comparison compares the stored candidate with the stored release", async () => {
  const store = serve(usStore());

  const response = await compareStaging(
    request(`/staging/compare?country=us&run=${US_RUN}`),
  );

  expect(response.status).toBe(200);
  expect(await response.json()).toMatchObject({ available: true, run_id: US_RUN });
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the target-change tree compares the stored candidate with a stored release", async () => {
  const store = serve(usStore());

  const response = await stagingTargetChangeTree(
    request(
      `/staging/target-change-tree?country=us&run=${US_RUN}&release=${encodeURIComponent(US_RELEASE_ID)}`,
    ),
  );

  expect(response.status).toBe(200);
  // The fixtures carry no loss attribution, so the tree says so; the run's
  // stored diagnostics were found.
  expect((await response.json()).reason).not.toBe(
    "This staging run has not uploaded calibration diagnostics yet.",
  );
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the Build progress tab reads the copied run files when Hugging Face run files are on", async () => {
  const store = serve(usStore("running"));

  const list = await loadBuildRuns("staging", "us");
  const detail = await loadBuildRun("staging", "us", US_RUN).catch((error: unknown) => error);

  expect(list.available).toBe(true);
  expect(list.problems).toEqual([]);
  expect(list.runs.map((run) => run.run_id)).toEqual([US_RUN]);
  expect(detail).toMatchObject({ run: { run_id: US_RUN } });
  expect(store.huggingFaceRequests).toEqual([]);
});

// --- each release's current build ------------------------------------------

interface RecordedRelease {
  release: string;
  role: string;
  current: string | null;
  builds: string[];
}

// A releases.json whose default release is `defaultRelease`.
function releasesRecordOf(defaultRelease: string, recorded: RecordedRelease[]) {
  return {
    schema_version: 1,
    default: defaultRelease,
    releases: Object.fromEntries(
      recorded.map((entry) => [
        entry.release,
        {
          role: entry.role,
          current: entry.current,
          builds: Object.fromEntries(
            entry.builds.map((build) => [
              build,
              { published_at: "2026-10-20T00:00:00Z", withdrawn: false },
            ]),
          ),
        },
      ]),
    ),
  };
}

function addReleaseBuilds(
  store: FakeCollectorStore,
  country: "us" | "uk" | "nz",
  buildFolderIds: string[],
  files: FakeBuild["files"] = { calibrationDiagnostics: diagnosticsFixture },
) {
  for (const releaseId of buildFolderIds) {
    store.addBuild({ country, kind: "release", releaseId, files });
  }
}

function storedBuildArtifactId(store: FakeCollectorStore, country: "us" | "uk", releaseId: string) {
  return store.manifest.countries[country]!.builds.find((build) => build.releaseId === releaseId)!
    .buildArtifactId;
}

test("each release's current build is listed and opens by its name", async () => {
  const national = "microcosm-us-2024-national-named";
  const nationalCurrent = "populace-us-2024-named-n2-20261021T000000Z";
  const nationalOlder = "populace-us-2024-named-n1-20261020T000000Z";
  const local = "microcosm-us-2024-local-named";
  const localCurrent = "populace-us-2024-named-l1-20261017T030317Z";
  // Published after the local-area release's current build, but not made current.
  const localNewer = "populace-us-2024-named-l2-20261019T042828Z";
  const store = new FakeCollectorStore();
  addReleaseBuilds(store, "us", [
    `${national}/${nationalOlder}`,
    `${national}/${nationalCurrent}`,
    `${local}/${localCurrent}`,
    `${local}/${localNewer}`,
  ]);
  store.addReleasesRecord(
    "us",
    releasesRecordOf(national, [
      { release: national, role: "national", current: nationalCurrent, builds: [nationalOlder, nationalCurrent] },
      { release: local, role: "local_area", current: localCurrent, builds: [localCurrent, localNewer] },
    ]),
  );
  serve(store);

  const inventory = await releases(request("/releases?country=us"));

  expect(inventory.status).toBe(200);
  const listed = await inventory.json();
  expect(listed.default_release_id).toBe(`${national}/${nationalCurrent}`);
  expect(listed.current_builds).toEqual([
    {
      release: national,
      role: "national",
      build: nationalCurrent,
      release_id: `${national}/${nationalCurrent}`,
      is_default: true,
      build_artifact_id: storedBuildArtifactId(store, "us", `${national}/${nationalCurrent}`),
    },
    {
      release: local,
      role: "local_area",
      build: localCurrent,
      release_id: `${local}/${localCurrent}`,
      is_default: false,
      build_artifact_id: storedBuildArtifactId(store, "us", `${local}/${localCurrent}`),
    },
  ]);
  for (const [release, build] of [[national, nationalCurrent], [local, localCurrent]]) {
    const response = await overview(request(`?country=us&release=${release}`));
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({
      release_id: `${release}/${build}`,
      current_release: release,
      selection_mode: "release_record",
    });
  }
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a release name opens its new current build once releases.json changes", async () => {
  const release = "microcosm-uk-2024-25-national-moving";
  const first = "uk-frs-moving-a-20261020T000000Z";
  const second = "uk-frs-moving-b-20261021T000000Z";
  const store = new FakeCollectorStore();
  addReleaseBuilds(store, "uk", [`${release}/${first}`, `${release}/${second}`]);
  const recordWithCurrent = (current: string) =>
    releasesRecordOf(release, [
      { release, role: "national", current, builds: [first, second] },
    ]);
  store.addReleasesRecord("uk", recordWithCurrent(first));
  serve(store);

  const before = await overview(request(`?country=uk&release=${release}`));
  store.addReleasesRecord("uk", recordWithCurrent(second));
  const after = await overview(request(`?country=uk&release=${release}`));

  expect([before.status, after.status]).toEqual([200, 200]);
  expect((await before.json()).release_id).toBe(`${release}/${first}`);
  expect((await after.json()).release_id).toBe(`${release}/${second}`);
});

test("a current build without a stored tree has its own answer", async () => {
  const release = "microcosm-nz-2026-national-pending";
  const stored = "microcosm-nz-2026-pending-a-20261020T000000Z";
  const pending = "microcosm-nz-2026-pending-b-20261021T000000Z";
  const store = new FakeCollectorStore();
  addReleaseBuilds(store, "nz", [`${release}/${stored}`]);
  store.addReleasesRecord(
    "nz",
    releasesRecordOf(release, [
      { release, role: "national", current: pending, builds: [stored, pending] },
    ]),
  );
  serve(store);

  const answers = await Promise.all([
    overview(request("?country=nz")),
    overview(request(`?country=nz&release=${release}`)),
    targetDiagnostics(request("/target-diagnostics?country=nz")),
  ]);

  for (const response of answers) {
    expect(response.status).toBe(409);
    expect(await response.json()).toEqual({
      error: "current_build_not_stored",
      country: "nz",
      release,
      build: pending,
      release_id: `${release}/${pending}`,
      detail: `No stored calibration tree yet: ${release} · ${pending}`,
    });
  }
  expect(store.huggingFaceRequests).toEqual([]);
});

test("the release \"latest\" is no longer a request and is not found", async () => {
  const store = usStore();
  // The collector still names a latest build in the tree manifest (until
  // 4.2 · 1 deletes the field); the dashboard no longer reads it.
  const countryManifest = store.manifest.countries.us!;
  countryManifest.latestReleaseBuildArtifactId = countryManifest.builds.find(
    (build) => build.releaseId === US_RELEASE_ID,
  )!.buildArtifactId;
  serve(store);

  const response = await overview(request("?country=us&release=latest"));

  expect(response.status).toBe(404);
});

// --- the shown build's verification report and promotion record -------------

const US_VERIFICATION_REPORT = {
  schema_version: 1,
  kind: "microcosm_verification_report",
  verdict: "failed",
  release_candidate: true,
  release: US_RELEASE,
  build: US_BUILD,
  build_commit: "a".repeat(40),
  verification_commit: "b".repeat(40),
  verified_at: "2026-10-20T03:00:00Z",
  check_results_sha256: "c".repeat(64),
  files: [],
  groups: {
    build: {
      mode: "enforce",
      verdict: "passed",
      entries: 4,
      blocking: [],
      waived: ["target_compilation.dropped_targets"],
    },
    promotion: {
      mode: "enforce",
      verdict: "failed",
      entries: 2,
      blocking: ["release_comparison.national_loss"],
      waived: [],
    },
  },
};

test("the shown build's verification report is read from its copy", async () => {
  const store = serve(usStore("passed", { verificationReport: US_VERIFICATION_REPORT }));

  const response = await overview(request("?country=us"));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.verification).toEqual({
    verdict: "failed",
    release_candidate: true,
    release: US_RELEASE,
    build: US_BUILD,
    verified_at: "2026-10-20T03:00:00Z",
    groups: {
      build: {
        mode: "enforce",
        verdict: "passed",
        blocking: [],
        waived: ["target_compilation.dropped_targets"],
      },
      promotion: {
        mode: "enforce",
        verdict: "failed",
        blocking: ["release_comparison.national_loss"],
        waived: [],
      },
    },
  });
  expect(body.verification_problem).toBeNull();
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a build without a stored report shows none", async () => {
  serve(usStore());

  const body = await (await overview(request("?country=us"))).json();

  expect(body.verification).toBeNull();
  expect(body.verification_problem).toBeNull();
});

test("a current build's promotion record is shown", async () => {
  const store = usStore();
  store.addPromotionRecord({
    country: "us",
    release: US_RELEASE,
    build: US_BUILD,
    acceptedAt: "2026-10-20T12:05:00Z",
    promotion: {
      change: "promote",
      previous_current: "populace-us-2026-store-b0-20261019T000000Z",
      withdrawn_build: null,
      verification_report_sha256: "d".repeat(64),
      forced_reason: "The release owner accepted the national loss change.",
    },
  });
  serve(store);

  const body = await (await overview(request("?country=us"))).json();

  expect(body.promotion).toEqual({
    change: "promote",
    accepted_at: "2026-10-20T12:05:00Z",
    previous_current: "populace-us-2026-store-b0-20261019T000000Z",
    forced_reason: "The release owner accepted the national loss change.",
  });
});

test("a build without a promotion record shows none", async () => {
  serve(usStore());

  const body = await (await overview(request("?country=us"))).json();

  expect(body.promotion).toBeNull();
  expect(body.promotion_problem).toBeNull();
});

test("an unreadable promotion record is named, and the build still opens", async () => {
  const store = usStore("passed", { verificationReport: US_VERIFICATION_REPORT });
  // A record the package refuses, as one written by a newer collector may be.
  store.objects.set(
    storedPromotionRecordPath("us", US_RELEASE, US_BUILD),
    new TextEncoder().encode(JSON.stringify({ schema_version: 1 })),
  );
  serve(store);

  const response = await overview(request("?country=us"));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.release_id).toBe(US_RELEASE_ID);
  expect(body.verification.verdict).toBe("failed");
  expect(body.promotion).toBeNull();
  expect(body.promotion_problem).toStartWith("Promotion record could not be read: ");
});

test("the parent build of a release's current build is not kept at the CDN", async () => {
  serve(usStore());

  const byName = await parentBuild(request(`/parent-build?country=us&release=${US_RELEASE}`));
  const byFolder = await parentBuild(
    request(`/parent-build?country=us&release=${encodeURIComponent(US_RELEASE_ID)}`),
  );

  expect(byName.status).toBe(200);
  expect((await byName.json()).release_id).toBe(US_RELEASE_ID);
  // A release name follows its current build, which a promotion changes.
  expect(byName.headers.get("Cache-Control")).toBe("no-store");
  expect(byName.headers.get("Vercel-CDN-Cache-Control")).toBeNull();
  // A build folder ID's answer never changes.
  expect(byFolder.headers.get("Vercel-CDN-Cache-Control")).toContain("max-age=3600");
});

test("the parent build of a current build without a stored tree has its own answer", async () => {
  const release = "microcosm-nz-2026-national-pending";
  const stored = "microcosm-nz-2026-pending-a-20261020T000000Z";
  const pending = "microcosm-nz-2026-pending-b-20261021T000000Z";
  const store = new FakeCollectorStore();
  addReleaseBuilds(store, "nz", [`${release}/${stored}`]);
  store.addReleasesRecord(
    "nz",
    releasesRecordOf(release, [
      { release, role: "national", current: pending, builds: [stored, pending] },
    ]),
  );
  serve(store);

  const response = await parentBuild(request(`/parent-build?country=nz&release=${release}`));

  expect(response.status).toBe(409);
  expect(response.headers.get("Cache-Control")).toBe("no-store");
  expect((await response.json()).release_id).toBe(`${release}/${pending}`);
});
