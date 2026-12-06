import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, test } from "bun:test";

import {
  HEARTBEAT_STALE_MS,
  type BuildRunDocuments,
  type BuildTimeline,
  buildTimeline,
  calibrationRate,
  childSpans,
  compactTimeline,
  comparableHistory,
  stopStatistics,
  failureReason,
  forecastCompletion,
  formatStageName,
  gateStatistics,
  isGateStage,
  phaseTotals,
  sameStageSequence,
  solverSegments,
  stageCores,
  stageMemoryBytes,
  stagePhase,
  stageStatistics,
  STALL_MS,
} from "./build-monitor";
import {
  parseStagingEvents,
  parseStagingManifest,
  parseStagingProgress,
} from "@policyengine/calibration-tree/staging-contract";

const T0 = Date.parse("2026-09-26T10:00:00Z");
const min = (n: number) => n * 60_000;
const at = (offsetMs: number) => new Date(T0 + offsetMs).toISOString();

// Version 1: every event is a transition into a stage.
function v1Run(
  runId: string,
  stages: [string, number, string?, Record<string, unknown>?][],
  options: { start?: number; status?: string; end?: [string, number, string?] } = {},
): BuildRunDocuments {
  const start = options.start ?? 0;
  const events: Record<string, unknown>[] = [
    { time: at(start), type: "stage", status: "running", stage: "created", details: {} },
    ...stages.map(([stage, offset, status, details]) => ({
      time: at(start + offset),
      type: "stage",
      status: status ?? "running",
      stage,
      message: null,
      details: details ?? {},
    })),
  ];
  if (options.end) {
    const [stage, offset, message] = options.end;
    events.push({
      time: at(start + offset),
      type: "stage",
      status: stage === "complete" ? "passed" : "failed",
      stage,
      message: message ?? null,
      details: stage === "failed" ? { error_type: "RuntimeError" } : {},
    });
  }
  const last = events[events.length - 1];
  return {
    run_id: runId,
    source: "local",
    country: "us",
    progress: {
      schema_version: 1,
      run_id: runId,
      status: options.status ?? (options.end ? (options.end[0] === "complete" ? "passed" : "failed") : "running"),
      stage: last.stage,
      started_at: at(start),
      updated_at: last.time,
    },
    run_manifest: null,
    calibration_progress: null,
    events,
  };
}

const PASSED_STAGES: [string, number][] = [
  ["target_registry", 0],
  ["load_base_frame", min(1)],
  ["source_inputs", min(2)],
  ["target_compilation", min(10)],
  ["calibrating", min(70)],
  ["export_dataset", min(80)],
  ["manifests", min(85)],
];

function passedRun(runId: string, start: number, scale = 1): BuildRunDocuments {
  return v1Run(
    runId,
    PASSED_STAGES.map(([stage, offset]) => [stage, offset * scale]),
    { start, end: ["complete", min(90) * scale] },
  );
}

describe("buildTimeline, version 1 transitions", () => {
  test("each stage lasts until the next transition", () => {
    const run = buildTimeline(passedRun("a", 0), T0 + min(200));
    expect(run.state).toBe("passed");
    expect(run.pipeline).toBe("US:release-v1");
    expect(run.spans.map((span) => span.stage)).toEqual(PASSED_STAGES.map(([stage]) => stage));
    const compile = run.spans.find((span) => span.stage === "target_compilation")!;
    expect(compile.end_ms! - compile.start_ms).toBe(min(60));
    expect(compile.phase).toBe("compile");
    expect(run.ended_ms).toBe(T0 + min(90));
  });

  test("a failing gate carries its failures and the terminal error", () => {
    const run = buildTimeline(
      v1Run(
        "b",
        [
          ["load_base_frame", 0],
          ["qbi_input_gate", min(5), "failed", { failures: ["QBI signal failed: zero support"] }],
        ],
        { end: ["failed", min(5) + 1000, "Release gates failed: QBI"] },
      ),
      T0 + min(10),
    );
    expect(run.state).toBe("failed");
    const gate = run.spans.find((span) => span.stage === "qbi_input_gate")!;
    expect(gate.status).toBe("failed");
    expect(gate.is_gate).toBe(true);
    expect(gate.failures).toEqual(["QBI signal failed: zero support"]);
    expect(run.failure).toEqual({
      stage: "qbi_input_gate",
      message: "Release gates failed: QBI",
      error_type: "RuntimeError",
      error_code: null,
      failure_class: null,
      diagnostic_reference: null,
      block: null,
    });
  });

  test("re-entering the same stage extends it instead of adding a row", () => {
    const run = buildTimeline(
      v1Run("c", [
        ["release_gates", 0],
        ["release_gates", min(1)],
        ["export_dataset", min(2)],
      ]),
      T0 + min(3),
    );
    expect(run.spans.map((span) => span.stage)).toEqual(["release_gates", "export_dataset"]);
    expect(run.spans[1].end_ms).toBeNull();
    expect(run.current_stage).toBe("export_dataset");
  });

  test("a run silent for longer than the stall limit is stalled and its stage closed", () => {
    const run = buildTimeline(v1Run("d", [["target_compilation", min(1)]]), T0 + min(1) + STALL_MS + 1);
    expect(run.state).toBe("stalled");
    expect(run.spans[0].end_ms).toBe(T0 + min(1));
  });
});

