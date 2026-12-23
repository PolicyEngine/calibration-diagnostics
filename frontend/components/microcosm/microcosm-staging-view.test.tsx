import { expect, test } from "bun:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { buildTimeline } from "@/lib/microcosm/build-monitor";
import {
  candidateRunState,
  type CandidateRunState,
} from "@/lib/microcosm/staging-run-state";
import {
  INVESTIGATION_NOW_MS,
  UK_BLOCKED_RUN_ID,
  US_FAILED_RUN_ID,
  US_RUNNING_RUN_ID,
  ukBlockedCollectorDocuments,
  usFailedCollectorDocuments,
  usRunningCollectorDocuments,
} from "@/lib/microcosm/test-support/collector-run-fixtures";
import type { ViewerZone } from "@/lib/microcosm/viewer-time";
import {
  CandidateOverview,
  HuggingFaceCopyNote,
  isStagedBuildWithoutRun,
  runInternalsReadTheCopy,
  runLabel,
  StageEventTime,
  stagedBuildLabel,
} from "./microcosm-staging-view";

// The failed US run's Hugging Face progress document: its last upload.
const FAILED_RUN_PROGRESS = {
  status: "running",
  stage: "calibrating",
  started_at: "2026-10-19T22:25:40+00:00",
  updated_at: "2026-10-20T06:09:35+00:00",
  calibration: { epoch: 273, epochs: 1500 },
};

function renderOverview(
  runId: string,
  state: CandidateRunState,
  progress: Record<string, unknown>,
  collectorNote: string | null = null,
): string {
  return renderToStaticMarkup(
    createElement(CandidateOverview, {
      candidateReleaseId: runId,
      state,
      progress,
      calibration: null,
      collectorNote,
      zone: null,
    }),
  );
}

test("the failed US run shows the collector's failure and its out-of-date Hugging Face copy", () => {
  const state = candidateRunState(
    FAILED_RUN_PROGRESS,
    buildTimeline(usFailedCollectorDocuments(), INVESTIGATION_NOW_MS),
    INVESTIGATION_NOW_MS,
  );

  const markup = renderOverview(US_FAILED_RUN_ID, state, FAILED_RUN_PROGRESS);

  expect(markup).toContain(">Failed<");
  expect(markup).toContain("Telemetry collector");
  expect(markup).toContain("Failed during Release gates");
  expect(markup).toContain("relative_error=-0.0641635");
  expect(markup).toContain("Hugging Face copy");
  expect(markup).toContain("Running, Calibration, epoch 273 of 1500 · updated");
  expect(markup).not.toContain("Stalled");
});

test("the US run in reform validation shows that stage and its last heartbeat", () => {
  const progress = {
    status: "running",
    stage: "calibrating",
    updated_at: "2026-10-21T18:59:03+00:00",
    calibration: { epoch: 935, epochs: 1500 },
  };
  const state = candidateRunState(
    { ...progress, started_at: null },
    buildTimeline(usRunningCollectorDocuments(), INVESTIGATION_NOW_MS),
    INVESTIGATION_NOW_MS,
  );

  const markup = renderOverview(US_RUNNING_RUN_ID, state, progress);

  expect(markup).toContain(">Running<");
  expect(markup).toContain("Reform validation");
  expect(markup).toContain("Last heartbeat");
  expect(markup).toContain("Running, Calibration, epoch 935 of 1500 · updated");
});

test("a collector failure shows the Hugging Face state and the collector note", () => {
  const note =
    "The telemetry collector could not be read (Telemetry collector request failed (503).), so run states come from the Hugging Face staging repository.";
  const state = candidateRunState(FAILED_RUN_PROGRESS, undefined, INVESTIGATION_NOW_MS);

  const markup = renderOverview(US_FAILED_RUN_ID, state, FAILED_RUN_PROGRESS, note);

  expect(markup).toContain(">Stalled<");
  expect(markup).toContain("Hugging Face staging repository");
  expect(markup).toContain("Calibration, epoch 273 of 1500");
  expect(markup).toContain("Telemetry collector request failed (503).");
  expect(markup).not.toContain("Hugging Face copy");
  expect(markup).not.toContain("Last heartbeat");
});

