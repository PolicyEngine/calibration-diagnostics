// The Staging page's readers of staged builds, and which current build it
// compares a candidate with. Staged builds are the bundles the collector's
// staging index records under `stagedBundles`, each with copies of its staged
// manifest and verification report. The country's stored releases.json names
// each release's current build, and a candidate's copied run manifest names
// its pipeline. Each test runs the real readers against a fake collector store
// served to `@vercel/blob`; every request to Hugging Face is recorded and
// fails. Each test uses its own run IDs, since the readers cache calibrations
// by build.
import { afterEach, expect, test } from "bun:test";

import diagnosticsFixture from "@/lib/microcosm/fixtures/zz-release/calibration_diagnostics.json";
import { stagingCandidateEntries } from "@/lib/microcosm/staging-candidates";
import {
  loadStoredStagingCalibration,
  loadStoredStagingRun,
  loadStoredStagingRuns,
  resolveStoredStagingComparisonRelease,
} from "@/lib/microcosm/stored-staging";
import {
  FakeCollectorStore,
  fakeCommit,
  fakeDocumentSha256,
} from "@/lib/microcosm/test-support/fake-collector-store";
import {
  stagedManifestFor,
  stagedVerificationReport,
} from "@/lib/microcosm/test-support/staged-bundle-fixture";
import {
  stagingDiagnosticsFixture,
  stagingRunManifest,
} from "@/lib/microcosm/test-support/staging-run-fixture";

const US_STAGING_REPO = "policyengine/populace-us-staging";
const UK_STAGING_REPO = "policyengine/populace-uk-staging";
const UK_RELEASE_REPO = "policyengine/populace-uk-private";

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

function serve(store: FakeCollectorStore): FakeCollectorStore {
  restore = store.install();
  return store;
}

afterEach(() => {
  restore?.();
  restore = null;
});

/** A US run's progress document, last updated at `updatedAt`. */
function usRunProgress(runId: string, updatedAt: string) {
  return {
    schema_version: 1,
    run_id: runId,
    candidate_release_id: `${runId}-candidate`,
    status: "passed",
    stage: "complete",
    started_at: "2026-12-20T07:00:00+00:00",
    updated_at: updatedAt,
  };
}

/** Stores a staged build with its report; returns the report. */
function addReportedBundle(
  store: FakeCollectorStore,
  runId: string,
  stagedAt: string,
  reportChanges: Record<string, unknown> = {},
  diagnosticsSha256: string | null = null,
) {
  const report = stagedVerificationReport(reportChanges);
  store.addStagedBundle({
    country: "us",
    runId,
    stagedManifest: stagedManifestFor(runId, { report, diagnosticsSha256 }),
    report,
    stagedAt,
  });
  return report;
}

