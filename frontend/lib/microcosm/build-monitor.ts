// Build monitor model. Turns Microcosm staging telemetry — a local run folder
// or a run in the Hugging Face staging repository — into stage spans, a
// completion forecast from comparable past runs, and cross-run timing and
// gate statistics.
//
// Every telemetry schema is supported:
// - version 1 (US fiscal-refresh release): every event is a transition into a
//   stage, so a stage lasts until the next event. Passing gates are silent;
//   failing gates emit a `failed` transition, and `telemetry.fail` appends a
//   terminal `failed` stage carrying the error.
// - version 2 (UK): explicit `started` / `completed` / `failed` events that
//   nest, plus `calibration` events that are progress, not stages.
// - version 3 (UK): version 2 plus a `blocked` run status with the gate phase
//   and gates that refused the candidate, and a class on every failure.

import {
  downsampleReadings,
  type MachineReading,
  type MachineSegment,
  machineReadings,
  machineSegments,
  type SleepBand,
  sleepBands,
} from "@/lib/microcosm/machine-readings";

type JsonObject = Record<string, unknown>;

export type BuildRunSource = "local" | "staging";
// `blocked`: the gates refused the candidate. Version 3 records it as the run's
// status; version 2 UK builds closed such runs as `completed`, so for those the
// monitor reads the gate counts to tell them apart.
export type BuildRunState = "running" | "passed" | "blocked" | "failed" | "stalled";
export type BuildPhase = "setup" | "checks" | "compile" | "calibrate" | "export";

export const BUILD_PHASES: { id: BuildPhase; label: string }[] = [
  { id: "setup", label: "Setup & inputs" },
  { id: "checks", label: "Checks & gates" },
  { id: "compile", label: "Target compilation" },
  { id: "calibrate", label: "Calibration" },
  { id: "export", label: "Export & diagnostics" },
];

// A run with no telemetry for this long is reported as stalled. Matches the
// staging page; a killed process (OOM, jetsam) never writes a terminal event.
export const STALL_MS = 6 * 60 * 60 * 1000;
// A run that sends heartbeats (every 60 s) is stalled once five are missed:
// the process was most likely killed (out of memory, SIGKILL).
export const HEARTBEAT_STALE_MS = 5 * 60 * 1000;
const HISTORY_LIMIT = 12;
const MARKER_STAGES = new Set(["created", "complete", "failed", "blocked"]);
const GATE_PATTERN =
  /(^|_)(gate|gates|check|checks|validation|composition|presence|smoke|audit|evaluation)(_|$)/;

export interface BuildRunDocuments {
  run_id: string;
  source: BuildRunSource;
  country: string;
  progress: JsonObject | null;
  run_manifest: JsonObject | null;
  calibration_progress: JsonObject | null;
  events: JsonObject[];
}

export interface StageSpan {
  stage: string;
  depth: number;
  // False for a completion that arrived with no start, such as a graph
  // node's: it has a span, but is not a stage nested in the open one.
  start_recorded: boolean;
  start_ms: number;
  // null while the stage is still running.
  end_ms: number | null;
  status: "running" | "completed" | "failed";
  message: string | null;
  failures: string[];
  phase: BuildPhase;
  is_gate: boolean;
  // A gate battery that completed but refused the candidate.
  refused: boolean;
  // Work-unit progress the stage reports while it runs (batches, chunks).
  progress: StageProgressPoint[];
  // Batches done of the stage's total, with the time they took, from the
  // run's progress document while the stage runs.
  work: StageWork | null;
  // Resource snapshots at the stage's boundaries. While it runs, the latest
  // heartbeat can supply the end snapshot.
  resources_start: ResourceSnapshot | null;
  resources_end: ResourceSnapshot | null;
  // Largest resident memory sampled while the stage was open.
  rss_max_bytes?: number;
}

// CPU seconds the process has used so far (user and system, finished child
// processes included) and its memory, as a run reports them.
export interface ResourceSnapshot {
  time_ms: number;
  cpu_seconds: number | null;
  rss_bytes: number | null;
  peak_rss_bytes: number | null;
}

export interface StageWork {
  done: number;
  total: number;
  unit: string | null;
  elapsed_seconds: number;
  updated_ms: number;
  details: JsonObject;
}

// Whether a run's telemetry reached the staging repository. `local_only`
// runs kept it on the build machine (no write token, uploads failed, or a
// local-only run); `uploaded` says how many files reached the repository.
// The collector does not know (its record says delivery mode "collector"),
// so a collector record reports the uploads its run's Hugging Face copy
// records, and `unknown` when there is no such record.
export interface RunDelivery {
  uploads: "local_only" | "uploaded" | "disabled" | "unknown";
  repository: string | null;
  reason: string | null;
  attempts: number | null;
  successes: number | null;
}

// What produced a run, from its run manifest.
export interface RunIdentity {
  git_commit: string | null;
  platform: string | null;
  cpu_count: number | null;
  memory_bytes: number | null;
  runtime: Record<string, string>;
}

export interface StageProgressPoint {
  done: number;
  total: number;
  time_ms: number;
}

export interface CalibrationPoint {
  epoch: number | null;
  epochs: number | null;
  loss: number | null;
  time_ms: number;
  // Solver passes restart the epoch counter (size search, refits).
  pass: number;
  phase: string | null;
}

// One run of the solver from epoch 0 to its last logged epoch. A size search
// or refit repeats the solver, so calibration can hold many passes.
export interface SolverPass {
  index: number;
  phase: string | null;
  // Estimated time of epoch 0: the first logged epoch, back-dated at the
  // pass's own rate (the first row is logged some epochs in).
  start_ms: number;
  // False when a single row logged mid-pass gives no rate to back-date with.
  start_known: boolean;
  // The last logged epoch.
  end_ms: number;
  last_epoch: number | null;
  epochs: number | null;
  complete: boolean;
}

export interface BuildFailure {
  stage: string | null;
  message: string | null;
  error_type: string | null;
  // A machine-readable code (version 2 and later), such as BUILD_FAILED.
  error_code: string | null;
  // gate_refused for a refusal by the gates; otherwise the class the run
  // recorded (terminated, interrupted, out_of_memory, error, ...), or null.
  failure_class: string | null;
  // Where the build machine keeps the details (version 2 and later), when it says.
  diagnostic_reference: string | null;
  // The refusal a version 3 run recorded; null when it recorded none (a
  // version 2 refusal is inferred from its gate counts).
  block: RecordedBlock | null;
}

export interface RecordedBlock {
  // The gate phase that refused the candidate: preflight, terminal, ...
  phase: string | null;
  blocking_failure_count: number | null;
  // Empty when the refusal named no gate.
  blocking_gate_ids: string[];
}