describe("buildTimeline, version 2 lifecycle", () => {
  function v2Event(sequence: number, offset: number, stage: string, status: string, extra: Record<string, unknown> = {}) {
    return {
      schema_version: 2,
      sequence,
      run_id: "uk-1",
      event_type: extra.event_type ?? "stage",
      stage,
      stage_id: stage,
      status,
      time: at(offset),
      timestamp: at(offset),
      message: (extra.message as string) ?? null,
      details: (extra.details as Record<string, unknown>) ?? {},
    };
  }

  const documents: BuildRunDocuments = {
    run_id: "uk-1",
    source: "staging",
    country: "uk",
    progress: {
      schema_version: 2,
      run_id: "uk-1",
      country_code: "GB",
      pipeline: { id: "uk-frs-calibration", version: "0.1.0" },
      started_at: at(0),
      updated_at: at(min(9)),
      status: "running",
      current_stage: "solver_execution",
    },
    run_manifest: null,
    calibration_progress: {
      events: [
        { epoch: 10, epochs: 100, loss: 0.2, time: at(min(8)) },
        { epoch: 20, epochs: 100, loss: 0.1, time: at(min(8) + 10_000) },
        { epoch: 30, epochs: 100, loss: 0.05, time: at(min(8) + 20_000) },
      ],
    },
    events: [
      v2Event(1, 0, "created", "started"),
      v2Event(2, 1000, "input_pinning", "completed"),
      v2Event(3, 2000, "target_compilation", "started"),
      v2Event(4, min(6), "target_compilation", "completed"),
      v2Event(5, min(6), "calibration", "started"),
      v2Event(6, min(7), "solver_execution", "started"),
      v2Event(7, min(8), "calibrating", "progress", {
        event_type: "calibration",
        details: { epoch: 10 },
      }),
    ],
  };

  test("nests stages and skips calibration progress events", () => {
    const run = buildTimeline(documents, T0 + min(9));
    expect(run.pipeline).toBe("GB:uk-frs-calibration");
    expect(run.pipeline_label).toBe("UK FRS calibration");
    expect(run.spans.map((span) => [span.stage, span.depth])).toEqual([
      ["input_pinning", 0],
      ["target_compilation", 0],
      ["calibration", 0],
      ["solver_execution", 1],
    ]);
    // A completion without a start is instantaneous.
    expect(run.spans[0].end_ms).toBe(run.spans[0].start_ms);
    expect(run.current_stage).toBe("calibration");
  });

  test("a nested stage's heartbeat contributes to both stages' memory peaks", () => {
    const run = buildTimeline(
      {
        ...documents,
        events: [
          { ...v2Event(1, 0, "calibration", "started"), resources: { rss_bytes: 2e9 } },
          { ...v2Event(2, min(1), "solver_execution", "started"), resources: { rss_bytes: 3e9 } },
          {
            ...v2Event(3, min(2), "solver_execution", "progress", { event_type: "heartbeat" }),
            details: undefined,
            resources: { rss_bytes: 8e9 },
          },
          { ...v2Event(4, min(3), "solver_execution", "completed"), resources: { rss_bytes: 4e9 } },
          { ...v2Event(5, min(4), "calibration", "completed"), resources: { rss_bytes: 5e9 } },
          { ...v2Event(6, min(5), "complete", "completed"), resources: { rss_bytes: 10e9 } },
        ],
      },
      T0 + min(5),
    );
    expect(run.spans.map(stageMemoryBytes)).toEqual([8e9, 8e9]);
    expect(stageStatistics([run])[0]?.memory_max_bytes).toBe(8e9);
  });

  test("uses observer elapsed time for completion-only graph nodes", () => {
    const run = buildTimeline(
      {
        ...documents,
        events: [
          v2Event(1, 0, "created", "started"),
          v2Event(2, min(3), "uk.full.target_selection", "completed", {
            event_type: "stage",
            details: { done: 4, total: 10, elapsed_seconds: 30 },
          }),
        ],
      },
      T0 + min(3),
    );

    expect(run.spans[0].end_ms! - run.spans[0].start_ms).toBe(30_000);
    expect(run.spans[0].progress).toEqual([
      { done: 4, total: 10, time_ms: T0 + min(3) },
    ]);
  });

  test("keeps smoke runs apart from full runs of the same pipeline", () => {
    const smoke = buildTimeline(
      { ...documents, progress: { ...documents.progress!, run_kind: "smoke" } },
      T0 + min(9),
    );
    expect(smoke.pipeline).toBe("GB:uk-frs-calibration:smoke");
    expect(smoke.pipeline_label).toBe("UK FRS calibration (smoke)");
  });

  // A calibration dry run (`--dry-run`) registers run kind `dry_run`: it
  // checks its configuration, pins its inputs and stops, so its two stages
  // are the start of every full run's and it ends in minutes.
  function dryRun(runId: string): BuildRunDocuments {
    return {
      run_id: runId,
      source: "staging",
      country: "uk",
      progress: {
        schema_version: 2,
        run_id: runId,
        country_code: "GB",
        pipeline: { id: "uk-frs-calibration", version: "collector-v1" },
        run_kind: "dry_run",
        started_at: at(-min(20)),
        updated_at: at(-min(2)),
        status: "completed",
        current_stage: "complete",
      },
      run_manifest: null,
      calibration_progress: null,
      events: [
        v2Event(1, -min(20), "created", "started"),
        v2Event(2, -min(20), "preflight", "started"),
        v2Event(3, -min(19), "preflight", "completed"),
        v2Event(4, -min(19), "input_pinning", "started"),
        v2Event(5, -min(2), "input_pinning", "completed"),
        v2Event(6, -min(2), "complete", "completed"),
      ],
    };
  }

  const calibrationRun: BuildRunDocuments = {
    ...documents,
    progress: { ...documents.progress!, run_kind: "calibration" },
  };

  test("keeps dry runs apart from full runs of the same pipeline", () => {
    const dry = buildTimeline(dryRun("uk-dry"), T0 + min(9));

    expect(dry.state).toBe("passed");
    expect(dry.pipeline).toBe("GB:uk-frs-calibration:dry_run");
    expect(dry.pipeline_label).toBe("UK FRS calibration (dry run)");
  });

  test("a dry run is not in a calibration run's history or forecast", () => {
    const live = buildTimeline(calibrationRun, T0 + min(9));
    const dry = buildTimeline(dryRun("uk-dry"), T0 + min(9));

    expect(live.pipeline).toBe("GB:uk-frs-calibration");
    expect(comparableHistory(live, [live, dry])).toEqual([]);
    expect(forecastCompletion(live, [live, dry], T0 + min(9))?.basis_runs).toEqual([]);
  });

  test("a spine build is a pipeline of its own", () => {
    // The spine build registers pipeline `uk-frs-spine` and run kind `spine`,
    // so it never shares a calibration run's history.
    const spine = buildTimeline(
      {
        ...calibrationRun,
        run_id: "uk-spine",
        progress: {
          ...calibrationRun.progress!,
          run_id: "uk-spine",
          pipeline: { id: "uk-frs-spine", version: "collector-v1" },
          run_kind: "spine",
          status: "completed",
        },
      },
      T0 + min(9),
    );
    const live = buildTimeline(calibrationRun, T0 + min(9));

    expect(spine.pipeline).toBe("GB:uk-frs-spine");
    expect(spine.pipeline_label).toBe("UK FRS spine");
    expect(comparableHistory(live, [live, spine])).toEqual([]);
  });

  test("reads the solver rate from calibration progress", () => {
    const run = buildTimeline(documents, T0 + min(9));
    const rate = calibrationRate(run.calibration)!;
    expect(rate.seconds_per_epoch).toBe(1);
    expect(rate.remaining_ms).toBe(70_000);
  });

  test("a restarted epoch counter starts a new solver pass", () => {
    const run = buildTimeline(
      {
        ...documents,
        calibration_progress: {
          events: [
            { epoch: 90, epochs: 100, loss: 0.1, time: at(0) },
            { epoch: 10, epochs: 100, loss: 0.2, time: at(1000) },
          ],
        },
      },
      T0 + min(9),
    );
    expect(run.calibration.map((point) => point.pass)).toEqual([0, 1]);
  });
});

describe("gate refusals in completed version 2 runs", () => {
  function completedRun(details: Record<string, unknown>): BuildRunDocuments {
    const event = (sequence: number, offset: number, stage: string, status: string, extra: Record<string, unknown> = {}) => ({
      schema_version: 2,
      sequence,
      run_id: "uk-2",
      event_type: "stage",
      stage,
      stage_id: stage,
      status,
      time: at(offset),
      message: null,
      details: extra,
    });
    return {
      run_id: "uk-2",
      source: "local",
      country: "uk",
      progress: {
        schema_version: 2,
        run_id: "uk-2",
        country_code: "GB",
        pipeline: { id: "uk-local-candidate", version: "0.1.0" },
        started_at: at(0),
        updated_at: at(min(10)),
        status: "completed",
        current_stage: "complete",
      },
      run_manifest: null,
      calibration_progress: null,
      events: [
        event(1, 0, "created", "started"),
        event(2, min(1), "gate_battery", "started"),
        event(3, min(2), "gate_battery", "completed", details),
        event(4, min(10), "complete", "completed"),
      ],
    };
  }

  test("a completed run whose gate battery refused is blocked", () => {
    const run = buildTimeline(
      completedRun({ blocking_failure_count: 2, gate_statuses: { coverage: "failed", fit: "passed", loss: "blocked" } }),
      T0 + min(11),
    );
    expect(run.state).toBe("blocked");
    expect(run.failure?.stage).toBe("gate_battery");
    expect(run.failure?.block).toBeNull();
    expect(run.spans[0].failures).toEqual(["coverage: failed", "loss: blocked"]);
    // The refusal is inferred from gate counts, so no class is counted as recorded.
    const [stop] = stopStatistics([run]);
    expect(stop.failure_classes).toEqual([]);
    expect(stop.reasons.map((reason) => reason.value)).toEqual(["coverage", "loss"]);
  });

  test("a clean gate battery leaves the run finished", () => {
    const run = buildTimeline(completedRun({ blocking_failure_count: 0 }), T0 + min(11));
    expect(run.state).toBe("passed");
  });
});