test("staged builds are listed with their runs or alone", async () => {
  // A bundle a driver staged with its build's staging run ID shares that
  // run's ID; a bundle staged from a finished build folder has the staging
  // command's default ID, `<build>-v<verified_at>` or the build's name.
  const sharedId = "populace-us-2026-listed-run-20261220T070000Z";
  const verifiedFormId = "populace-us-2024-b2-20261220T090000Z-v20261220T093000Z";
  const buildNameId = "populace-us-2024-b1-20261219T090000Z";
  const removedId = "populace-us-2024-b0-20261218T090000Z-v20261218T093000Z";
  const store = new FakeCollectorStore();
  store.addStagingRun({
    country: "us",
    runId: sharedId,
    files: { "progress.json": usRunProgress(sharedId, "2026-12-20T09:00:00+00:00") },
  });
  addReportedBundle(store, sharedId, "2026-12-20T08:30:00.000Z", {
    verdict: "passed",
    release_candidate: true,
  });
  addReportedBundle(store, verifiedFormId, "2026-12-20T10:00:00.000Z");
  store.addStagedBundle({
    country: "us",
    runId: buildNameId,
    stagedManifest: stagedManifestFor(buildNameId, { expiresAt: null }),
    report: null,
    stagedAt: "2026-12-19T10:00:00.000Z",
  });
  store.addStagedBundle({
    country: "us",
    runId: removedId,
    stagedManifest: stagedManifestFor(removedId),
    report: null,
    removed: true,
  });
  serve(store);

  const list = await loadStoredStagingRuns(0, "us");

  expect(list.runs.map((run) => run.run_id)).toEqual([sharedId]);
  const reported = {
    expires_at: "2027-01-19T10:00:00Z",
    release: "microcosm-us-2024-national",
    build: "populace-us-2024-b2-20261220T090000Z",
    problem: null,
  };
  expect(list.staged_bundles).toEqual([
    {
      ...reported,
      run_id: verifiedFormId,
      staged_at: "2026-12-20T10:00:00.000Z",
      verdict: "failed",
      release_candidate: false,
      has_run: false,
    },
    {
      ...reported,
      run_id: sharedId,
      staged_at: "2026-12-20T08:30:00.000Z",
      verdict: "passed",
      release_candidate: true,
      has_run: true,
    },
    {
      run_id: buildNameId,
      staged_at: "2026-12-19T10:00:00.000Z",
      expires_at: null,
      verdict: null,
      release_candidate: null,
      release: null,
      build: null,
      has_run: false,
      problem: null,
    },
  ]);
  // The picker's entries: the shared ID once, with its run and its staged
  // build; each other bundle alone; newest first.
  expect(
    stagingCandidateEntries(list.runs, list.staged_bundles).map((entry) => ({
      id: entry.run_id,
      run: entry.run?.run_id ?? null,
      verdict: entry.staged_bundle ? entry.staged_bundle.verdict ?? "no report" : null,
    })),
  ).toEqual([
    { id: verifiedFormId, run: null, verdict: "failed" },
    { id: sharedId, run: sharedId, verdict: "passed" },
    { id: buildNameId, run: null, verdict: "no report" },
  ]);
  expect(store.huggingFaceRequests).toEqual([]);
});

test("an index written before staged builds were copied lists none", async () => {
  const runId = "populace-us-2026-unstaged-run-20261220T070000Z";
  const store = new FakeCollectorStore();
  store.addStagingRun({
    country: "us",
    runId,
    files: { "progress.json": usRunProgress(runId, "2026-12-20T09:00:00+00:00") },
  });
  serve(store);

  const list = await loadStoredStagingRuns(0, "us");

  expect(list.runs.map((run) => run.run_id)).toEqual([runId]);
  expect(list.staged_bundles).toEqual([]);
});

test("a staged build's detail holds its report's groups", async () => {
  const runId = "populace-us-2024-b3-20261221T090000Z-v20261221T093000Z";
  const store = new FakeCollectorStore();
  addReportedBundle(store, runId, "2026-12-21T10:00:00.000Z");
  serve(store);

  const detail = await loadStoredStagingRun(runId, 0, "us");

  expect(detail).toMatchObject({
    available: true,
    run_id: runId,
    progress: null,
    run_manifest: null,
    events: [],
    has_calibration: false,
    calibration: null,
  });
  expect(detail.staged_bundle).toEqual({
    run_id: runId,
    staged_at: "2026-12-21T10:00:00.000Z",
    expires_at: "2027-01-19T10:00:00Z",
    verdict: "failed",
    release_candidate: false,
    release: "microcosm-us-2024-national",
    build: "populace-us-2024-b2-20261220T090000Z",
    has_run: false,
    problem: null,
    modes: { build: "enforce", promotion: "report" },
    blocking: { build: ["target_compilation", "weight_sum"], promotion: [] },
    waived: { build: ["state_income_tax_ny"], promotion: [] },
    verified_at: "2026-12-20T09:30:00Z",
    report_problem: null,
  });
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a staged build's report that can't be parsed gives its problem, and the summary stays", async () => {
  // The collector's summary doesn't read `waived`; the dashboard's parser
  // refuses a report without it.
  const runId = "populace-us-2024-b4-20261221T090000Z-v20261221T093000Z";
  const store = new FakeCollectorStore();
  const report = stagedVerificationReport();
  const groups = report.groups as Record<string, Record<string, unknown>>;
  delete groups.build.waived;
  store.addStagedBundle({
    country: "us",
    runId,
    stagedManifest: stagedManifestFor(runId, { report }),
    report,
  });
  serve(store);

  const detail = await loadStoredStagingRun(runId, 0, "us");

  expect(detail.staged_bundle).toMatchObject({
    verdict: "failed",
    modes: { build: "enforce", promotion: "report" },
    blocking: { build: ["target_compilation", "weight_sum"], promotion: [] },
    waived: null,
    verified_at: null,
    report_problem: expect.any(String),
  });
  expect(detail.staged_bundle?.report_problem).not.toBe("");
});