export interface BuildTimeline {
  run_id: string;
  source: BuildRunSource;
  country: string;
  pipeline: string;
  pipeline_label: string;
  schema_version: 1 | 2 | 3;
  state: BuildRunState;
  started_ms: number | null;
  updated_ms: number | null;
  ended_ms: number | null;
  current_stage: string | null;
  failure: BuildFailure | null;
  spans: StageSpan[];
  calibration: CalibrationPoint[];
  // A summary of the calibration points, kept when the points are dropped.
  solver_passes: SolverPass[];
  heartbeat_ms: number | null;
  // The latest resources the run reported.
  resources: ResourceSnapshot | null;
  identity: RunIdentity | null;
  delivery: RunDelivery | null;
  // The build machine's readings (downsampled to about `READING_LIMIT`, and
  // none in a run list), its sleeps and the machine each producer ran on.
  readings: MachineReading[];
  sleeps: SleepBand[];
  machines: MachineSegment[];
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function obj(value: unknown): JsonObject | null {
  return value != null && typeof value === "object" && !Array.isArray(value)
    ? (value as JsonObject)
    : null;
}

function timeMs(value: unknown): number | null {
  const text = str(value);
  if (!text) return null;
  const parsed = Date.parse(text);
  return Number.isNaN(parsed) ? null : parsed;
}

function stringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

export function isGateStage(stage: string): boolean {
  return GATE_PATTERN.test(stage);
}

export function stagePhase(stage: string): BuildPhase {
  if (isGateStage(stage)) return "checks";
  if (/compil|materializ|target_registry|surface_resolution|measure_resolution/.test(stage)) {
    return "compile";
  }
  if (/calibrat|solver|size_search|refit|holdout/.test(stage)) return "calibrate";
  if (
    /export|h5|staging|upload|manifest|record|npz|publish|demographic|coverage|reform_validation|participation|diagnostic/.test(
      stage,
    )
  ) {
    return "export";
  }
  return "setup";
}

// Source and program abbreviations that appear in stage and pipeline ids.
const ACRONYMS = new Set([
  "aca", "acs", "ald", "am", "be", "cd", "chip", "cps", "ctc", "ecps", "eitc", "etb", "frs",
  "h5", "hmrc", "jct", "l0", "lcfs", "meps", "npz", "nts", "oa", "ons", "org", "puf", "qbi",
  "qrf", "salt", "scf", "sipp", "snap", "soi", "spi", "spm", "ssi", "tanf", "uc", "uk", "us",
  "vat", "was", "wic",
]);

export function formatStageName(stage: string): string {
  const words = stage.replace(/[_-]+/g, " ").trim().split(/\s+/);
  const text = words
    .map((word) => (ACRONYMS.has(word.toLowerCase()) ? word.toUpperCase() : word))
    .join(" ");
  return text ? text[0].toUpperCase() + text.slice(1) : stage;
}

// Run kinds that are not comparable with full runs of the same pipeline, with
// the label suffix for each. A smoke run builds a synthetic fixture; a dry run
// (`--dry-run`) checks its configuration, pins its inputs and stops. The run
// kind is part of their pipeline key, so they have their own group, history
// and forecasts.
const SEPARATE_RUN_KINDS: ReadonlyMap<string, string> = new Map([
  ["smoke", "smoke"],
  ["dry_run", "dry run"],
]);

function pipelineIdentity(
  documents: BuildRunDocuments,
  schemaVersion: 1 | 2 | 3,
): { key: string; label: string } {
  const identity = documents.progress ?? documents.run_manifest;
  const pipeline = obj(identity?.pipeline);
  const pipelineId = str(pipeline?.id);
  const country = str(identity?.country_code) ?? documents.country.toUpperCase();
  if (schemaVersion >= 2 && pipelineId) {
    const kind = str(identity?.run_kind);
    const kindLabel = kind == null ? undefined : SEPARATE_RUN_KINDS.get(kind);
    return {
      key: `${country}:${pipelineId}${kindLabel ? `:${kind}` : ""}`,
      label: `${formatStageName(pipelineId)}${kindLabel ? ` (${kindLabel})` : ""}`,
    };
  }
  return {
    key: `${country}:release-v1`,
    label: `${country} release build`,
  };
}

// A run's state from its recorded status and when it last reported. The
// Staging page's Candidate tab uses the same rule for runs the collector does
// not know.
export function runState(
  rawStatus: string | null,
  updatedMs: number | null,
  nowMs: number,
  stallMs: number = STALL_MS,
): BuildRunState {
  if (rawStatus === "passed" || rawStatus === "completed" || rawStatus === "published") {
    return "passed";
  }
  if (rawStatus === "failed") return "failed";
  if (rawStatus === "blocked") return "blocked";
  if (updatedMs != null && nowMs - updatedMs > stallMs) return "stalled";
  return "running";
}

export const FINAL_RUN_STATES: ReadonlySet<BuildRunState> = new Set([
  "passed",
  "blocked",
  "failed",
]);

export interface RecordedRunState {
  state: BuildRunState | null;
  // The record's latest update.
  updated_ms: number | null;
}

// Whether a run's collector record must give way to its Hugging Face copy:
// the record stopped before the run ended (it says running, or stalled once
// its heartbeats stopped), and the copy recorded the end (passed, blocked or
// failed) after the record's latest update. Otherwise the collector's record
// stands, final or newer. Both Staging tabs choose between the two sources
// with this rule.
export function collectorMissedTheEnd(
  collector: RecordedRunState,
  huggingFace: RecordedRunState,
): boolean {
  return (
    (collector.state == null || !FINAL_RUN_STATES.has(collector.state)) &&
    huggingFace.state != null &&
    FINAL_RUN_STATES.has(huggingFace.state) &&
    huggingFace.updated_ms != null &&
    (collector.updated_ms == null || huggingFace.updated_ms > collector.updated_ms)
  );
}

function resourceSnapshot(value: unknown, at: number | null): ResourceSnapshot | null {
  const resources = obj(value);
  if (!resources || at == null) return null;
  const user = num(resources.cpu_user_seconds);
  const system = num(resources.cpu_system_seconds);
  return {
    time_ms: at,
    cpu_seconds: user == null && system == null ? null : (user ?? 0) + (system ?? 0),
    rss_bytes: num(resources.rss_bytes),
    peak_rss_bytes: num(resources.peak_rss_bytes),
  };
}

function stageWork(value: unknown): (StageWork & { stage: string | null }) | null {
  const work = obj(value);
  const done = num(work?.done);
  const total = num(work?.total);
  const elapsed = num(work?.elapsed_seconds);
  const updated = timeMs(work?.updated_at);
  if (done == null || total == null || elapsed == null || updated == null) return null;
  return {
    stage: str(work?.stage),
    done,
    total,
    unit: str(work?.unit),
    elapsed_seconds: elapsed,
    updated_ms: updated,
    details: obj(work?.details) ?? {},
  };
}

function runDelivery(documents: BuildRunDocuments): RunDelivery | null {
  // Version 1: the run manifest records a failed write check.
  const check = obj(documents.run_manifest?.delivery_check);
  if (check) {
    return {
      uploads: "local_only",
      repository: str(check.repository),
      reason: str(check.reason),
      attempts: null,
      successes: null,
    };
  }
  // Version 2: the delivery block counts every upload.
  const delivery = obj(documents.progress?.delivery) ?? obj(documents.run_manifest?.delivery);
  if (!delivery) return null;
  const mode = str(delivery.mode);
  const attempts = num(delivery.upload_attempts);
  const successes = num(delivery.upload_successes);
  const uploads: RunDelivery["uploads"] =
    delivery.enabled === false || mode === "disabled"
      ? "disabled"
      : mode === "local_only"
        ? "local_only"
        : successes != null && successes > 0
          ? "uploaded"
          : attempts
            ? "local_only"
            : "unknown";
  return {
    uploads,
    repository: str(delivery.configured_repository),
    reason:
      str(delivery.opt_out_reason) ??
      (str(delivery.last_error_code) ? `last upload error: ${str(delivery.last_error_code)}` : null),
    attempts,
    successes,
  };
}

function uploadsKnown(delivery: RunDelivery | null): boolean {
  return delivery != null && delivery.uploads !== "unknown";
}

// A collector record with its run's upload record taken from the run's Hugging
// Face copy: the copy's failed write check (version 1) or delivery block
// (version 2 and later). Uploads to Hugging Face never pass through the
// collector, so its own delivery block always says mode "collector" with no
// counts. The record is unchanged when the copy records no uploads.
export function withHuggingFaceUploads(
  collector: BuildRunDocuments,
  huggingFace: BuildRunDocuments,
): BuildRunDocuments {
  const check = obj(huggingFace.run_manifest?.delivery_check);
  const delivery =
    obj(huggingFace.progress?.delivery) ?? obj(huggingFace.run_manifest?.delivery);
  if (!check && !delivery) return collector;
  let progress = collector.progress;
  if (progress && "delivery" in progress) {
    const { delivery: _collectorDelivery, ...rest } = progress;
    progress = rest;
  }
  return {
    ...collector,
    progress,
    run_manifest: {
      ...collector.run_manifest,
      ...(check ? { delivery_check: check } : {}),
      ...(delivery ? { delivery } : {}),
    },
  };
}

// A run read again from the collector, keeping the uploads `listed` (the same
// run in the monitor's list, where they came from the Hugging Face copy) when
// the collector's record does not know them.
export function keepListedUploads(
  fresh: BuildTimeline,
  listed: BuildTimeline | null,
): BuildTimeline {
  if (uploadsKnown(fresh.delivery) || !listed || !uploadsKnown(listed.delivery)) {
    return fresh;
  }
  return { ...fresh, delivery: listed.delivery };
}

function runIdentity(manifest: JsonObject | null): RunIdentity | null {
  const identity = obj(manifest?.identity);
  if (!identity) return null;
  const host = obj(identity.host);
  const runtime = obj(identity.runtime) ?? {};
  return {
    git_commit: str(identity.git_commit),
    platform: str(host?.platform),
    cpu_count: num(host?.cpu_count),
    memory_bytes: num(host?.memory_bytes),
    runtime: Object.fromEntries(
      Object.entries(runtime).filter((entry): entry is [string, string] => typeof entry[1] === "string"),
    ),
  };
}

function eventTime(event: JsonObject): number | null {
  return timeMs(event.time) ?? timeMs(event.timestamp);
}

function eventStage(event: JsonObject): string | null {
  return str(event.stage) ?? str(event.stage_id);
}

function newSpan(
  stage: string,
  depth: number,
  startMs: number,
  event: JsonObject,
): StageSpan {
  return {
    stage,
    depth,
    start_recorded: true,
    start_ms: startMs,
    end_ms: null,
    status: "running",
    message: str(event.message),
    failures: [],
    phase: stagePhase(stage),
    is_gate: isGateStage(stage),
    refused: false,
    progress: [],
    work: null,
    resources_start: resourceSnapshot(event.resources, startMs),
    resources_end: null,
  };
}

// A stage can report how far through its work it is, as any of these
// (done, total) detail pairs. The newest samples are kept.
const PROGRESS_KEYS: [string, string][] = [
  ["done", "total"],
  ["completed", "total"],
  ["batch", "batches"],
  ["chunk", "chunks"],
  ["step", "steps"],
];
const PROGRESS_SAMPLE_LIMIT = 60;

function recordStageMemory(spans: StageSpan[], event: JsonObject, time: number) {
  const rss = resourceSnapshot(event.resources, time)?.rss_bytes;
  if (rss == null) return;
  for (const span of spans) {
    span.rss_max_bytes = Math.max(span.rss_max_bytes ?? rss, rss);
  }
}

function recordProgress(span: StageSpan, event: JsonObject, time: number) {
  const details = obj(event.details);
  if (!details) return;
  for (const [doneKey, totalKey] of PROGRESS_KEYS) {
    const done = num(details[doneKey]);
    const total = num(details[totalKey]);
    if (done == null || total == null || total <= 0) continue;
    span.progress.push({ done, total, time_ms: time });
    if (span.progress.length > PROGRESS_SAMPLE_LIMIT) span.progress.shift();
    return;
  }
}

function markFailed(span: StageSpan, event: JsonObject) {
  const details = obj(event.details);
  span.status = "failed";
  span.message = str(event.message) ?? span.message;
  span.failures.push(...stringList(details?.failures));
  const error = str(details?.error);
  if (error) span.failures.push(error);
}

// Version 1: each event is a transition into `stage`.
function spansFromTransitions(events: JsonObject[]): {
  spans: StageSpan[];
  terminal: { stage: string; event: JsonObject; time: number } | null;
} {
  const spans: StageSpan[] = [];
  let current: StageSpan | null = null;
  let terminal: { stage: string; event: JsonObject; time: number } | null = null;
  for (const event of events) {
    const stage = eventStage(event);
    const time = eventTime(event);
    if (time == null) continue;
    if (current) recordStageMemory([current], event, time);
    if (!stage || stage === "created") continue;
    if (stage === "complete" || stage === "failed") {
      if (current) {
        current.end_ms = time;
        current.resources_end = resourceSnapshot(event.resources, time);
        if (stage === "failed") markFailed(current, event);
        else if (current.status === "running") current.status = "completed";
      }
      terminal = { stage, event, time };
      current = null;
      continue;
    }
    if (current && current.stage === stage) {
      if (str(event.status) === "failed") markFailed(current, event);
      recordProgress(current, event, time);
      continue;
    }
    if (current) {
      current.end_ms = time;
      current.resources_end = resourceSnapshot(event.resources, time);
      if (current.status === "running") current.status = "completed";
    }
    current = newSpan(stage, 0, time, event);
    if (str(event.status) === "failed") markFailed(current, event);
    recordProgress(current, event, time);
    spans.push(current);
  }
  return { spans, terminal };
}

// How deep a starting stage sits, and in which open stage: under its recorded
// parent (microcosm-emitter 0.14.0 and later record it as
// `details.stage_span.parent_stage_id`, null at the top), else under every
// stage still open.
function startDepth(
  event: JsonObject,
  open: StageSpan[],
): { depth: number; recorded: boolean; parent: StageSpan | null } {
  const recorded = obj(obj(event.details)?.stage_span);
  if (!recorded || !("parent_stage_id" in recorded)) {
    return { depth: open.length, recorded: false, parent: null };
  }
  const parentId = str(recorded.parent_stage_id);
  if (parentId == null) return { depth: 0, recorded: true, parent: null };
  const parent = [...open].reverse().find((candidate) => candidate.stage === parentId) ?? null;
  return { depth: parent ? parent.depth + 1 : open.length, recorded: true, parent };
}

// Version 2 and later: explicit, nestable started/completed/failed events.
function spansFromLifecycle(events: JsonObject[]): {
  spans: StageSpan[];
  terminal: { stage: string; event: JsonObject; time: number } | null;
} {
  const spans: StageSpan[] = [];
  const open: StageSpan[] = [];
  // Stages whose start recorded its parent, each with that open parent. The
  // emitter that records parents ends a stage's nested stages before it, so
  // one still open when an enclosing stage ends lost its own end.
  const recordedStarts = new Map<StageSpan, StageSpan | null>();
  const nestedIn = (inner: StageSpan, outer: StageSpan): boolean => {
    for (let parent = recordedStarts.get(inner) ?? null; parent; parent = recordedStarts.get(parent) ?? null) {
      if (parent === outer) return true;
    }
    return false;
  };
  let terminal: { stage: string; event: JsonObject; time: number } | null = null;
  for (const event of events) {
    const time = eventTime(event);
    if (time == null) continue;
    // Each process sample applies to every stage open at that event.
    recordStageMemory(open, event, time);
    if (str(event.event_type) === "calibration") continue;
    const status = str(event.status);
    const stage = eventStage(event);
    if (!stage) continue;
    if (status === "progress") {
      const span = [...open].reverse().find((candidate) => candidate.stage === stage);
      if (span) recordProgress(span, event, time);
      continue;
    }
    if (MARKER_STAGES.has(stage)) {
      if (stage !== "created") terminal = { stage, event, time };
      continue;
    }
    if (status === "started") {
      const { depth, recorded, parent } = startDepth(event, open);
      const span = newSpan(stage, depth, time, event);
      if (recorded) recordedStarts.set(span, parent);
      spans.push(span);
      open.push(span);
      continue;
    }
    let index = -1;
    for (let i = open.length - 1; i >= 0; i -= 1) {
      if (open[i].stage === stage) {
        index = i;
        break;
      }
    }
    const details = obj(event.details);
    const reportedElapsed = num(details?.elapsed_seconds);
    const inferredStart =
      index < 0 && reportedElapsed != null && reportedElapsed >= 0
        ? Math.max(0, time - reportedElapsed * 1000)
        : time;
    if (index >= 0 && recordedStarts.has(open[index])) {
      const ending = open[index];
      for (const inner of open.splice(index + 1)) {
        // Only a stage recorded inside the ending one ends with it.
        if (!nestedIn(inner, ending)) {
          open.push(inner);
          continue;
        }
        inner.end_ms = time;
        if (inner.status === "running") inner.status = status === "failed" ? "failed" : "completed";
      }
    }
    // A completion without a start uses its reported elapsed time when the
    // graph observer provides one; otherwise it remains instantaneous.
    const span =
      index >= 0
        ? open.splice(index, 1)[0]
        : newSpan(stage, open.length, inferredStart, event);
    if (index < 0) {
      span.resources_start = null;
      span.start_recorded = false;
      spans.push(span);
    }
    span.end_ms = time;
    span.resources_end = resourceSnapshot(event.resources, time);
    recordProgress(span, event, time);
    if (status === "failed") markFailed(span, event);
    else span.status = "completed";
    const blocking = num(details?.blocking_failure_count);
    if (blocking) {
      span.status = "failed";
      span.refused = true;
      span.message = span.message ?? `${blocking} blocking gate failures`;
      const statuses = obj(details?.gate_statuses);
      const refused = statuses
        ? Object.entries(statuses)
            .filter(([, value]) => typeof value === "string" && !/^(pass|passed|ok|skipped|not_applicable)$/.test(value))
            .map(([gate, value]) => `${gate}: ${value}`)
        : [];
      span.failures.push(...(refused.length ? refused : [`${blocking} blocking failures`]));
    }
  }
  return { spans, terminal };
}

function calibrationPoints(
  calibrationProgress: JsonObject | null,
  progress: JsonObject | null,
): CalibrationPoint[] {
  const rows = Array.isArray(calibrationProgress?.events)
    ? (calibrationProgress!.events as unknown[])
    : [];
  const points: CalibrationPoint[] = [];
  let pass = 0;
  let previousEpoch: number | null = null;
  let previousTotal: number | null = null;
  for (const raw of rows) {
    const row = obj(raw);
    if (!row) continue;
    const time = timeMs(row.time) ?? timeMs(row.timestamp);
    if (time == null) continue;
    const epoch = num(row.epoch);
    const epochs = num(row.epochs);
    if (
      points.length &&
      ((epoch != null && previousEpoch != null && epoch < previousEpoch) ||
        (epochs != null && previousTotal != null && epochs !== previousTotal))
    ) {
      pass += 1;
    }
    previousEpoch = epoch;
    previousTotal = epochs;
    points.push({
      epoch,
      epochs,
      loss: num(row.loss),
      time_ms: time,
      pass,
      phase: str(row.phase),
    });
  }
  // Version 1 progress carries the latest epoch even when the calibration
  // file has not been written yet.
  const latest = obj(progress?.calibration);
  if (!points.length && latest) {
    const time = timeMs(latest.time);
    if (time != null) {
      points.push({
        epoch: num(latest.epoch),
        epochs: num(latest.epochs),
        loss: num(latest.loss),
        time_ms: time,
        pass: 0,
        phase: null,
      });
    }
  }
  return points;
}

export function solverPasses(points: CalibrationPoint[]): SolverPass[] {
  const passes: SolverPass[] = [];
  let previousEnd: number | null = null;
  for (let start = 0; start < points.length; ) {
    let end = start;
    while (end + 1 < points.length && points[end + 1].pass === points[start].pass) end += 1;
    const first = points[start];
    const last = points[end];
    let startMs = first.time_ms;
    let startKnown = !first.epoch;
    const epochs = (last.epoch ?? 0) - (first.epoch ?? 0);
    if (first.epoch != null && first.epoch > 0 && epochs > 0 && last.time_ms > first.time_ms) {
      const msPerEpoch = (last.time_ms - first.time_ms) / epochs;
      startMs = first.time_ms - first.epoch * msPerEpoch;
      startKnown = true;
    }
    if (previousEnd != null) startMs = Math.max(startMs, previousEnd);
    passes.push({
      index: first.pass,
      phase: points.slice(start, end + 1).find((point) => point.phase)?.phase ?? null,
      start_ms: startMs,
      start_known: startKnown,
      end_ms: last.time_ms,
      last_epoch: last.epoch,
      epochs: last.epochs,
      complete: last.epoch != null && last.epochs != null && last.epoch >= last.epochs,
    });
    previousEnd = last.time_ms;
    start = end + 1;
  }
  return passes;
}

export function isSearchPass(pass: SolverPass): boolean {
  return /search/.test(pass.phase ?? "");
}

export function solverPassLabel(pass: SolverPass): string {
  const phase = pass.phase ? ` · ${formatStageName(pass.phase).toLowerCase()}` : "";
  return `Solver pass ${pass.index + 1}${phase}`;
}

// A stretch inside a calibration stage: the time before the first epoch,
// each solver pass, and time between or after passes with no epochs logged.
export interface SolverSegment {
  kind: "before" | "pass" | "between" | "after";
  label: string;
  start_ms: number;
  // null while it is still going.
  end_ms: number | null;
  pass: SolverPass | null;
}

// Stretches without epochs shorter than this are folded into the next pass.
const SOLVER_GAP_MS = 60_000;

// The stretches of a top-level stage that holds solver passes, in order. A
// pass belongs to the stage that was open when its last epoch was logged.
export function solverSegments(
  span: StageSpan,
  run: Pick<BuildTimeline, "solver_passes" | "state">,
  nowMs: number = Date.now(),
): SolverSegment[] {
  const spanEnd = span.end_ms ?? Number.POSITIVE_INFINITY;
  const passes = run.solver_passes.filter(
    (pass) => pass.end_ms >= span.start_ms && pass.end_ms <= spanEnd,
  );
  if (!passes.length) return [];
  const open = span.end_ms == null && run.state === "running";
  const segments: SolverSegment[] = [];
  let cursor = span.start_ms;
  passes.forEach((pass, position) => {
    // A pass with an unknown start gets no stretch before it.
    const start = pass.start_known ? Math.max(pass.start_ms, cursor) : cursor;
    const gap = start - cursor >= SOLVER_GAP_MS;
    if (gap) {
      segments.push({
        kind: position === 0 ? "before" : "between",
        label: position === 0 ? "Before the first epoch" : "No epochs logged",
        start_ms: cursor,
        end_ms: start,
        pass: null,
      });
    }
    const last = position === passes.length - 1;
    segments.push({
      kind: "pass",
      label: solverPassLabel(pass),
      start_ms: gap ? start : cursor,
      end_ms: last && open && !pass.complete ? null : pass.end_ms,
      pass,
    });
    cursor = pass.end_ms;
  });
  const lastPass = passes[passes.length - 1];
  const tailEnd = span.end_ms ?? (open && lastPass.complete ? nowMs : null);
  if (tailEnd != null && tailEnd - cursor >= SOLVER_GAP_MS) {
    segments.push({
      kind: "after",
      label: open ? "No epochs since the last pass" : "After the last pass",
      start_ms: cursor,
      end_ms: span.end_ms,
      pass: null,
    });
  }
  return segments;
}

// The refusal a version 3 run recorded: on its run documents, or in the
// details of its terminal `blocked` event (the collector's copy).
function recordedBlock(
  documents: BuildRunDocuments,
  terminal: { stage: string; event: JsonObject } | null,
): RecordedBlock | null {
  const block =
    obj(documents.progress?.block) ??
    obj(documents.run_manifest?.block) ??
    (terminal?.stage === "blocked" ? obj(terminal.event.details) : null);
  if (!block) return null;
  return {
    phase: str(block.phase),
    blocking_failure_count: num(block.blocking_failure_count),
    blocking_gate_ids: stringList(block.blocking_gate_ids),
  };
}

const BLOCK_GATES_SHOWN = 5;

// "3 blocking failures: coverage, fit, loss", or "2 blocking failures, no gate named".
function blockSummary(block: RecordedBlock): string {
  const count = block.blocking_failure_count;
  const failures =
    count == null ? "blocking failures" : `${count} blocking failure${count === 1 ? "" : "s"}`;
  const gates = block.blocking_gate_ids;
  if (!gates.length) return `${failures}, no gate named`;
  const shown = gates.slice(0, BLOCK_GATES_SHOWN).join(", ");
  const more = gates.length > BLOCK_GATES_SHOWN ? ` and ${gates.length - BLOCK_GATES_SHOWN} more` : "";
  return `${failures}: ${shown}${more}`;
}

export function buildTimeline(
  documents: BuildRunDocuments,
  nowMs: number = Date.now(),
): BuildTimeline {
  const progress = documents.progress;
  const identity = progress ?? documents.run_manifest;
  const declaredVersion = num(identity?.schema_version);
  const schemaVersion: 1 | 2 | 3 =
    declaredVersion != null && declaredVersion >= 3 ? 3 : declaredVersion === 2 ? 2 : 1;
  const events = [...documents.events].sort((a, b) => {
    const seq = (num(a.sequence) ?? 0) - (num(b.sequence) ?? 0);
    return seq || (eventTime(a) ?? 0) - (eventTime(b) ?? 0);
  });
  const { spans, terminal } =
    schemaVersion >= 2 ? spansFromLifecycle(events) : spansFromTransitions(events);

  const eventTimes = events.map(eventTime).filter((t): t is number => t != null);
  const calibration = calibrationPoints(documents.calibration_progress, progress);
  const startedMs =
    timeMs(identity?.started_at) ?? (eventTimes.length ? Math.min(...eventTimes) : null);
  const heartbeatMs = timeMs(progress?.heartbeat_at);
  const work = stageWork(progress?.work);
  const updatedCandidates = [
    timeMs(progress?.updated_at),
    heartbeatMs,
    work?.updated_ms ?? null,
    eventTimes.length ? Math.max(...eventTimes) : null,
    calibration.length ? calibration[calibration.length - 1].time_ms : null,
  ].filter((t): t is number => t != null);
  const updatedMs = updatedCandidates.length ? Math.max(...updatedCandidates) : null;
  const latestResources = resourceSnapshot(
    progress?.resources,
    heartbeatMs ?? timeMs(progress?.updated_at),
  );

  const rawStatus = str(progress?.status) ?? str(documents.run_manifest?.status);
  let state = runState(
    rawStatus,
    updatedMs,
    nowMs,
    heartbeatMs != null ? HEARTBEAT_STALE_MS : STALL_MS,
  );
  if (state === "running" && terminal?.stage === "failed") state = "failed";
  if (state === "running" && terminal?.stage === "complete") state = "passed";
  if (state === "running" && terminal?.stage === "blocked") state = "blocked";
  // Version 3 records a refusal as `blocked`; a version 2 run closed it as
  // completed, with the blocking failures in its gate battery's details.
  if (schemaVersion === 2 && state === "passed" && spans.some((span) => span.refused)) {
    state = "blocked";
  }
  const finished = state === "passed" || state === "blocked" || state === "failed";
  const endedMs = finished ? (terminal?.time ?? updatedMs) : null;

  // Close what is still open: a finished run ends its open stages at the end
  // of the run; a stalled run ends them at its last sign of life.
  const closeAt = finished ? endedMs : state === "stalled" ? updatedMs : null;
  // The open stage's latest resources and work come from the progress
  // document (heartbeat and work reports).
  const openTopSpan = spans.find((span) => span.depth === 0 && span.end_ms == null) ?? null;
  if (openTopSpan && latestResources && latestResources.time_ms >= openTopSpan.start_ms) {
    openTopSpan.resources_end = openTopSpan.resources_end ?? latestResources;
  }
  if (state === "running" && openTopSpan && work && work.stage === openTopSpan.stage) {
    const { stage: _stage, ...stageWorkValue } = work;
    openTopSpan.work = stageWorkValue;
  }
  if (closeAt != null) {
    const openSpans = spans.filter((span) => span.end_ms == null);
    for (const span of openSpans) {
      span.end_ms = Math.max(closeAt, span.start_ms);
      if (span.status === "running") span.status = "completed";
    }
    if (state === "failed" && openSpans.length) {
      const innermost = openSpans.reduce((a, b) => (b.depth >= a.depth ? b : a));
      innermost.status = "failed";
    }
  }

  let failure: BuildFailure | null = null;
  if (state === "blocked") {
    const gate = spans.find((span) => span.refused) ?? null;
    const block = recordedBlock(documents, terminal);
    failure = {
      stage: gate?.stage ?? null,
      message: block
        ? `The gates refused the candidate${block.phase ? ` at ${block.phase}` : ""} (${blockSummary(block)}).`
        : `The run finished, but its gates refused the candidate (${gate?.message ?? "blocking failures"}).`,
      error_type: null,
      error_code: null,
      failure_class: "gate_refused",
      diagnostic_reference: null,
      block,
    };
  } else if (state === "failed") {
    const runFailure = obj(progress?.failure);
    const failedSpan = [...spans].reverse().find((span) => span.status === "failed") ?? null;
    const terminalDetails = obj(terminal?.event.details);
    failure = {
      stage: failedSpan?.stage ?? null,
      message:
        str(runFailure?.message) ??
        (terminal?.stage === "failed" ? str(terminal.event.message) : null) ??
        failedSpan?.message ??
        str(progress?.message),
      error_type: str(runFailure?.error_type) ?? str(terminalDetails?.error_type),
      error_code: str(runFailure?.error_code) ?? str(terminalDetails?.error_code),
      failure_class: str(runFailure?.failure_class) ?? str(terminalDetails?.failure_class),
      diagnostic_reference: str(runFailure?.local_diagnostic_reference),
      block: null,
    };
  }

  const openTop = spans.find((span) => span.depth === 0 && span.end_ms == null);
  const pipeline = pipelineIdentity(documents, schemaVersion);
  return {
    run_id: documents.run_id,
    source: documents.source,
    country: documents.country,
    pipeline: pipeline.key,
    pipeline_label: pipeline.label,
    schema_version: schemaVersion,
    state,
    started_ms: startedMs,
    updated_ms: updatedMs,
    ended_ms: endedMs,
    current_stage:
      openTop?.stage ?? str(progress?.current_stage) ?? str(progress?.stage) ?? null,
    failure,
    spans,
    calibration,
    solver_passes: solverPasses(calibration),
    heartbeat_ms: heartbeatMs,
    resources: latestResources,
    identity: runIdentity(documents.run_manifest),
    delivery: runDelivery(documents),
    readings: downsampleReadings(machineReadings(events)),
    sleeps: sleepBands(events),
    machines: machineSegments(events),
  };
}

// The stages nested in a stage, in the order they started: the spans after it
// that sit deeper, up to the next one that does not, leaving out completions
// that arrived with no start.
export function childSpans(timeline: BuildTimeline, parent: StageSpan): StageSpan[] {
  const index = timeline.spans.indexOf(parent);
  if (index < 0) return [];
  const children: StageSpan[] = [];
  for (const span of timeline.spans.slice(index + 1)) {
    if (span.depth <= parent.depth) break;
    // A response from a server older than the field has none.
    if (span.start_recorded !== false) children.push(span);
  }
  return children;
}

// Cores a stage kept busy on average: CPU seconds over wall seconds.
export function stageCores(span: StageSpan): number | null {
  const start = span.resources_start;
  const end = span.resources_end;
  if (start?.cpu_seconds == null || end?.cpu_seconds == null) return null;
  const wall = (end.time_ms - start.time_ms) / 1000;
  if (wall < 1) return null;
  return Math.max(0, end.cpu_seconds - start.cpu_seconds) / wall;
}

// Largest resident memory sampled in the stage's window, including its start and end.
export function stageMemoryBytes(span: StageSpan): number | null {
  const values = [
    span.resources_start?.rss_bytes,
    span.rss_max_bytes,
    span.resources_end?.rss_bytes,
  ].filter((value): value is number => value != null);
  return values.length ? Math.max(...values) : null;
}

export function topLevelSpans(timeline: BuildTimeline): StageSpan[] {
  return timeline.spans.filter((span) => span.depth === 0);
}

export function spanDurationMs(span: StageSpan, nowMs: number): number {
  return Math.max(0, (span.end_ms ?? nowMs) - span.start_ms);
}

export function runDurationMs(timeline: BuildTimeline, nowMs: number): number | null {
  if (timeline.started_ms == null) return null;
  const end =
    timeline.ended_ms ?? (timeline.state === "stalled" ? timeline.updated_ms : nowMs);
  return end == null ? null : Math.max(0, end - timeline.started_ms);
}

function quantile(values: number[], q: number): number {
  const sorted = [...values].sort((a, b) => a - b);
  if (!sorted.length) return 0;
  const position = (sorted.length - 1) * q;
  const low = Math.floor(position);
  const high = Math.ceil(position);
  return sorted[low] + (sorted[high] - sorted[low]) * (position - low);
}

export interface StageStat {
  stage: string;
  phase: BuildPhase;
  is_gate: boolean;
  samples: number;
  failures: number;
  median_ms: number;
  p90_ms: number;
  max_ms: number;
  // Median, p90 and longest time of the runs where the stage ran to its end:
  // a stage that failed, or the last stage of a stalled run, stopped early.
  // Null when no run finished the stage. Pace and "typical" use these.
  finished_median_ms: number | null;
  finished_p90_ms: number | null;
  finished_max_ms: number | null;
  // Runs where the stage stopped early.
  cut_short: number;
  // Median start, measured from the start of the run.
  median_offset_ms: number;
  share: number;
  // Median cores kept busy and the largest memory seen, when runs report
  // resources.
  cores_median: number | null;
  memory_max_bytes: number | null;
}

// Durations of top-level stages across runs. Completed stages of failed runs
// still count: they measure that stage, not the run's outcome.
export function stageStatistics(history: BuildTimeline[]): StageStat[] {
  const byStage = new Map<
    string,
    {
      durations: number[];
      finished: number[];
      offsets: number[];
      failures: number;
      phase: BuildPhase;
      gate: boolean;
      cores: number[];
      memory: number[];
    }
  >();
  for (const run of history) {
    const seen = new Map<
      string,
      {
        duration: number;
        offset: number;
        failed: boolean;
        cut_short: boolean;
        cores: number | null;
        memory: number | null;
      }
    >();
    const top = topLevelSpans(run);
    const last = top[top.length - 1];
    for (const span of top) {
      if (span.end_ms == null || run.started_ms == null) continue;
      // Re-entered stages (v1 transitions back into a stage) sum per run.
      const previous = seen.get(span.stage);
      const cores = stageCores(span);
      const memory = stageMemoryBytes(span);
      seen.set(span.stage, {
        duration: (previous?.duration ?? 0) + (span.end_ms - span.start_ms),
        offset: previous?.offset ?? span.start_ms - run.started_ms,
        failed: (previous?.failed ?? false) || span.status === "failed",
        cut_short:
          (previous?.cut_short ?? false) ||
          span.status === "failed" ||
          (run.state === "stalled" && span === last),
        cores: cores ?? previous?.cores ?? null,
        memory: Math.max(memory ?? 0, previous?.memory ?? 0) || null,
      });
      if (!byStage.has(span.stage)) {
        byStage.set(span.stage, {
          durations: [],
          finished: [],
          offsets: [],
          failures: 0,
          phase: span.phase,
          gate: span.is_gate,
          cores: [],
          memory: [],
        });
      }
    }
    for (const [stage, sample] of seen) {
      const entry = byStage.get(stage)!;
      entry.durations.push(sample.duration);
      if (!sample.cut_short) entry.finished.push(sample.duration);
      entry.offsets.push(sample.offset);
      if (sample.failed) entry.failures += 1;
      if (sample.cores != null) entry.cores.push(sample.cores);
      if (sample.memory != null) entry.memory.push(sample.memory);
    }
  }
  const stats: StageStat[] = [...byStage].map(([stage, entry]) => ({
    stage,
    phase: entry.phase,
    is_gate: entry.gate,
    samples: entry.durations.length,
    failures: entry.failures,
    median_ms: quantile(entry.durations, 0.5),
    p90_ms: quantile(entry.durations, 0.9),
    max_ms: Math.max(...entry.durations),
    finished_median_ms: entry.finished.length ? quantile(entry.finished, 0.5) : null,
    finished_p90_ms: entry.finished.length ? quantile(entry.finished, 0.9) : null,
    finished_max_ms: entry.finished.length ? Math.max(...entry.finished) : null,
    cut_short: entry.durations.length - entry.finished.length,
    median_offset_ms: quantile(entry.offsets, 0.5),
    share: 0,
    cores_median: entry.cores.length ? quantile(entry.cores, 0.5) : null,
    memory_max_bytes: entry.memory.length ? Math.max(...entry.memory) : null,
  }));
  // Shares of the typical time of stages that ran to their end.
  const total = stats.reduce((sum, stat) => sum + (stat.finished_median_ms ?? 0), 0);
  for (const stat of stats) stat.share = total > 0 ? (stat.finished_median_ms ?? 0) / total : 0;
  return stats.sort((a, b) => a.median_offset_ms - b.median_offset_ms);
}

// Whether two runs of a pipeline went through the same stages. A pipeline id
// can outlive a change of build driver (UK local candidates kept theirs when
// cloning and surface resolution moved into target compilation), and timing
// from the old stage layout misleads a forecast for the new one.
//
// Only the stretch both runs cover is compared: up to the furthest stage of
// `run` that `other` also reached, and in `other` up to its last stage from
// that stretch, so a run that stopped early still matches. Order inside the
// stretch is ignored. The runs differ when more than one stage, and more than
// a fifth of the stages, appear in only one of them; a stage added to a long
// pipeline does not split its history.
export function sameStageSequence(run: BuildTimeline, other: BuildTimeline): boolean {
  const order = (timeline: BuildTimeline) => [...new Set(topLevelSpans(timeline).map((span) => span.stage))];
  const ours = order(run);
  const theirs = order(other);
  if (!ours.length || !theirs.length) return true;
  const theirIndex = new Map(theirs.map((stage, index) => [stage, index]));
  let cut = -1;
  ours.forEach((stage, index) => {
    if (theirIndex.has(stage)) cut = index;
  });
  if (cut < 0) return false;
  const ourStretch = ours.slice(0, cut + 1);
  const theirCut = Math.max(...ourStretch.filter((stage) => theirIndex.has(stage)).map((stage) => theirIndex.get(stage)!));
  const a = new Set(ourStretch);
  const b = new Set(theirs.slice(0, theirCut + 1));
  const union = new Set([...a, ...b]);
  const differing = [...union].filter((stage) => a.has(stage) !== b.has(stage)).length;
  return differing <= 1 || differing <= 0.2 * union.size;
}

export function comparableHistory(
  run: BuildTimeline,
  runs: BuildTimeline[],
): BuildTimeline[] {
  return runs
    .filter(
      (other) =>
        other.run_id !== run.run_id &&
        other.pipeline === run.pipeline &&
        sameStageSequence(run, other) &&
        other.state !== "running" &&
        other.started_ms != null &&
        topLevelSpans(other).some((span) => span.end_ms != null),
    )
    .sort((a, b) => (b.started_ms ?? 0) - (a.started_ms ?? 0))
    .slice(0, HISTORY_LIMIT);
}

export interface CalibrationRate {
  pass: number;
  epoch: number;
  epochs: number;
  seconds_per_epoch: number;
  remaining_ms: number;
}

// Rate over the most recent stretch of the current solver pass.
export function calibrationRate(points: CalibrationPoint[]): CalibrationRate | null {
  if (!points.length) return null;
  const last = points[points.length - 1];
  if (last.epoch == null || last.epochs == null) return null;
  const pass = points.filter((point) => point.pass === last.pass && point.epoch != null);
  const window = pass.slice(-30);
  if (window.length < 2) return null;
  const first = window[0];
  const epochs = (last.epoch as number) - (first.epoch as number);
  const elapsed = last.time_ms - first.time_ms;
  if (epochs <= 0 || elapsed <= 0) return null;
  const secondsPerEpoch = elapsed / 1000 / epochs;
  return {
    pass: last.pass,
    epoch: last.epoch,
    epochs: last.epochs,
    seconds_per_epoch: secondsPerEpoch,
    remaining_ms: Math.max(0, last.epochs - last.epoch) * secondsPerEpoch * 1000,
  };
}

interface StageBlock {
  start_ms: number;
  end_ms: number | null;
}

// A stage's block in one run: from its first start to its last end. Version 1
// runs can re-enter a stage (export, release gates), and the block covers the
// whole stretch.
function stageBlock(run: BuildTimeline, stage: string): StageBlock | null {
  const spans = topLevelSpans(run).filter((span) => span.stage === stage);
  if (!spans.length) return null;
  const last = spans[spans.length - 1];
  return { start_ms: spans[0].start_ms, end_ms: last.end_ms };
}

export interface StageWorkRate {
  done: number;
  total: number;
  remaining_ms: number;
}

// Remaining time of a stage from the work units it reports, at the rate of
// its recent samples.
export function stageWorkRate(
  span: StageSpan | null,
  nowMs: number = Date.now(),
): StageWorkRate | null {
  const work = span?.work;
  if (work && work.done > 0 && work.total > 0) {
    // Reported work carries its own elapsed time, so one snapshot is a rate;
    // time since that snapshot counts against what was left then.
    const perUnitMs = (work.elapsed_seconds * 1000) / work.done;
    const remainingThen = perUnitMs * Math.max(0, work.total - work.done);
    return {
      done: work.done,
      total: work.total,
      remaining_ms: Math.max(0, remainingThen - Math.max(0, nowMs - work.updated_ms)),
    };
  }
  if (!span || span.progress.length < 2) return null;
  const last = span.progress[span.progress.length - 1];
  const window = span.progress.filter((point) => point.total === last.total).slice(-30);
  if (window.length < 2) return null;
  const first = window[0];
  const units = last.done - first.done;
  const elapsed = last.time_ms - first.time_ms;
  if (units <= 0 || elapsed <= 0) return null;
  return {
    done: last.done,
    total: last.total,
    remaining_ms: (Math.max(0, last.total - last.done) * elapsed) / units,
  };
}

// How fast this run is going relative to comparable runs: its finished
// stages' durations over those stages' typical durations, plus the current
// stage once it has run longer than typical. Only stages long enough to
// measure count, and the factor is clamped so one odd stage cannot swing it.
export function paceFactor(
  run: BuildTimeline,
  stats: Map<string, StageStat>,
  nowMs: number = Date.now(),
): number | null {
  let observed = 0;
  let typical = 0;
  for (const span of topLevelSpans(run)) {
    const median = stats.get(span.stage)?.finished_median_ms;
    if (median == null || median < 20_000) continue;
    const duration = (span.end_ms ?? nowMs) - span.start_ms;
    if (span.end_ms == null && duration <= median) continue;
    observed += duration;
    typical += median;
  }
  if (typical < 60_000) return null;
  return Math.min(3, Math.max(0.5, observed / typical));
}

export interface StageForecast {
  stage: string;
  phase: BuildPhase;
  // Expected start and end, measured from the start of the run.
  start_offset_ms: number;
  end_offset_ms: number;
  status: "done" | "running" | "pending";
  basis: "observed" | "history" | "measured_rate" | "unknown";
}

export interface BuildForecast {
  basis_runs: string[];
  // Comparable runs that reached the end, which the forecast's history
  // comes from.
  finished_runs: number;
  method: "milestone" | "run_total" | "rate_only" | "none" | "finished";
  pace: number | null;
  elapsed_ms: number;
  remaining_p50_ms: number | null;
  remaining_p90_ms: number | null;
  finish_p50_ms: number | null;
  finish_p90_ms: number | null;
  fraction_complete: number | null;
  current_stage: string | null;
  current_stage_elapsed_ms: number | null;
  current_stage_typical_ms: number | null;
  current_stage_p90_ms: number | null;
  overrunning: boolean;
  calibration: CalibrationRate | null;
  solver: SolverForecast | null;
  stage_work: StageWorkRate | null;
  stages: StageForecast[];
  note: string | null;
}

export interface SolverForecast {
  pass: SolverPass;
  // Size-search passes this run has started, the current one included.
  search_passes: number;
  // Size-search passes each past run needed. When no past run shares this
  // run's stage sequence, runs of the pipeline with another sequence stand
  // in, and `history_same_sequence` is false.
  history_search_passes: number[];
  history_same_sequence: boolean;
  // More size-search passes expected after the current one; null when this
  // run has already needed more than any past run.
  remaining_passes_p50: number | null;
  remaining_passes_p90: number | null;
  // A typical size-search pass in this run, idle time to the next pass
  // included.
  pass_ms: number | null;
  remaining_p50_ms: number;
  remaining_p90_ms: number;
}

// The solver is done once a later top-level stage has started.
function finishedSolving(run: BuildTimeline): boolean {
  const last = run.solver_passes[run.solver_passes.length - 1];
  return last != null && topLevelSpans(run).some((span) => span.start_ms > last.end_ms);
}

function searchPassCount(run: BuildTimeline): number {
  return run.solver_passes.filter(isSearchPass).length;
}

// How much solving is left: the rest of the current pass at its epoch rate,
// plus the size-search passes past runs needed beyond the count this run has
// reached, each at the length of this run's own search passes. Null when
// neither this run nor its pipeline's past runs searched.
export function solverForecast(
  run: BuildTimeline,
  runs: BuildTimeline[],
  rate: CalibrationRate | null,
): SolverForecast | null {
  const passes = run.solver_passes;
  const current = passes[passes.length - 1];
  if (!current) return null;
  const solved = runs.filter(
    (other) =>
      other.run_id !== run.run_id &&
      other.pipeline === run.pipeline &&
      other.state !== "running" &&
      finishedSolving(other),
  );
  const same = solved.filter((other) => sameStageSequence(run, other));
  const basis = same.length ? same : solved;
  const counts = basis.map(searchPassCount);
  const searched = passes.filter(isSearchPass).length;
  if (!searched && !counts.some((count) => count > 0)) return null;

  // Past runs that needed at least as many passes as this one has started.
  const more = counts.filter((count) => count >= searched).map((count) => count - searched);
  const lengths = passes
    .slice(0, -1)
    .map((pass, index) => (isSearchPass(pass) ? passes[index + 1].start_ms - pass.start_ms : null))
    .filter((value): value is number => value != null && value > 0);
  const projected =
    rate && current.epochs != null ? rate.seconds_per_epoch * current.epochs * 1000 : null;
  const passMs = lengths.length
    ? quantile(lengths, 0.5)
    : (projected ?? (current.complete ? current.end_ms - current.start_ms : null));
  const currentLeft = current.complete ? 0 : (rate?.remaining_ms ?? 0);
  const p50 = more.length ? quantile(more, 0.5) : null;
  const p90 = more.length ? quantile(more, 0.9) : null;
  return {
    pass: current,
    search_passes: searched,
    history_search_passes: counts,
    history_same_sequence: same.length > 0,
    remaining_passes_p50: p50,
    remaining_passes_p90: p90,
    pass_ms: passMs,
    remaining_p50_ms: currentLeft + (p50 ?? 0) * (passMs ?? 0),
    remaining_p90_ms: currentLeft + (p90 ?? 0) * (passMs ?? 0),
  };
}

function roughDuration(ms: number): string {
  const minutes = Math.round(ms / 60_000);
  return minutes < 90 ? `${minutes} min` : `${(ms / 3_600_000).toFixed(1)} h`;
}

function passCountRange(counts: number[]): string {
  const low = Math.min(...counts);
  const high = Math.max(...counts);
  return low === high ? `${low}` : `${low}–${high}`;
}

function solverNote(solver: SolverForecast): string | null {
  const searched = solver.history_search_passes.filter((count) => count > 0);
  if (!searched.length) return null;
  const source = solver.history_same_sequence
    ? ""
    : " (runs with an earlier stage sequence, as no finished run shares this one)";
  const history = `Past runs of this pipeline needed ${passCountRange(searched)} size-search passes${source}.`;
  if (solver.remaining_passes_p50 == null) {
    return `${history} This run has started ${solver.search_passes}, more than any of them, so how many remain is unknown.`;
  }
  const left = solver.history_search_passes
    .filter((count) => count >= solver.search_passes)
    .map((count) => count - solver.search_passes);
  const more = passCountRange(left);
  return `${history} After this pass, about ${more} more are expected${
    solver.pass_ms ? `, at about ${roughDuration(solver.pass_ms)} each` : ""
  }.`;
}

interface Range {
  p50: number;
  p90: number;
}

function range(samples: number[]): Range | null {
  if (!samples.length) return null;
  return { p50: quantile(samples, 0.5), p90: quantile(samples, 0.9) };
}

// Remaining time for a running build, from finished runs of the same pipeline.
// It splits at the stage this run is in (or last finished):
// - the rest of that stage: the past durations of the stage that ran longer
//   than this run has so far, minus the time already spent; while the solver
//   runs, the remaining epochs at the observed epoch rate set a floor;
// - everything after it: in each past run, the time from the end of that stage
//   to the end of the run (gaps between stages included), scaled by this run's
//   pace.
// When no past run reached this stage, it falls back to the typical total run
// time. The p90 adds the two parts' spreads in quadrature.
export function forecastCompletion(
  run: BuildTimeline,
  runs: BuildTimeline[],
  nowMs: number = Date.now(),
): BuildForecast | null {
  if (run.started_ms == null) return null;
  const runStart = run.started_ms;
  // A stalled run's last sign of life ends it, not the present.
  const elapsed =
    (run.ended_ms ?? (run.state === "stalled" ? run.updated_ms : null) ?? nowMs) - runStart;
  const history = comparableHistory(run, runs);
  // Runs that reached the end, whether or not their gates passed.
  const finished = history.filter(
    (other) => (other.state === "passed" || other.state === "blocked") && other.ended_ms != null,
  );
  const stats = new Map(stageStatistics(history).map((stat) => [stat.stage, stat]));
  const observed = topLevelSpans(run);
  const done: StageForecast[] = observed
    .filter((span) => span.end_ms != null)
    .map((span) => ({
      stage: span.stage,
      phase: span.phase,
      start_offset_ms: span.start_ms - runStart,
      end_offset_ms: span.end_ms! - runStart,
      status: "done",
      basis: "observed",
    }));
  const base = {
    basis_runs: history.map((other) => other.run_id),
    finished_runs: finished.length,
    elapsed_ms: elapsed,
  };

  if (run.state !== "running") {
    return {
      ...base,
      method: "finished",
      pace: paceFactor(run, stats, nowMs),
      remaining_p50_ms: 0,
      remaining_p90_ms: 0,
      finish_p50_ms: run.ended_ms,
      finish_p90_ms: run.ended_ms,
      fraction_complete: run.state === "passed" ? 1 : null,
      current_stage: null,
      current_stage_elapsed_ms: null,
      current_stage_typical_ms: null,
      current_stage_p90_ms: null,
      overrunning: false,
      calibration: null,
      solver: null,
      stage_work: null,
      stages: done,
      note: null,
    };
  }

  const pace = paceFactor(run, stats, nowMs);
  const scale = pace ?? 1;
  const rate = calibrationRate(run.calibration);
  const current = observed.find((span) => span.end_ms == null) ?? null;
  const anchor = current ?? (observed.length ? observed[observed.length - 1] : null);
  const anchorBlock = anchor ? stageBlock(run, anchor.stage) : null;
  const currentElapsed = current && anchorBlock ? nowMs - anchorBlock.start_ms : null;
  const currentStat = current ? stats.get(current.stage) : undefined;
  const solving =
    current != null && (current.phase === "calibrate" || /calibrat/.test(current.stage));
  const calibrating = solving && rate != null;
  const solver = solving ? solverForecast(run, runs, rate) : null;
  const work = stageWorkRate(current, nowMs);
  const rateFloor = Math.max(
    calibrating ? rate!.remaining_ms : 0,
    work?.remaining_ms ?? 0,
    solver?.remaining_p50_ms ?? 0,
  );
  const rateFloorP90 = Math.max(rateFloor, solver?.remaining_p90_ms ?? 0);
  const measuredLeft = calibrating || work != null || solver != null;

  // Past runs that reached the anchor stage.
  const durations: number[] = [];
  const after: number[] = [];
  if (anchor) {
    for (const other of finished) {
      const block = stageBlock(other, anchor.stage);
      if (!block || block.end_ms == null) continue;
      durations.push(block.end_ms - block.start_ms);
      after.push(other.ended_ms! - block.end_ms);
    }
  }

  let method: BuildForecast["method"] = "none";
  let currentRange: Range = { p50: 0, p90: 0 };
  let afterRange: Range | null = null;
  let overrunning = false;
  if (anchor && after.length) {
    method = "milestone";
    if (current) {
      const longer = durations.filter((duration) => duration > currentElapsed!);
      const conditional = range(longer.map((duration) => duration - currentElapsed!));
      overrunning = !longer.length;
      // Past every comparable run: no data on how much longer it takes.
      currentRange = conditional ?? { p50: 0.1 * currentElapsed!, p90: 0.5 * currentElapsed! };
    } else {
      // Between stages: count the gap already spent since the last one ended.
      const since = nowMs - (anchorBlock?.end_ms ?? nowMs);
      currentRange = { p50: -since, p90: -since };
    }
    const scaled = range(after.map((value) => value * scale))!;
    afterRange = scaled;
  } else if (finished.length) {
    method = "run_total";
    const totals = range(finished.map((other) => (other.ended_ms! - other.started_ms!) * scale))!;
    afterRange = { p50: Math.max(0, totals.p50 - elapsed), p90: Math.max(0, totals.p90 - elapsed) };
    overrunning = totals.p90 < elapsed;
  } else if (measuredLeft) {
    method = "rate_only";
  }
  // A stage that reports its own batches is timed by them: its measured
  // rate is specific to this run, where history only says what other runs
  // took. Wait for a few units so the rate means something. The solver's
  // epoch rate, with the size-search passes still expected, stays a floor.
  const measured = current?.work != null && work != null && work.done >= Math.min(3, work.total);
  if (measured) {
    currentRange = { p50: work!.remaining_ms, p90: work!.remaining_ms * 1.25 };
    overrunning = false;
  } else if (measuredLeft) {
    currentRange = {
      p50: Math.max(currentRange.p50, rateFloor),
      p90: Math.max(currentRange.p90, rateFloorP90),
    };
  }

  let p50: number | null = null;
  let p90: number | null = null;
  if (method !== "none") {
    const afterP50 = afterRange?.p50 ?? 0;
    const afterP90 = afterRange?.p90 ?? 0;
    p50 = Math.max(0, currentRange.p50 + afterP50);
    // A handful of past runs understates the spread; keep the p90 at least
    // 30% (and 30 seconds) above the p50.
    p90 = Math.max(
      p50 * 1.3 + 30_000,
      p50 + Math.sqrt((currentRange.p90 - currentRange.p50) ** 2 + (afterP90 - afterP50) ** 2),
    );
  }

  // Lay out the stages still ahead (the order the most recent finished run
  // took after the anchor stage) so they end at the forecast.
  const stages: StageForecast[] = [...done];
  const currentRemaining = Math.max(0, method === "milestone" ? currentRange.p50 : rateFloor);
  let cursor = elapsed;
  if (current) {
    stages.push({
      stage: current.stage,
      phase: current.phase,
      start_offset_ms: current.start_ms - runStart,
      end_offset_ms: cursor + currentRemaining,
      status: "running",
      basis:
        measuredLeft && rateFloor >= currentRemaining
          ? "measured_rate"
          : method === "milestone"
            ? "history"
            : "unknown",
    });
    cursor += currentRemaining;
  }
  const reference = finished[0] ?? history[0];
  const seen = new Set(observed.map((span) => span.stage));
  const ahead: StageStat[] = [];
  if (reference) {
    const order = topLevelSpans(reference).map((span) => span.stage);
    const from = anchor ? order.lastIndexOf(anchor.stage) : -1;
    for (const stage of order.slice(from + 1)) {
      const stat = stats.get(stage);
      if (stat && !seen.has(stage) && !ahead.includes(stat)) ahead.push(stat);
    }
  }
  const aheadTypical = ahead.reduce((sum, stat) => sum + stat.median_ms, 0);
  const aheadBudget = p50 != null ? Math.max(0, p50 - currentRemaining) : aheadTypical * scale;
  const stretch = aheadTypical > 0 ? aheadBudget / aheadTypical : 1;
  for (const stat of ahead) {
    const duration = stat.median_ms * stretch;
    stages.push({
      stage: stat.stage,
      phase: stat.phase,
      start_offset_ms: cursor,
      end_offset_ms: cursor + duration,
      status: "pending",
      basis: "history",
    });
    cursor += duration;
  }

  let note: string | null = null;
  if (!finished.length) {
    note = measuredLeft
      ? `No finished run of this pipeline and stage sequence yet; the estimate covers ${
          current ? formatStageName(current.stage).toLowerCase() : "the current stage"
        } only, not the stages after it.`
      : "No finished run of this pipeline and stage sequence yet, so there is nothing to forecast from.";
  } else if (method === "run_total") {
    note = "No finished run reached this stage; the estimate uses typical total run time.";
  } else if (overrunning) {
    note = "This stage has already run longer than in any comparable run, so the estimate is uncertain.";
  } else if (calibrating && !solver) {
    note = "Solver passes can repeat (size search, refits); later passes count only through past runs.";
  }
  const passes = solver ? solverNote(solver) : null;
  if (passes) note = note ? `${note} ${passes}` : passes;
  return {
    ...base,
    method,
    pace,
    remaining_p50_ms: p50,
    remaining_p90_ms: p90,
    finish_p50_ms: p50 != null ? nowMs + p50 : null,
    finish_p90_ms: p90 != null ? nowMs + p90 : null,
    fraction_complete: p50 != null && elapsed + p50 > 0 ? elapsed / (elapsed + p50) : null,
    current_stage: current?.stage ?? null,
    current_stage_elapsed_ms: currentElapsed,
    current_stage_typical_ms: currentStat?.finished_median_ms ?? null,
    current_stage_p90_ms: currentStat?.finished_p90_ms ?? null,
    overrunning,
    calibration: calibrating ? rate : null,
    solver,
    stage_work: work,
    stages,
    note,
  };
}

export interface GateStat {
  gate: string;
  failures: number;
  runs: number;
  // Compute already spent when the gate failed (median across failures).
  median_offset_ms: number | null;
  last_failed_run: string | null;
  last_message: string | null;
  reasons: { reason: string; count: number }[];
}

// Group batched gate failure lines ("Export input mass failed: ...") by the
// check that produced them.
export function failureReason(line: string): string {
  const head = line.split(/:\s/)[0].trim();
  return head.length > 90 ? `${head.slice(0, 87)}…` : head;
}

export function gateStatistics(runs: BuildTimeline[]): GateStat[] {
  interface GateEntry {
    offsets: number[];
    failures: number;
    last: BuildTimeline | null;
    message: string | null;
    reasons: Map<string, number>;
  }
  const byGate = new Map<string, GateEntry>();
  const sorted = [...runs].sort((a, b) => (a.started_ms ?? 0) - (b.started_ms ?? 0));
  for (const run of sorted) {
    for (const span of run.spans) {
      if (!span.is_gate || span.status !== "failed") continue;
      const entry: GateEntry = byGate.get(span.stage) ?? {
        offsets: [],
        failures: 0,
        last: null,
        message: null,
        reasons: new Map(),
      };
      entry.failures += 1;
      if (run.started_ms != null) entry.offsets.push(span.start_ms - run.started_ms);
      entry.last = run;
      entry.message = span.message;
      for (const line of span.failures) {
        const reason = failureReason(line);
        entry.reasons.set(reason, (entry.reasons.get(reason) ?? 0) + 1);
      }
      byGate.set(span.stage, entry);
    }
  }
  return [...byGate]
    .map(([gate, entry]) => ({
      gate,
      failures: entry.failures,
      runs: runs.length,
      median_offset_ms: entry.offsets.length ? quantile(entry.offsets, 0.5) : null,
      last_failed_run: entry.last?.run_id ?? null,
      last_message: entry.message,
      reasons: [...entry.reasons]
        .map(([reason, count]) => ({ reason, count }))
        .sort((a, b) => b.count - a.count),
    }))
    .sort((a, b) => (b.median_offset_ms ?? 0) * b.failures - (a.median_offset_ms ?? 0) * a.failures);
}

// How a run that did not finish ended: a recorded failure, a refusal by its
// gates at the end of the run, or silence with no final event.
export type StopOutcome = "failed" | "blocked" | "stalled";

export interface RecordedCount {
  value: string;
  count: number;
}

export interface StopStat {
  outcome: StopOutcome;
  stage: string | null;
  runs: number;
  // Median run time from the start to where the runs stopped: what a stop
  // there throws away.
  median_time_at_stop_ms: number | null;
  // What the runs wrote about the stop, most frequent first. Only recorded
  // values; nothing here is inferred.
  error_types: RecordedCount[];
  error_codes: RecordedCount[];
  failure_classes: RecordedCount[];
  // Failure messages, or the gate and check failure lines.
  reasons: RecordedCount[];
  // Runs that recorded none of the above.
  unexplained: number;
  last_run_id: string | null;
}

function stoppedStage(run: BuildTimeline): string | null {
  const top = run.spans.filter((span) => span.depth === 0);
  return run.failure?.stage ?? top[top.length - 1]?.stage ?? run.current_stage;
}

// Runs that did not finish, grouped by how they ended and the stage they
// stopped in, with what each group recorded. A run that went silent wrote
// no final event, so it has nothing to report about why.
export function stopStatistics(runs: BuildTimeline[]): StopStat[] {
  interface Entry {
    outcome: StopOutcome;
    stage: string | null;
    times: number[];
    runs: number;
    errorTypes: Map<string, number>;
    errorCodes: Map<string, number>;
    classes: Map<string, number>;
    reasons: Map<string, number>;
    unexplained: number;
    last: BuildTimeline | null;
  }
  const count = (map: Map<string, number>, value: string | null | undefined) => {
    if (value) map.set(value, (map.get(value) ?? 0) + 1);
  };
  const groups = new Map<string, Entry>();
  const sorted = [...runs].sort((a, b) => (a.started_ms ?? 0) - (b.started_ms ?? 0));
  for (const run of sorted) {
    if (run.state !== "failed" && run.state !== "blocked" && run.state !== "stalled") continue;
    const outcome: StopOutcome = run.state;
    const stage = stoppedStage(run);
    const key = `${outcome}:${stage ?? ""}`;
    const entry: Entry = groups.get(key) ?? {
      outcome,
      stage,
      times: [],
      runs: 0,
      errorTypes: new Map(),
      errorCodes: new Map(),
      classes: new Map(),
      reasons: new Map(),
      unexplained: 0,
      last: null,
    };
    entry.runs += 1;
    const end = run.ended_ms ?? run.updated_ms;
    if (run.started_ms != null && end != null) entry.times.push(end - run.started_ms);
    const failure = outcome === "stalled" ? null : run.failure;
    const lines = run.spans
      .filter((span) => span.status === "failed")
      .flatMap((span) => span.failures.map(failureReason));
    // A refusal's own message is the dashboard's summary; its failure lines
    // are what the gates recorded, or else the gates its block names.
    const message = outcome === "failed" && failure?.message ? failureReason(failure.message) : null;
    const block = failure?.block ?? null;
    const blockLines = block
      ? block.blocking_gate_ids.length
        ? block.blocking_gate_ids
        : [blockSummary(block)]
      : [];
    const reasons = new Set(lines.length ? lines : message ? [message] : blockLines);
    // A failure's class is recorded, and so is a version 3 refusal; a
    // version 2 refusal is inferred from gate counts, so its class is not counted.
    const recordedClass = outcome === "failed" || block != null ? failure?.failure_class : null;
    count(entry.errorTypes, failure?.error_type);
    count(entry.errorCodes, failure?.error_code);
    count(entry.classes, recordedClass);
    for (const reason of reasons) count(entry.reasons, reason);
    if (!failure?.error_type && !failure?.error_code && !recordedClass && !reasons.size) {
      entry.unexplained += 1;
    }
    entry.last = run;
    groups.set(key, entry);
  }
  const ranked = (map: Map<string, number>) =>
    [...map].map(([value, n]) => ({ value, count: n })).sort((a, b) => b.count - a.count);
  return [...groups.values()]
    .map((entry) => ({
      outcome: entry.outcome,
      stage: entry.stage,
      runs: entry.runs,
      median_time_at_stop_ms: entry.times.length ? quantile(entry.times, 0.5) : null,
      error_types: ranked(entry.errorTypes),
      error_codes: ranked(entry.errorCodes),
      failure_classes: ranked(entry.classes),
      reasons: ranked(entry.reasons),
      unexplained: entry.unexplained,
      last_run_id: entry.last?.run_id ?? null,
    }))
    .sort(
      (a, b) =>
        b.runs * (b.median_time_at_stop_ms ?? 0) - a.runs * (a.median_time_at_stop_ms ?? 0) || b.runs - a.runs,
    );
}

export interface PhaseTotals {
  run_id: string;
  state: BuildRunState;
  started_ms: number | null;
  total_ms: number | null;
  phases: Record<BuildPhase, number>;
}

export function phaseTotals(run: BuildTimeline, nowMs: number = Date.now()): PhaseTotals {
  const phases: Record<BuildPhase, number> = {
    setup: 0,
    checks: 0,
    compile: 0,
    calibrate: 0,
    export: 0,
  };
  for (const span of topLevelSpans(run)) {
    phases[span.phase] += spanDurationMs(span, nowMs);
  }
  return {
    run_id: run.run_id,
    state: run.state,
    started_ms: run.started_ms,
    total_ms: runDurationMs(run, nowMs),
    phases,
  };
}

// The list view ships timelines without per-epoch calibration points.
export function compactTimeline(timeline: BuildTimeline): BuildTimeline {
  return { ...timeline, calibration: [], readings: [] };
}