describe("stage classification", () => {
  test("gates, phases and labels", () => {
    expect(isGateStage("release_gates")).toBe(true);
    expect(isGateStage("base_frame_spm_composition")).toBe(true);
    expect(isGateStage("reform_coverage_smoke")).toBe(true);
    expect(isGateStage("target_registry")).toBe(false);
    expect(stagePhase("scf_wealth_inputs")).toBe("setup");
    expect(stagePhase("target_compilation")).toBe("compile");
    expect(stagePhase("size_search")).toBe("calibrate");
    expect(stagePhase("candidate_h5_creation")).toBe("export");
    expect(formatStageName("hmrc_spi_income_spine")).toBe("HMRC SPI income spine");
  });

  test("groups batched failure lines by their check", () => {
    expect(failureReason("Export input mass failed: farm_income -79.9%")).toBe("Export input mass failed");
  });
});

describe("forecastCompletion", () => {
  const history = [passedRun("h1", -min(1000)), passedRun("h2", -min(800)), passedRun("h3", -min(600))].map(
    (documents) => buildTimeline(documents, T0),
  );

  test("a finished run has nothing left", () => {
    const run = history[0];
    const forecast = forecastCompletion(run, history, T0)!;
    expect(forecast.method).toBe("finished");
    expect(forecast.remaining_p50_ms).toBe(0);
  });

  test("forecasts from the point comparable runs reached the current stage", () => {
    // 20 minutes into a 60-minute target compilation that started at 10 min.
    const live = buildTimeline(
      v1Run("live", PASSED_STAGES.slice(0, 4) as [string, number][]),
      T0 + min(30),
    );
    const forecast = forecastCompletion(live, history, T0 + min(30))!;
    expect(forecast.method).toBe("milestone");
    expect(forecast.basis_runs).toHaveLength(3);
    // 40 min of compilation left plus 20 min after it.
    expect(forecast.remaining_p50_ms).toBe(min(60));
    expect(forecast.remaining_p90_ms!).toBeGreaterThanOrEqual(min(60) * 1.3);
    expect(forecast.fraction_complete).toBeCloseTo(30 / 90);
    expect(forecast.stages.at(-1)!.stage).toBe("manifests");
    expect(forecast.stages.filter((stage) => stage.status === "pending").map((stage) => stage.stage)).toEqual([
      "calibrating",
      "export_dataset",
      "manifests",
    ]);
  });

  test("a slow run scales what is left", () => {
    // Finished stages took twice their typical time.
    const live = buildTimeline(
      v1Run("slow", PASSED_STAGES.slice(0, 5).map(([stage, offset]) => [stage, offset * 2]) as [string, number][]),
      T0 + min(150),
    );
    const forecast = forecastCompletion(live, history, T0 + min(150))!;
    expect(forecast.pace).toBeCloseTo(2);
    // Calibration (10 min typical) started 10 min ago at double pace: its
    // remaining is conditional on past durations, and the 10 min after it
    // doubles to 20.
    expect(forecast.remaining_p50_ms!).toBeGreaterThanOrEqual(min(20));
  });

  test("an overrunning stage is flagged instead of reaching zero", () => {
    const live = buildTimeline(
      v1Run("over", PASSED_STAGES.slice(0, 4) as [string, number][]),
      T0 + min(100),
    );
    const forecast = forecastCompletion(live, history, T0 + min(100))!;
    expect(forecast.overrunning).toBe(true);
    expect(forecast.remaining_p50_ms!).toBeGreaterThan(min(20));
    expect(forecast.note).toContain("longer than in any comparable run");
  });

  test("a stalled run's elapsed time ends at its last sign of life", () => {
    const stalled = buildTimeline(
      v1Run("silent", [
        ["load_base_frame", 0],
        ["target_compilation", min(10)],
      ]),
      T0 + 90 * 24 * 60 * 60 * 1000,
    );
    expect(stalled.state).toBe("stalled");
    const forecast = forecastCompletion(stalled, history, T0 + 90 * 24 * 60 * 60 * 1000)!;
    expect(forecast.elapsed_ms).toBe(min(10));
  });

  test("says so when there is no history", () => {
    const live = buildTimeline(v1Run("alone", [["load_base_frame", 0]]), T0 + min(1));
    const forecast = forecastCompletion(live, [], T0 + min(1))!;
    expect(forecast.method).toBe("none");
    expect(forecast.remaining_p50_ms).toBeNull();
    expect(forecast.note).toContain("No finished run of this pipeline");
  });
});

describe("in-stage progress", () => {
  test("a stage reporting batches gets a measured remaining time", () => {
    const run = buildTimeline(
      v1Run("work", [
        ["target_compilation", 0],
        ["target_compilation", min(10), "running", { batch: 10, batches: 100 }],
        ["target_compilation", min(20), "running", { batch: 20, batches: 100 }],
      ]),
      T0 + min(20),
    );
    expect(run.spans).toHaveLength(1);
    expect(run.spans[0].progress.map((point) => point.done)).toEqual([10, 20]);
    const forecast = forecastCompletion(run, [], T0 + min(20))!;
    expect(forecast.method).toBe("rate_only");
    expect(forecast.stage_work).toEqual({ done: 20, total: 100, remaining_ms: min(80) });
    expect(forecast.remaining_p50_ms).toBe(min(80));
  });
});

describe("cross-run statistics", () => {
  const failed = buildTimeline(
    v1Run(
      "f",
      [
        ["target_compilation", 0],
        ["calibrating", min(60)],
        [
          "release_gates",
          min(70),
          "failed",
          { failures: ["QRF tail concentration failed: bond_assets", "QRF tail concentration failed: farm_income"] },
        ],
      ],
      { end: ["failed", min(71)] },
    ),
    T0 + min(100),
  );
  const runs: BuildTimeline[] = [buildTimeline(passedRun("p", -min(500)), T0), failed];

  test("stage statistics count completed stages of failed runs", () => {
    const stats = stageStatistics(runs);
    const compile = stats.find((stat) => stat.stage === "target_compilation")!;
    expect(compile.samples).toBe(2);
    expect(compile.median_ms).toBe(min(60));
    expect(stats.find((stat) => stat.stage === "release_gates")!.failures).toBe(1);
  });

  test("a stage cut short by a failure or a stall has no finished time", () => {
    const stalled = buildTimeline(
      v1Run("s", [["target_compilation", 0]], { status: "running" }),
      T0 + STALL_MS + min(1),
    );
    expect(stalled.state).toBe("stalled");
    const stats = stageStatistics([...runs, stalled]);
    const gates = stats.find((stat) => stat.stage === "release_gates")!;
    expect(gates.finished_median_ms).toBeNull();
    expect(gates.cut_short).toBe(1);
    // A stage no run finished takes no share of the typical run.
    expect(gates.share).toBe(0);
    const compile = stats.find((stat) => stat.stage === "target_compilation")!;
    // The stalled run's 0-minute compilation counts in the median only.
    expect(compile.samples).toBe(3);
    expect(compile.cut_short).toBe(1);
    expect(compile.finished_median_ms).toBe(min(60));
  });

  test("a stage's longest finished time leaves out runs where it stopped early", () => {
    const stats = stageStatistics(runs);
    // The failed run's gates ran for a minute before failing: the stage's
    // longest time, but not a finished one.
    const gates = stats.find((stat) => stat.stage === "release_gates")!;
    expect(gates.max_ms).toBe(min(1));
    expect(gates.finished_max_ms).toBeNull();
    const compile = stats.find((stat) => stat.stage === "target_compilation")!;
    expect(compile.finished_max_ms).toBe(min(60));
  });

  test("gate statistics measure compute lost and group reasons", () => {
    const [gate] = gateStatistics(runs);
    expect(gate.gate).toBe("release_gates");
    expect(gate.failures).toBe(1);
    expect(gate.median_offset_ms).toBe(min(70));
    expect(gate.reasons).toEqual([{ reason: "QRF tail concentration failed", count: 2 }]);
  });

  test("phase totals add up the run", () => {
    const totals = phaseTotals(runs[0], T0);
    expect(totals.total_ms).toBe(min(90));
    // Target registry (1 min) and target compilation (60 min).
    expect(totals.phases.compile).toBe(min(61));
  });
});