test("a staged build without a report shows none", async () => {
  const unreportedId = "populace-us-2024-b5-20261222T090000Z";
  const problemId = "populace-us-2024-b6-20261222T090000Z-v20261222T093000Z";
  const store = new FakeCollectorStore();
  store.addStagedBundle({
    country: "us",
    runId: unreportedId,
    stagedManifest: stagedManifestFor(unreportedId),
    report: null,
  });
  // A bundle the collector recorded a problem for: its report copy is not
  // read, though the summary holds a verdict.
  const report = stagedVerificationReport();
  store.addStagedBundle({
    country: "us",
    runId: problemId,
    stagedManifest: stagedManifestFor(problemId, { report, changes: { expires_at: "soon" } }),
    report,
  });
  serve(store);

  const unreported = await loadStoredStagingRun(unreportedId, 0, "us");
  const withProblem = await loadStoredStagingRun(problemId, 0, "us");
  const neither = await loadStoredStagingRun("populace-us-2024-unknown", 0, "us");

  expect(unreported.staged_bundle).toEqual({
    run_id: unreportedId,
    staged_at: "2026-12-20T10:00:00.000Z",
    expires_at: "2027-01-19T10:00:00Z",
    verdict: null,
    release_candidate: null,
    release: null,
    build: null,
    has_run: false,
    problem: null,
    modes: null,
    blocking: null,
    waived: null,
    verified_at: null,
    report_problem: null,
  });
  expect(withProblem.staged_bundle).toMatchObject({
    verdict: "failed",
    problem: "expires_at is not a UTC time",
    waived: null,
    verified_at: null,
    report_problem: null,
  });
  expect(neither.staged_bundle).toBeNull();
  const reportPath = store.stagingIndex("us").stagedBundles![problemId].files[
    "verification_report.json"
  ]!.path;
  expect(store.requests).not.toContain(reportPath);
});