test("a UK run refused by its acceptance checks shows where, without a copy warning", () => {
  const progress = {
    status: "blocked",
    stage: "blocked",
    updated_at: "2026-10-18T23:45:45+00:00",
  };
  const state = candidateRunState(
    { ...progress, started_at: null },
    buildTimeline(ukBlockedCollectorDocuments(), INVESTIGATION_NOW_MS),
    INVESTIGATION_NOW_MS,
  );

  const markup = renderOverview(UK_BLOCKED_RUN_ID, state, progress);

  expect(markup).toContain(">Blocked<");
  expect(markup).toContain("Refused at Gate battery");
  expect(markup).toContain("Telemetry collector");
  expect(markup).not.toContain("Hugging Face copy");
});

const NEW_YORK: ViewerZone = { timeZone: "America/New_York", locale: "en-US" };

// Some versions of the Unicode locale data put a narrow no-break space
// before "AM" and "PM".
function plain(text: string): string {
  return text.replace(/\u202f/g, " ");
}

test("the candidate's picker label and overview times read in the viewer's zone, named, with no UTC time", () => {
  const state = candidateRunState(
    FAILED_RUN_PROGRESS,
    buildTimeline(usFailedCollectorDocuments(), INVESTIGATION_NOW_MS),
    INVESTIGATION_NOW_MS,
  );

  expect(
    plain(runLabel({ run_id: US_FAILED_RUN_ID, candidate_release_id: US_FAILED_RUN_ID, ...state }, NEW_YORK)),
  ).toBe("Oct 19, 06:23 PM EDT · b5db38");

  const markup = plain(
    renderToStaticMarkup(
      createElement(CandidateOverview, {
        candidateReleaseId: US_FAILED_RUN_ID,
        state,
        progress: FAILED_RUN_PROGRESS,
        calibration: null,
        collectorNote: null,
        zone: NEW_YORK,
      }),
    ),
  );
  // The collector's last update, 06:37:45 UTC on October 20.
  expect(markup).toContain(">Oct 20, 02:37 AM EDT · ");
  // The Hugging Face copy's last upload, 06:09:35 UTC.
  expect(markup).toContain("epoch 273 of 1500 · updated Oct 20, 02:09 AM EDT · ");
  expect(markup).not.toContain("UTC");
});

test("the Run internals note names the copy's update time in the viewer's zone, with no hover text", () => {
  const state = candidateRunState(
    FAILED_RUN_PROGRESS,
    buildTimeline(usFailedCollectorDocuments(), INVESTIGATION_NOW_MS),
    INVESTIGATION_NOW_MS,
  );

  const note = plain(
    renderToStaticMarkup(
      createElement(HuggingFaceCopyNote, { state, progress: FAILED_RUN_PROGRESS, zone: NEW_YORK }),
    ),
  );
  expect(note).toContain("These sections read the run&#x27;s Hugging Face copy (");
  expect(note).toContain("updated Oct 20, 02:09 AM EDT · ");
  expect(note).not.toContain("title=");
});

// The hover text of every overview row.
function rowHoverTexts(markup: string): string[] {
  return [...markup.matchAll(/title="([^"]*)"/g)].map((match) => match[1].replace(/&#x27;/g, "'"));
}