describe("process telemetry (resources, work, heartbeat, failure class)", () => {
  const resources = (cpu: number, rss: number) => ({
    cpu_user_seconds: cpu,
    cpu_system_seconds: 0,
    rss_bytes: rss,
    peak_rss_bytes: rss,
  });
  function instrumented(extra: Record<string, unknown> = {}): BuildRunDocuments {
    const events = [
      { time: at(0), type: "stage", status: "running", stage: "created", details: {} },
      { time: at(0), type: "stage", status: "running", stage: "load_base_frame", details: {}, resources: resources(0, 2e9) },
      { time: at(min(10)), type: "stage", status: "running", stage: "target_compilation", details: {}, resources: resources(3000, 9e9) },
    ];
    return {
      run_id: "inst",
      source: "local",
      country: "us",
      progress: {
        schema_version: 1,
        run_id: "inst",
        status: "running",
        stage: "target_compilation",
        started_at: at(0),
        updated_at: at(min(10)),
        heartbeat_at: at(min(40)),
        resources: resources(4800, 12e9),
        work: {
          stage: "target_compilation",
          done: 531,
          total: 2124,
          unit: "engine batch",
          elapsed_seconds: 1800,
          updated_at: at(min(40)),
          details: { pass_name: "base" },
        },
        ...extra,
      },
      run_manifest: {
        schema_version: 1,
        run_id: "inst",
        identity: { git_commit: "3598c38d", host: { cpu_count: 18, memory_bytes: 128e9, platform: "macOS" }, runtime: { "policyengine-us": "2.2.1" } },
      },
      calibration_progress: null,
      events,
    };
  }

  test("a stage's cores come from CPU seconds over wall seconds", () => {
    const run = buildTimeline(instrumented(), T0 + min(40));
    const [load, compile] = run.spans;
    // 3,000 CPU seconds over 600 s: five cores busy while loading.
    expect(stageCores(load)).toBeCloseTo(5);
    // The open stage uses the heartbeat: 1,800 CPU seconds over 1,800 s.
    expect(stageCores(compile)).toBeCloseTo(1);
    expect(run.identity?.cpu_count).toBe(18);
    expect(run.identity?.git_commit).toBe("3598c38d");
  });

  test.each(["heartbeat", "progress"])("a stage's memory includes an in-stage %s peak", (type) => {
    const documents = instrumented();
    documents.events.splice(2, 0, {
      time: at(min(5)),
      type,
      status: "running",
      stage: "load_base_frame",
      resources: { rss_bytes: 20e9, peak_rss_bytes: 30e9 },
    });
    const run = buildTimeline(documents, T0 + min(40));
    expect(stageMemoryBytes(run.spans[0])).toBe(20e9);
    expect(stageStatistics([run])[0]?.memory_max_bytes).toBe(20e9);
  });

  test("a stage without in-stage RSS samples uses its boundary readings", () => {
    const documents = instrumented();
    documents.events.splice(2, 0, {
      time: at(min(5)),
      type: "heartbeat",
      status: "running",
      stage: "load_base_frame",
      resources: { peak_rss_bytes: 30e9 },
    });
    const run = buildTimeline(documents, T0 + min(40));
    expect(stageMemoryBytes(run.spans[0])).toBe(9e9);
    expect(stageStatistics([run])[0]?.memory_max_bytes).toBe(9e9);
  });

  test("reported batches give the current stage a measured remaining time", () => {
    const run = buildTimeline(instrumented(), T0 + min(40));
    expect(run.spans[1].work?.done).toBe(531);
    const forecast = forecastCompletion(run, [], T0 + min(40))!;
    // 1,800 s for 531 batches, 1,593 left: about 5,400 s.
    expect(forecast.stage_work?.remaining_ms).toBeCloseTo((1800 * 1000 * 1593) / 531, -3);
    expect(forecast.method).toBe("rate_only");
  });

  test("measured batches outrank history for the current stage", () => {
    const history = [passedRun("h1", -min(1000)), passedRun("h2", -min(800))].map((documents) =>
      buildTimeline(documents, T0),
    );
    // Target compilation started at 10 min; 30 of 40 batches done in 30 s,
    // where comparable runs took 60 min for the whole stage.
    const live = buildTimeline(
      {
        ...v1Run("fast", PASSED_STAGES.slice(0, 4) as [string, number][]),
        progress: {
          schema_version: 1,
          run_id: "fast",
          status: "running",
          stage: "target_compilation",
          started_at: at(0),
          updated_at: at(min(10) + 30_000),
          work: {
            stage: "target_compilation",
            done: 30,
            total: 40,
            unit: "engine batch",
            elapsed_seconds: 30,
            updated_at: at(min(10) + 30_000),
            details: {},
          },
        },
      },
      T0 + min(10) + 30_000,
    );
    const forecast = forecastCompletion(live, history, T0 + min(10) + 30_000)!;
    // 10 s of compilation left, then the 20 min comparable runs took after it.
    expect(forecast.remaining_p50_ms).toBe(10_000 + min(20));
    expect(forecast.overrunning).toBe(false);
  });

  test("a missed heartbeat marks the run stalled within minutes", () => {
    const alive = buildTimeline(instrumented(), T0 + min(42));
    expect(alive.state).toBe("running");
    const dead = buildTimeline(instrumented(), T0 + min(40) + HEARTBEAT_STALE_MS + 1);
    expect(dead.state).toBe("stalled");
  });

  test("stops are grouped by how and where runs ended, with only what they recorded", () => {
    const failed = buildTimeline(
      v1Run("gate", [["release_gates", 0]], { end: ["failed", min(200), "Release gates failed: x"] }),
      T0 + min(300),
    );
    failed.failure = { ...failed.failure!, failure_class: "gate_refused" };
    // Went silent 30 minutes in, with no final event.
    const stalled = buildTimeline(
      v1Run("quiet", [
        ["load_base_frame", 0],
        ["target_compilation", min(30)],
      ]),
      T0 + min(30) + STALL_MS + min(1),
    );
    const stops = stopStatistics([failed, stalled, buildTimeline(passedRun("ok", 0), T0)]);
    expect(stops.map((stop) => [stop.outcome, stop.stage, stop.runs])).toEqual([
      ["failed", "release_gates", 1],
      ["stalled", "target_compilation", 1],
    ]);
    expect(stops[0].median_time_at_stop_ms).toBe(min(200));
    expect(stops[0].error_types).toEqual([{ value: "RuntimeError", count: 1 }]);
    expect(stops[0].failure_classes).toEqual([{ value: "gate_refused", count: 1 }]);
    expect(stops[0].reasons).toEqual([{ value: "Release gates failed", count: 1 }]);
    // A silent run reports nothing, and nothing is made up for it.
    expect(stops[1].unexplained).toBe(1);
    expect(stops[1].error_types).toEqual([]);
  });

  test("a failure without a recorded class gets none", () => {
    const crash = buildTimeline(
      v1Run("old-crash", [["export_dataset", 0]], { end: ["failed", min(5), "KeyError: 'weights'"] }),
      T0 + min(10),
    );
    const [stop] = stopStatistics([crash]);
    expect(stop.failure_classes).toEqual([]);
    expect(stop.error_types).toEqual([{ value: "RuntimeError", count: 1 }]);
    expect(stop.unexplained).toBe(0);
  });

  test("a version 2 failure keeps its error code and where the details are", () => {
    const run = buildTimeline(
      {
        run_id: "uk-failed",
        source: "staging",
        country: "uk",
        progress: {
          schema_version: 2,
          run_id: "uk-failed",
          country_code: "GB",
          pipeline: { id: "uk-local-candidate", version: "0.1.0" },
          started_at: at(0),
          updated_at: at(min(30)),
          status: "failed",
          failure: {
            error_code: "BUILD_FAILED",
            error_type: "NodeRejectedError",
            message: "The build failed during target_compilation.",
            local_diagnostic_reference: "logs/uk-failed.txt",
          },
        },
        run_manifest: null,
        calibration_progress: null,
        events: [
          { schema_version: 2, sequence: 1, event_type: "stage", stage_id: "target_compilation", status: "started", timestamp: at(0), details: {} },
          { schema_version: 2, sequence: 2, event_type: "stage", stage_id: "target_compilation", status: "failed", timestamp: at(min(30)), details: {} },
        ],
      },
      T0 + min(31),
    );
    expect(run.failure).toMatchObject({
      stage: "target_compilation",
      error_type: "NodeRejectedError",
      error_code: "BUILD_FAILED",
      diagnostic_reference: "logs/uk-failed.txt",
    });
    const [stop] = stopStatistics([run]);
    expect(stop.error_codes).toEqual([{ value: "BUILD_FAILED", count: 1 }]);
  });
});