// A UK run that staged its dataset bundle: its run manifest declares the
// bundle's receipt, and the receipt names the repository the bundle landed
// in and the bundle's diagnostics.
function runWithReceipt(runId: string, diagnosticsSha256: string, repository: string) {
  const receipt = {
    status: "uploaded",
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

function ukRunWithReceiptStore(runId: string, repository: string): FakeCollectorStore {
  const store = new FakeCollectorStore();
  store.addBuild({
    country: "uk",
    kind: "staging",
    stagingRunId: runId,
    label: `${runId}-candidate`,
    hfRepo: repository,
    files: { calibrationDiagnostics: stagingDiagnosticsFixture() },
  });
  store.addStagingRun({
    country: "uk",
    runId,
    files: runWithReceipt(runId, fakeDocumentSha256(stagingDiagnosticsFixture()), repository),
  });
  return store;
}

async function ukRunCalibration(runId: string) {
  const detail = await loadStoredStagingRun(runId, 0, "uk");
  return { has_calibration: detail.has_calibration, source: detail.calibration?.source ?? null };
}

test("a receipt naming the staging repo gives the bundle's calibration", async () => {
  for (const [runId, repository] of [
    ["uk-staged-in-staging-repo", UK_STAGING_REPO],
    // UK bundles staged before they moved stay in the release repository.
    ["uk-staged-in-release-repo", UK_RELEASE_REPO],
  ]) {
    const store = serve(ukRunWithReceiptStore(runId, repository));
    const calibration = await ukRunCalibration(runId);
    restore?.();
    restore = null;

    expect({ runId, ...calibration }).toEqual({
      runId,
      has_calibration: true,
      source: "huggingface_staged_bundle",
    });
    expect(store.huggingFaceRequests).toEqual([]);
  }
});

test("a receipt naming another repo gives none", async () => {
  for (const [runId, repository] of [
    // Another country's staging repository.
    ["uk-staged-in-us-staging-repo", US_STAGING_REPO],
    ["uk-staged-elsewhere", "someone/else"],
  ]) {
    serve(ukRunWithReceiptStore(runId, repository));
    const calibration = await ukRunCalibration(runId);
    restore?.();
    restore = null;

    expect({ runId, ...calibration }).toEqual({ runId, has_calibration: false, source: null });
  }
});

/** A US staged build without a run, with a stored tree of `diagnosticsFixture`. */
function stagedBuildWithTree(
  runId: string,
  { listedSha256 = fakeDocumentSha256(diagnosticsFixture), problem = undefined as string | undefined } = {},
): FakeCollectorStore {
  const store = new FakeCollectorStore();
  store.addBuild({
    country: "us",
    kind: "staging",
    stagingRunId: runId,
    label: "populace-us-2024-b2-20261220T090000Z",
    hfRepo: US_STAGING_REPO,
    files: { calibrationDiagnostics: diagnosticsFixture },
  });
  const report = stagedVerificationReport();
  store.addStagedBundle({
    country: "us",
    runId,
    stagedManifest: stagedManifestFor(runId, { report, diagnosticsSha256: listedSha256 }),
    report,
    stagedAt: "2026-12-20T10:00:00.000Z",
    ...(problem ? { problem } : {}),
  });
  return store;
}

test("a staged build without a run shows its tree's calibration", async () => {
  const runId = "populace-us-2024-b2-20261220T090000Z-v20261220T093000Z";
  const store = serve(stagedBuildWithTree(runId));

  const detail = await loadStoredStagingRun(runId, 0, "us");
  const calibration = await loadStoredStagingCalibration(runId, 0, "us");

  expect(detail).toMatchObject({
    available: true,
    run_id: runId,
    progress: null,
    has_calibration: true,
    calibration: {
      source: "huggingface_staged_bundle",
      // The candidate release is the build its report names.
      release_id: "populace-us-2024-b2-20261220T090000Z",
    },
    staged_bundle: { verdict: "failed", has_run: false },
  });
  expect(calibration).toMatchObject({
    source: "huggingface_staged_bundle",
    release_id: "populace-us-2024-b2-20261220T090000Z",
    updated_at: "2026-12-20T10:00:00.000Z",
    hf_commit_sha: fakeCommit(runId),
  });
  expect(store.huggingFaceRequests).toEqual([]);
});

test("a staged build without a run shows no calibration its staged manifest doesn't list", async () => {
  for (const [runId, store] of [
    // The tree holds other diagnostics than the staged manifest lists.
    ["populace-us-2024-b7-20261220T090000Z", stagedBuildWithTree("populace-us-2024-b7-20261220T090000Z", { listedSha256: "b".repeat(64) })],
    // The collector found the bundle's files unusable.
    ["populace-us-2024-b8-20261220T090000Z", stagedBuildWithTree("populace-us-2024-b8-20261220T090000Z", { problem: "no staged_manifest.json" })],
  ] as const) {
    serve(store);
    const detail = await loadStoredStagingRun(runId, 0, "us");
    restore?.();
    restore = null;

    expect({ runId, shown: detail.has_calibration }).toEqual({ runId, shown: false });
  }
});

test("a staged build whose run the index refuses is shown without the run", async () => {
  // The collector refused the run's copies: its progress document names
  // another run. The Candidate list shows the staged build alone, and its
  // answer is the staged build's, without the refused run's documents.
  const runId = "populace-us-2024-b9-20261220T090000Z-v20261220T093000Z";
  const store = stagedBuildWithTree(runId);
  store.addStagingRun({
    country: "us",
    runId,
    files: { "progress.json": usRunProgress("populace-us-2026-another-run", "2026-12-20T09:00:00+00:00") },
    problem: "progress.json names another run",
  });
  serve(store);

  const list = await loadStoredStagingRuns(0, "us");
  const detail = await loadStoredStagingRun(runId, 0, "us");
  const calibration = await loadStoredStagingCalibration(runId, 0, "us");

  expect(list.staged_bundles.map((bundle) => [bundle.run_id, bundle.has_run])).toEqual([[runId, false]]);
  expect(detail).toMatchObject({
    progress: null,
    run_manifest: null,
    has_calibration: true,
    staged_bundle: { verdict: "failed", has_run: false },
  });
  expect(calibration).toMatchObject({ source: "huggingface_staged_bundle" });
});

test("a staged build without a run whose staged manifest copy is unreadable shows no calibration", async () => {
  const runId = "populace-us-2024-b10-20261220T090000Z-v20261220T093000Z";
  const store = stagedBuildWithTree(runId);
  const stagedManifestPath = store.stagingIndex("us").stagedBundles![runId].files["staged_manifest.json"]!.path;
  store.objects.delete(stagedManifestPath);
  serve(store);

  // The answer is the staged build's, not an error.
  await expect(loadStoredStagingRun(runId, 0, "us")).resolves.toMatchObject({
    has_calibration: false,
    calibration: null,
    staged_bundle: { verdict: "failed", has_run: false },
  });
  await expect(loadStoredStagingCalibration(runId, 0, "us")).resolves.toBeNull();
});

test("a staged build without a tree has its staged manifest copy left unread", async () => {
  const runId = "populace-us-2024-b11-20261221T090000Z-v20261221T093000Z";
  const store = new FakeCollectorStore();
  addReportedBundle(store, runId, "2026-12-21T10:00:00.000Z");
  const stagedManifestPath = store.stagingIndex("us").stagedBundles![runId].files["staged_manifest.json"]!.path;
  serve(store);

  const detail = await loadStoredStagingRun(runId, 0, "us");

  expect(detail.has_calibration).toBe(false);
  expect(store.requests).not.toContain(stagedManifestPath);
});

test("a staged build whose report copy is missing gives its problem, and the summary stays", async () => {
  const runId = "populace-us-2024-b12-20261221T090000Z-v20261221T093000Z";
  const store = new FakeCollectorStore();
  addReportedBundle(store, runId, "2026-12-21T10:00:00.000Z");
  store.objects.delete(store.stagingIndex("us").stagedBundles![runId].files["verification_report.json"]!.path);
  serve(store);

  const detail = await loadStoredStagingRun(runId, 0, "us");

  expect(detail.staged_bundle).toMatchObject({
    verdict: "failed",
    blocking: { build: ["target_compilation", "weight_sum"], promotion: [] },
    waived: null,
    verified_at: null,
    report_problem: expect.any(String),
  });
});

test("a staged build is compared with its release's current build", async () => {
  const national = "microcosm-us-2024-national";
  const local = "microcosm-us-2024-local";
  const nationalBuild = "populace-us-2024-n1-20261210T000000Z";
  const localBuild = "populace-us-2024-l1-20261211T000000Z";
  const localRunId = "populace-us-2024-l2-20261221T000000Z-v20261221T010000Z";
  const nationalRunId = "populace-us-2024-n2-20261221T000000Z-v20261221T010000Z";
  const store = new FakeCollectorStore();
  for (const [release, build] of [[national, nationalBuild], [local, localBuild]]) {
    store.addBuild({
      country: "us",
      kind: "release",
      releaseId: `${release}/${build}`,
      files: { calibrationDiagnostics: diagnosticsFixture },
    });
  }
  store.addReleasesRecord("us", {
    schema_version: 1,
    default: national,
    releases: {
      [national]: {
        role: "national",
        current: nationalBuild,
        builds: { [nationalBuild]: { published_at: "2026-12-10T00:00:00Z", withdrawn: false } },
      },
      [local]: {
        role: "local_area",
        current: localBuild,
        builds: { [localBuild]: { published_at: "2026-12-11T00:00:00Z", withdrawn: false } },
      },
    },
  });
  addReportedBundle(store, localRunId, "2026-12-21T02:00:00.000Z", {
    release: local,
    build: "populace-us-2024-l2-20261221T000000Z",
  });
  addReportedBundle(store, nationalRunId, "2026-12-21T02:00:00.000Z", {
    release: national,
    build: "populace-us-2024-n2-20261221T000000Z",
  });
  serve(store);

  expect(await resolveStoredStagingComparisonRelease(localRunId, "us")).toEqual({
    release_id: `${local}/${localBuild}`,
    release: local,
    build: localBuild,
    local_area_candidate: true,
  });
  expect(await resolveStoredStagingComparisonRelease(nationalRunId, "us")).toEqual({
    release_id: `${national}/${nationalBuild}`,
    release: national,
    build: nationalBuild,
    local_area_candidate: false,
  });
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