test("an overview time row's hover text is the row's own full text, with no UTC time", () => {
  const state = candidateRunState(
    FAILED_RUN_PROGRESS,
    buildTimeline(usFailedCollectorDocuments(), INVESTIGATION_NOW_MS),
    INVESTIGATION_NOW_MS,
  );
  const london: ViewerZone = { timeZone: "Europe/London", locale: "en-GB" };

  for (const [zone, copyUpdated] of [
    [NEW_YORK, "updated Oct 20, 02:09 AM EDT"],
    [london, "updated 20 Oct, 07:09 BST"],
  ] as const) {
    const titles = rowHoverTexts(
      plain(
        renderToStaticMarkup(
          createElement(CandidateOverview, {
            candidateReleaseId: US_FAILED_RUN_ID,
            state,
            progress: FAILED_RUN_PROGRESS,
            calibration: null,
            collectorNote: null,
            zone,
          }),
        ),
      ),
    );
    // The Hugging Face copy row: what the copy records, then the time.
    expect(titles.find((title) => title.includes("epoch 273 of 1500"))).toMatch(
      new RegExp(`^Running, Calibration, epoch 273 of 1500 · ${copyUpdated} · \\d+d ago$`),
    );
    for (const title of titles) {
      expect(title).not.toContain("UTC");
      expect(title).not.toContain("\n");
    }
  }
});

test("a stage event's start reads in the viewer's zone, named", () => {
  const eventTime = (time: string | null) =>
    plain(renderToStaticMarkup(createElement(StageEventTime, { time, zone: NEW_YORK })));

  expect(eventTime("2026-10-20T06:09:35+00:00")).toBe(
    '<time dateTime="2026-10-20T06:09:35.000Z">Oct 20, 02:09 AM EDT</time>',
  );
  expect(eventTime("not a time")).toBe("not a time");
  expect(eventTime(null)).toBe("—");
});

test("the Run internals note is shown only when those sections read a copy that has fallen behind", () => {
  const behind = candidateRunState(
    FAILED_RUN_PROGRESS,
    buildTimeline(usFailedCollectorDocuments(), INVESTIGATION_NOW_MS),
    INVESTIGATION_NOW_MS,
  );
  expect(behind.hugging_face_differs).toBe(true);

  expect(runInternalsReadTheCopy({ state: behind, run_internals_source: "hugging_face" })).toBe(true);
  // Responses from before the field read the copy.
  expect(runInternalsReadTheCopy({ state: behind })).toBe(true);
  // An unfinished run's Stage timeline and Calibration progress come from
  // the collector's record, so no copy is behind them.
  expect(runInternalsReadTheCopy({ state: behind, run_internals_source: "collector" })).toBe(false);
  expect(
    runInternalsReadTheCopy({
      state: { ...behind, hugging_face_differs: false },
      run_internals_source: "hugging_face",
    }),
  ).toBe(false);
});

// A staged build without a run: a US national build staged from its finished
// build folder, whose report failed its build checks.
const STAGED_BUILD = {
  run_id: "populace-us-2024-b2-20261220T090000Z-v20261220T093000Z",
  staged_at: "2026-12-20T10:00:00.000Z",
  expires_at: "2027-01-19T10:00:00Z",
  verdict: "failed" as const,
  release_candidate: false,
  release: "microcosm-us-2024-national",
  build: "populace-us-2024-b2-20261220T090000Z",
  has_run: false,
  problem: null,
  modes: { build: "enforce" as const, promotion: "report" as const },
  blocking: { build: ["target_compilation", "weight_sum"], promotion: [] },
  waived: { build: ["state_income_tax_ny"], promotion: [] },
  verified_at: "2026-12-20T09:30:00Z",
  report_problem: null,
};

function renderStagedOverview(stagedBundle: typeof STAGED_BUILD | Record<string, unknown>): string {
  return plain(
    renderToStaticMarkup(
      createElement(CandidateOverview, {
        candidateReleaseId: STAGED_BUILD.run_id,
        state: null,
        progress: {},
        calibration: null,
        collectorNote: null,
        zone: NEW_YORK,
        stagedBundle,
      } as Parameters<typeof CandidateOverview>[0]),
    ),
  );
}