describe("delivery to the staging repository", () => {
  test("a version 1 run that failed its write check is flagged local only", () => {
    const documents = v1Run("local", [["target_compilation", 0]]);
    documents.run_manifest = {
      schema_version: 1,
      run_id: "local",
      delivery_check: {
        uploads: "local_only",
        repository: "policyengine/populace-us-staging",
        reason: "no Hugging Face token is configured",
      },
    };
    const run = buildTimeline(documents, T0 + min(1));
    expect(run.delivery).toEqual({
      uploads: "local_only",
      repository: "policyengine/populace-us-staging",
      reason: "no Hugging Face token is configured",
      attempts: null,
      successes: null,
    });
  });

  test("a version 2 run reports what reached the repository", () => {
    const run = buildTimeline(
      {
        ...v1Run("uk", [["calibration", 0]]),
        progress: {
          schema_version: 2,
          run_id: "uk",
          status: "running",
          current_stage: "calibration",
          started_at: at(0),
          updated_at: at(min(1)),
          delivery: {
            mode: "local_and_remote",
            enabled: true,
            configured_repository: "policyengine/populace-uk-staging",
            upload_attempts: 3,
            upload_successes: 0,
            last_error_code: "UPLOAD_FAILED",
            opt_out_reason: null,
          },
        },
      },
      T0 + min(1),
    );
    expect(run.delivery?.uploads).toBe("local_only");
    expect(run.delivery?.reason).toBe("last upload error: UPLOAD_FAILED");
  });
});

describe("solver passes inside calibration", () => {
  interface PassSpec {
    phase?: string;
    // Epoch 0, measured from the start of the run.
    start: number;
    msPerEpoch: number;
    epochs: number;
    // The last logged epoch; defaults to all of them.
    upTo?: number;
  }

  // A version 2 run: top-level stages as [stage, start, end] offsets (end
  // null while it runs) and solver passes logged every 10 epochs.
  function ukRun(
    runId: string,
    start: number,
    stages: [string, number, number | null][],
    passes: PassSpec[],
    options: { status?: string; now?: number } = {},
  ): BuildRunDocuments {
    let sequence = 0;
    const event = (offset: number, stage: string, status: string) => ({
      schema_version: 2,
      sequence: ++sequence,
      run_id: runId,
      event_type: "stage",
      stage,
      stage_id: stage,
      status,
      time: at(start + offset),
      timestamp: at(start + offset),
      message: null,
      details: {},
    });
    const events: Record<string, unknown>[] = [event(0, "created", "started")];
    for (const [stage, from, to] of stages) {
      events.push(event(from, stage, "started"));
      if (to != null) events.push(event(to, stage, "completed"));
    }
    const status = options.status ?? "running";
    const last = Math.max(...stages.map(([, from, to]) => to ?? from));
    if (status === "completed") events.push(event(last, "complete", "completed"));
    const rows = passes.flatMap((pass) => {
      const out: Record<string, unknown>[] = [];
      for (let epoch = 10; epoch <= (pass.upTo ?? pass.epochs); epoch += 10) {
        out.push({
          epoch,
          epochs: pass.epochs,
          loss: 1 / epoch,
          phase: pass.phase ?? null,
          time: at(start + pass.start + epoch * pass.msPerEpoch),
        });
      }
      return out;
    });
    return {
      run_id: runId,
      source: "staging",
      country: "uk",
      progress: {
        schema_version: 2,
        run_id: runId,
        country_code: "GB",
        pipeline: { id: "uk-local-candidate", version: "0.1.0" },
        started_at: at(start),
        updated_at: at(start + Math.max(last, ...rows.map((row) => Date.parse(String(row.time)) - T0 - start))),
        status,
      },
      run_manifest: null,
      calibration_progress: { events: rows },
      events,
    };
  }

  const hour = 60 * min(1);
  // A search pass: 100 epochs at 30 s each, 50 min.
  const search = (startOffset: number, extra: Partial<PassSpec> = {}): PassSpec => ({
    phase: "size_search",
    start: startOffset,
    msPerEpoch: 30_000,
    epochs: 100,
    ...extra,
  });

  // The old layout: cloning and surface resolution before calibration, then
  // eight size-search passes and a gate battery.
  function oldLayoutRun(runId: string, start: number, searchPasses: number): BuildRunDocuments {
    const passes = [
      { start: min(20), msPerEpoch: 30_000, epochs: 100 },
      ...Array.from({ length: searchPasses }, (_, index) => search(min(71) + index * min(51))),
    ];
    const calibrationEnd = min(71) + searchPasses * min(51) + min(1);
    return ukRun(
      runId,
      start,
      [
        ["input_pinning", 0, 1000],
        ["target_compilation", 2000, min(5)],
        ["cloning", min(5), min(6)],
        ["surface_resolution", min(6), min(15)],
        ["calibration", min(15), calibrationEnd],
        ["gate_battery", calibrationEnd, calibrationEnd + min(1)],
      ],
      passes,
      { status: "completed" },
    );
  }

  // The new layout: target compilation does the cloning; calibration runs a
  // dense pass, a long stretch without epochs, then size-search passes.
  const NOW = min(16 * 60);
  const live = buildTimeline(
    ukRun(
      "live",
      0,
      [
        ["input_pinning", 0, 1000],
        ["target_compilation", 2000, 2 * hour],
        ["calibration", 2 * hour, null],
      ],
      [
        { start: 2 * hour + min(40), msPerEpoch: 30_000, epochs: 100 },
        search(5 * hour),
        search(5 * hour + min(50) + 20_000),
        search(6 * hour + min(40) + 40_000, { upTo: 30 }),
      ],
    ),
    T0 + 6 * hour + min(56),
  );

  test("passes are back-dated to epoch 0 and keep their phase", () => {
    expect(live.solver_passes.map((pass) => [pass.index, pass.phase, pass.complete])).toEqual([
      [0, null, true],
      [1, "size_search", true],
      [2, "size_search", true],
      [3, "size_search", false],
    ]);
    // The first row is logged at epoch 10, five minutes in.
    expect(live.solver_passes[0].start_ms).toBe(T0 + 2 * hour + min(40));
  });

  test("calibration splits into setup, passes and stretches without epochs", () => {
    const calibration = live.spans.find((span) => span.stage === "calibration")!;
    const segments = solverSegments(calibration, live, T0 + 6 * hour + min(56));
    expect(segments.map((segment) => [segment.kind, segment.label])).toEqual([
      ["before", "Before the first epoch"],
      ["pass", "Solver pass 1"],
      ["between", "No epochs logged"],
      ["pass", "Solver pass 2 · size search"],
      ["pass", "Solver pass 3 · size search"],
      ["pass", "Solver pass 4 · size search"],
    ]);
    expect(segments[0].end_ms! - segments[0].start_ms).toBe(min(40));
    // The 20 s between search passes folds into the next pass.
    expect(segments[4].start_ms).toBe(segments[3].end_ms!);
    // The running pass stays open.
    expect(segments[5].end_ms).toBeNull();
  });

  test("a pass known from one mid-pass row gets no stretch before it", () => {
    const run = buildTimeline(
      ukRun("single", 0, [["calibration", 0, null]], [{ start: hour, msPerEpoch: 30_000, epochs: 100, upTo: 10 }]),
      T0 + 2 * hour,
    );
    expect(run.solver_passes[0].start_known).toBe(false);
    const segments = solverSegments(run.spans[0], run, T0 + 2 * hour);
    expect(segments.map((segment) => segment.kind)).toEqual(["pass"]);
    expect(segments[0].start_ms).toBe(T0);
  });

  test("a pipeline whose stages moved is not compared with its old layout", () => {
    const old = buildTimeline(oldLayoutRun("old", -10 * 24 * hour, 8), T0);
    expect(sameStageSequence(live, old)).toBe(false);
    expect(sameStageSequence(old, live)).toBe(false);
    // A run of the new layout that stopped in target compilation still matches.
    const early = buildTimeline(
      ukRun("early", -24 * hour, [["input_pinning", 0, 1000], ["target_compilation", 2000, hour]], [], {
        status: "failed",
      }),
      T0,
    );
    expect(sameStageSequence(live, early)).toBe(true);
  });

  test("one stage added to a long pipeline keeps its history", () => {
    const stages = (names: string[]): [string, number, number][] =>
      names.map((name, index) => [name, index * 1000, index * 1000 + 500]);
    const names = Array.from({ length: 12 }, (_, index) => `step_${index}`);
    const before = buildTimeline(ukRun("before", 0, stages(names), [], { status: "completed" }), T0 + hour);
    const after = buildTimeline(
      ukRun("after", 0, stages([...names.slice(0, 6), "new_step", ...names.slice(6)]), [], { status: "completed" }),
      T0 + hour,
    );
    expect(sameStageSequence(after, before)).toBe(true);
  });

  test("expected size-search passes come from past runs and say when the layout differs", () => {
    const history = [
      buildTimeline(oldLayoutRun("old-10", -20 * 24 * hour, 10), T0),
      buildTimeline(oldLayoutRun("old-8", -10 * 24 * hour, 8), T0),
    ];
    const forecast = forecastCompletion(live, [live, ...history], T0 + 6 * hour + min(56))!;
    // Neither old run shares the live run's stage sequence.
    expect(forecast.basis_runs).toEqual([]);
    const solver = forecast.solver!;
    expect(solver.search_passes).toBe(3);
    expect(solver.history_search_passes.sort()).toEqual([10, 8].sort());
    expect(solver.history_same_sequence).toBe(false);
    expect(solver.remaining_passes_p50).toBe(6);
    // Search passes in the live run take 50 min 20 s, idle time included.
    expect(solver.pass_ms).toBe(min(50) + 20_000);
    // The current pass has 70 epochs left at 30 s each.
    expect(solver.remaining_p50_ms).toBe(70 * 30_000 + 6 * (min(50) + 20_000));
    expect(forecast.remaining_p50_ms).toBe(solver.remaining_p50_ms);
    expect(forecast.note).toContain("needed 8–10 size-search passes");
    expect(forecast.note).toContain("earlier stage sequence");
    expect(forecast.note).toContain("about 5–7 more");
    expect(forecast.note).toContain("covers calibration only");
  });

  test("a run that needed more passes than any past run says the count is unknown", () => {
    const history = [buildTimeline(oldLayoutRun("old-2", -20 * 24 * hour, 2), T0)];
    const forecast = forecastCompletion(live, [live, ...history], T0 + 6 * hour + min(56))!;
    expect(forecast.solver!.remaining_passes_p50).toBeNull();
    expect(forecast.remaining_p50_ms).toBe(70 * 30_000);
    expect(forecast.note).toContain("more than any of them");
  });

  test("runs without size search keep the epoch-rate forecast", () => {
    const run = buildTimeline(passedRun("plain", 0), T0 + min(200));
    expect(run.solver_passes).toEqual([]);
    const forecast = forecastCompletion(run, [run], T0 + min(200))!;
    expect(forecast.solver).toBeNull();
  });
});