// Each overview row as [label, value], in order: a label cell followed by a
// value cell with a title.
function overviewRows(markup: string): [string, string][] {
  const unescape = (text: string) => text.replace(/&#x27;/g, "'");
  return [
    ...markup.matchAll(/<div class="[^"]*">([^<]*)<\/div><div class="[^"]*" title="[^"]*">([^<]*)<\/div>/g),
  ].map((match) => [unescape(match[1]), unescape(match[2])]);
}

test("the overview shows the staged build", () => {
  const rows = Object.fromEntries(overviewRows(renderStagedOverview(STAGED_BUILD)));

  expect(rows).toMatchObject({
    Candidate: STAGED_BUILD.run_id,
    Verdict: "Failed",
    Release: "microcosm-us-2024-national",
    Build: "populace-us-2024-b2-20261220T090000Z",
    "Release candidate": "No",
    "Build checks": "Enforce",
    "Promotion checks": "Report",
    "Failed checks": "Build: target_compilation, weight_sum",
    "Waived checks": "Build: state_income_tax_ny",
    Verified: expect.stringMatching(/^Dec 20, 04:30 AM EST · /),
    Staged: expect.stringMatching(/^Dec 20, 05:00 AM EST · /),
    Expires: expect.stringMatching(/^Jan 19, 05:00 AM EST · /),
  });
  // A staged build without a run has no run state to show.
  for (const runRow of ["Status", "Status from", "Last update", "Current status"]) {
    expect(Object.keys(rows)).not.toContain(runRow);
  }
  expect(Object.keys(rows)).not.toContain("Staged build problem");
});

test("a staged build's problem and a build without a report are shown", () => {
  // The collector's problem: the report copy is then not read.
  const withProblem = Object.fromEntries(
    overviewRows(
      renderStagedOverview({
        ...STAGED_BUILD,
        problem: "expires_at is not a UTC time",
        expires_at: null,
        waived: null,
        verified_at: null,
      }),
    ),
  );
  expect(withProblem["Staged build problem"]).toBe("expires_at is not a UTC time");
  expect(withProblem.Expires).toBe("—");

  // The dashboard's problem with the report copy.
  const withReportProblem = Object.fromEntries(
    overviewRows(
      renderStagedOverview({
        ...STAGED_BUILD,
        waived: null,
        verified_at: null,
        report_problem: "verification_report.json's groups.build.waived is not a list of strings",
      }),
    ),
  );
  expect(withReportProblem["Staged build problem"]).toBe(
    "verification_report.json's groups.build.waived is not a list of strings",
  );

  const unreported = Object.fromEntries(
    overviewRows(
      renderStagedOverview({
        ...STAGED_BUILD,
        verdict: null,
        release_candidate: null,
        release: null,
        build: null,
        modes: null,
        blocking: null,
        waived: null,
        verified_at: null,
      }),
    ),
  );
  expect(unreported.Verdict).toBe("No report");
  for (const reportRow of ["Release", "Build", "Release candidate", "Build checks", "Failed checks"]) {
    expect(Object.keys(unreported)).not.toContain(reportRow);
  }
});

test("a staged build without a run is named in the picker by its build", () => {
  expect(plain(stagedBuildLabel(STAGED_BUILD, NEW_YORK))).toBe(
    "Dec 20, 05:00 AM EST · populace-us-2024-b2-20261220T090000Z",
  );
  expect(plain(stagedBuildLabel({ ...STAGED_BUILD, build: null }, NEW_YORK))).toBe(
    "Dec 20, 05:00 AM EST · populace-us-2024-b2-20261220T090000Z-v20261220T093000Z",
  );
});

test("a run listed with its staged build keeps its run internals", () => {
  const emptyRun = { progress: null, run_manifest: null };
  expect(isStagedBuildWithoutRun({ ...emptyRun, staged_bundle: STAGED_BUILD })).toBe(true);
  // A listed run whose copies hold neither document yet is still a run.
  expect(isStagedBuildWithoutRun({ ...emptyRun, staged_bundle: { ...STAGED_BUILD, has_run: true } })).toBe(
    false,
  );
  expect(isStagedBuildWithoutRun({ ...emptyRun, staged_bundle: null })).toBe(false);
});