describe("version 3 outcomes", () => {
  // Three runs of the staging contract's version 3 fixtures, copied from the
  // calibration tree package, which doesn't publish its fixtures (see
  // fixtures/staging-contract/README.md).
  const FIXTURES = join(import.meta.dir, "fixtures", "staging-contract", "v3");
  const fixtureText = (path: string) => readFileSync(join(FIXTURES, path)).toString();
  const fixtureJson = (path: string) => JSON.parse(fixtureText(path)) as Record<string, unknown>;

  // A run folder from the copied Microcosm fixtures, read as the staging page reads it.
  function fixtureRun(root: string, runId: string): BuildRunDocuments {
    return {
      run_id: runId,
      source: "staging",
      country: "uk",
      progress: parseStagingProgress(fixtureJson(`${root}/progress.json`)),
      run_manifest: parseStagingManifest(fixtureJson(`${root}/run_manifest.json`)),
      calibration_progress: null,
      events: parseStagingEvents(fixtureText(`${root}/events.ndjson`)),
    };
  }

  const FIXTURE_END = Date.parse("2026-01-05T00:00:03+00:00");

  test("a run blocked at the terminal gates reads as blocked with its gates", () => {
    const run = buildTimeline(
      fixtureRun("blocked/runs/uk-blocked-v3-fixture", "uk-blocked-v3-fixture"),
      FIXTURE_END + min(1),
    );
    expect(run.schema_version).toBe(3);
    expect(run.state).toBe("blocked");
    expect(run.ended_ms).toBe(FIXTURE_END);
    expect(run.failure).toEqual({
      stage: "gate_battery",
      message: "The gates refused the candidate at terminal (1 blocking failure: uk_target_fit).",
      error_type: null,
      error_code: null,
      failure_class: "gate_refused",
      diagnostic_reference: null,
      block: { phase: "terminal", blocking_failure_count: 1, blocking_gate_ids: ["uk_target_fit"] },
    });
    // The terminal event is a marker, not a stage of its own.
    expect(run.spans.map((span) => span.stage)).toEqual(["target_compilation", "gate_battery"]);
    expect(run.spans[1]).toMatchObject({ refused: true, failures: ["uk_target_fit: failed"] });

    const [stop] = stopStatistics([run]);
    expect(stop).toMatchObject({ outcome: "blocked", stage: "gate_battery", unexplained: 0 });
    expect(stop.failure_classes).toEqual([{ value: "gate_refused", count: 1 }]);
    expect(stop.reasons).toEqual([{ value: "uk_target_fit", count: 1 }]);
  });

  test("a run blocked at preflight, without gate counts, reads as blocked from its block", () => {
    const event = (sequence: number, offset: number, stage: string, status: string, details: Record<string, unknown> = {}) => ({
      schema_version: 3,
      sequence,
      run_id: "uk-preflight",
      event_type: "stage",
      stage,
      stage_id: stage,
      status,
      time: at(offset),
      message: null,
      details,
    });
    const block = { phase: "preflight", blocking_failure_count: 2, blocking_gate_ids: [] };
    const documents: BuildRunDocuments = {
      run_id: "uk-preflight",
      source: "staging",
      country: "uk",
      progress: {
        schema_version: 3,
        run_id: "uk-preflight",
        country_code: "GB",
        pipeline: { id: "uk_local_candidate", version: "2026.10" },
        started_at: at(0),
        updated_at: at(min(5)),
        status: "blocked",
        current_stage: "blocked",
        failure: null,
        block,
      },
      run_manifest: null,
      calibration_progress: null,
      events: [
        event(1, 0, "created", "started"),
        event(2, min(1), "uk.full.gates.preflight", "started"),
        event(3, min(4), "uk.full.gates.preflight", "completed"),
        event(4, min(5), "blocked", "blocked", block),
      ],
    };

    // A recorded end: the run never goes stalled, however long ago it ended.
    const run = buildTimeline(documents, T0 + min(5) + STALL_MS + min(1));
    expect(run.state).toBe("blocked");
    expect(run.failure).toMatchObject({
      stage: null,
      message: "The gates refused the candidate at preflight (2 blocking failures, no gate named).",
      failure_class: "gate_refused",
      block,
    });
    const [stop] = stopStatistics([run]);
    expect(stop).toMatchObject({ outcome: "blocked", stage: "uk.full.gates.preflight", unexplained: 0 });
    expect(stop.failure_classes).toEqual([{ value: "gate_refused", count: 1 }]);
    expect(stop.reasons).toEqual([{ value: "2 blocking failures, no gate named", count: 1 }]);
  });

  test("a version 3 completed run is not inferred blocked from gate counts", () => {
    const documents = fixtureRun("completed-spine/runs/uk-spine-v3-fixture", "uk-spine-v3-fixture");
    const complete = documents.events[documents.events.length - 1];
    // A gate battery that reports blocking failures, before the run completes.
    const gates = {
      ...complete,
      stage: "gate_battery",
      stage_id: "gate_battery",
      message: null,
      details: { blocking_failure_count: 1 },
    };
    const run = buildTimeline(
      {
        ...documents,
        events: [
          ...documents.events.slice(0, -1),
          gates,
          { ...complete, sequence: Number(complete.sequence) + 1 },
        ],
      },
      Date.parse("2026-01-03T00:00:00Z"),
    );
    expect(run.spans.find((span) => span.stage === "gate_battery")?.refused).toBe(true);
    expect(run.state).toBe("passed");
  });

  test("a version 3 failed run carries its code and class into the stop statistics", () => {
    const run = buildTimeline(
      fixtureRun("failed/runs/uk-failed-v3-fixture", "uk-failed-v3-fixture"),
      Date.parse("2026-01-04T00:00:03+00:00"),
    );
    expect(run.state).toBe("failed");
    expect(run.failure).toEqual({
      stage: "input_verification",
      message: "The build failed during input_verification.",
      error_type: "RuntimeError",
      error_code: "BUILD_FAILED",
      failure_class: "error",
      diagnostic_reference: "diagnostics/operator-error.txt",
      block: null,
    });
    const [stop] = stopStatistics([run]);
    expect(stop.error_codes).toEqual([{ value: "BUILD_FAILED", count: 1 }]);
    expect(stop.failure_classes).toEqual([{ value: "error", count: 1 }]);
  });

  test("a collector run closed by a blocked run event reads its block from that event", () => {
    const details = {
      phase: "terminal",
      blocking_failure_count: 3,
      blocking_gate_ids: ["a", "b", "c", "d", "e", "f"],
      gate_statuses: { a: "failed" },
    };
    const run = buildTimeline(
      {
        run_id: "collector-blocked",
        source: "staging",
        country: "uk",
        // The collector's documents keep the version 2 layout.
        progress: {
          schema_version: 2,
          run_id: "collector-blocked",
          country_code: "GB",
          pipeline: { id: "uk_local_candidate", version: "collector-v1" },
          started_at: at(0),
          updated_at: at(min(9)),
          status: "blocked",
          current_stage: "blocked",
          failure: null,
        },
        run_manifest: null,
        calibration_progress: null,
        events: [
          { schema_version: 2, sequence: 1, event_type: "stage", stage_id: "calibrating", status: "started", timestamp: at(0), details: {} },
          { schema_version: 2, sequence: 2, event_type: "stage", stage_id: "calibrating", status: "completed", timestamp: at(min(8)), details: {} },
          { schema_version: 2, sequence: 3, event_type: "stage", stage_id: "blocked", status: "blocked", timestamp: at(min(9)), details },
        ],
      },
      T0 + min(10),
    );
    expect(run.state).toBe("blocked");
    expect(run.ended_ms).toBe(T0 + min(9));
    expect(run.failure?.block).toEqual({
      phase: "terminal",
      blocking_failure_count: 3,
      blocking_gate_ids: ["a", "b", "c", "d", "e", "f"],
    });
    expect(run.failure?.message).toBe(
      "The gates refused the candidate at terminal (3 blocking failures: a, b, c, d, e and 1 more).",
    );
  });
});

describe("the build machine (microcosm-emitter 0.14.0 and later)", () => {
  const GIB = 1024 ** 3;
  let sequence = 0;
  function event(offset: number, stage: string, status: string, producer: string, details: Record<string, unknown> = {}) {
    sequence += 1;
    return {
      schema_version: 2,
      sequence,
      run_id: "us-modal.run",
      event_type: "stage",
      stage,
      stage_id: stage,
      status,
      time: at(offset),
      timestamp: at(offset),
      message: null,
      details,
      resources: null,
      producer_id: producer,
    };
  }
  function reading(memory: number, stages: string[]) {
    return {
      reading: {
        interval_seconds: 30,
        late_seconds: 0,
        stages,
        progress: null,
        process_tree: {
          processes: 2,
          memory_bytes: memory,
          memory_peak_bytes: memory,
          interval_memory_peak_bytes: memory,
          cpu_user_cores: 3,
          cpu_system_cores: 1,
          disk_read_bytes: 0,
          disk_written_bytes: 0,
        },
        machine: { memory_available_bytes: 100 * GIB, cpu_busy_share: 0.1 },
      },
    };
  }
  const environment = {
    kind: "modal_container",
    os: "Linux",
    os_version: "4.4.0",
    architecture: "x86_64",
    cpu_model: "AMD EPYC",
    logical_cpus: 64,
    memory_total_bytes: 512 * GIB,
    cgroup_cpu_limit_cores: null,
    cgroup_memory_limit_bytes: null,
    modal: { task_id: "ta-01", region: "us-east", cloud_provider: "CLOUD_PROVIDER_AWS" },
    emitter_version: "0.14.0",
    python_version: "3.13.13",
  };

  function documents(): BuildRunDocuments {
    sequence = 0;
    const span = (parent: string | null, occurrence = 1) => ({ stage_span: { parent_stage_id: parent, occurrence } });
    return {
      run_id: "us-modal.run",
      source: "staging",
      country: "us",
      progress: {
        schema_version: 2,
        run_id: "us-modal.run",
        pipeline: { id: "us-acs-local-release", version: "collector-v1" },
        started_at: at(0),
        updated_at: at(min(90)),
        heartbeat_at: at(min(90)),
        status: "running",
        current_stage: "calibrate",
      },
      run_manifest: null,
      calibration_progress: null,
      events: [
        event(0, "created", "started", "p1", {
          identity: { git_commit: "abc", modal_resources: { class: "heavy", cpu: 4, cpu_limit: null, memory_mib: 131072 } },
          environment,
        }),
        event(0, "load", "started", "p1", span(null)),
        event(min(1), "load", "progress", "p1", reading(2 * GIB, ["load"])),
        event(min(2), "read_inputs", "started", "p1", span("load")),
        // The end of `read_inputs` never arrived; `stage_pins` is recorded
        // as `load`'s, not as nested in `read_inputs`.
        event(min(3), "stage_pins", "started", "p1", span("load")),
        event(min(4), "stage_pins", "completed", "p1"),
        event(min(10), "load", "completed", "p1"),
        event(min(10), "calibrate", "started", "p1", span(null)),
        event(min(11), "calibrate", "progress", "p1", reading(8 * GIB, ["calibrate"])),
        event(min(41), "calibrate", "progress", "p1", {
          ...reading(9 * GIB, ["calibrate"]),
          sleep: { started_at: at(min(12)), ended_at: at(min(41)), seconds: 29 * 60 },
        }),
        event(min(90), "calibrate", "progress", "p1", reading(10 * GIB, ["calibrate"])),
      ],
    };
  }

  test("a run's readings, sleeps and machines come from its events", () => {
    const timeline = buildTimeline(documents(), T0 + min(91));

    expect(timeline.readings.map((item) => [item.time_ms - T0, item.memory_bytes, item.cpu_cores])).toEqual([
      [min(1), 2 * GIB, 4],
      [min(11), 8 * GIB, 4],
      [min(41), 9 * GIB, 4],
      [min(90), 10 * GIB, 4],
    ]);
    expect(timeline.sleeps).toEqual([{ start_ms: T0 + min(12), end_ms: T0 + min(41), estimated: false, producer_id: "p1" }]);
    expect(timeline.machines.map((machine) => [machine.kind, machine.modal_task_id, machine.request?.cpu])).toEqual([
      ["modal_container", "ta-01", 4],
    ]);
  });

  test("a stage nests in its recorded parent, even when an earlier stage's end is missing", () => {
    const timeline = buildTimeline(documents(), T0 + min(91));
    const depth = Object.fromEntries(timeline.spans.map((span) => [span.stage, span.depth]));

    expect(depth).toEqual({ load: 0, read_inputs: 1, stage_pins: 1, calibrate: 0 });
  });

  test("a stage that ends closes the stages still open inside it", () => {
    const timeline = buildTimeline(documents(), T0 + min(91));
    const readInputs = timeline.spans.find((span) => span.stage === "read_inputs");

    expect(readInputs?.end_ms).toBe(T0 + min(10));
    expect(readInputs?.status).toBe("completed");
  });

  test("a stage that ends leaves open a later stage recorded at its own level", () => {
    const span = (parent: string | null) => ({ stage_span: { parent_stage_id: parent, occurrence: 1 } });
    sequence = 0;
    const run = documents();
    run.events = [
      event(0, "sampling", "started", "p1", span(null)),
      // The next stage's start reached the record before this one's end.
      event(min(10), "construction", "started", "p1", span(null)),
      event(min(10), "sampling", "completed", "p1"),
      event(min(20), "construction", "completed", "p1"),
    ];
    const timeline = buildTimeline(run, T0 + min(91));

    expect(timeline.spans.map((item) => [item.stage, item.depth, item.end_ms! - T0])).toEqual([
      ["sampling", 0, min(10)],
      ["construction", 0, min(20)],
    ]);
  });

  test("an ending stage leaves open a stage nested in a later sibling", () => {
    const span = (parent: string | null) => ({ stage_span: { parent_stage_id: parent, occurrence: 1 } });
    sequence = 0;
    const run = documents();
    run.events = [
      event(0, "first", "started", "p1", span(null)),
      event(min(1), "second", "started", "p1", span(null)),
      event(min(2), "second_part", "started", "p1", span("second")),
      event(min(3), "first", "completed", "p1"),
      event(min(4), "second_part", "completed", "p1"),
      event(min(5), "second", "completed", "p1"),
    ];
    const timeline = buildTimeline(run, T0 + min(91));

    expect(timeline.spans.map((item) => [item.stage, item.depth, item.end_ms! - T0])).toEqual([
      ["first", 0, min(3)],
      ["second", 0, min(5)],
      ["second_part", 1, min(4)],
    ]);
  });

  test("a completion with no start inside a stage is not one of its nested stages", () => {
    sequence = 0;
    const run = documents();
    run.events = [
      event(0, "target_compilation", "started", "p1"),
      // A graph node's completion, which the UK full build reports while the
      // stage runs, with no start of its own.
      event(min(2), "household_weights", "completed", "p1"),
      event(min(3), "solve_inputs", "started", "p1"),
      event(min(4), "solve_inputs", "completed", "p1"),
      event(min(5), "target_compilation", "completed", "p1"),
    ];
    const timeline = buildTimeline(run, T0 + min(91));
    const [compilation] = timeline.spans.filter((item) => item.depth === 0);

    expect(childSpans(timeline, compilation).map((item) => item.stage)).toEqual(["solve_inputs"]);
  });

  test("a top-level stage's nested stages are the ones that started inside it", () => {
    const timeline = buildTimeline(documents(), T0 + min(91));
    const [load, calibrate] = timeline.spans.filter((span) => span.depth === 0);

    expect(childSpans(timeline, load).map((span) => span.stage)).toEqual(["read_inputs", "stage_pins"]);
    expect(childSpans(timeline, calibrate)).toEqual([]);
  });

  test("the run list leaves the readings out and keeps the sleeps and machines", () => {
    const compact = compactTimeline(buildTimeline(documents(), T0 + min(91)));

    expect(compact.readings).toEqual([]);
    expect(compact.sleeps).toHaveLength(1);
    expect(compact.machines).toHaveLength(1);
  });
});
