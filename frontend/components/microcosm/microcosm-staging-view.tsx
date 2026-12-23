"use client";

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";

import { useCountry } from "@/components/layout/country-context";
import { CalibrationExplorerDataPrefetch } from "@/components/microcosm/calibration-explorer-map";
import { BuildMonitorView } from "@/components/microcosm/build-monitor-view";
import { useViewerZone, ViewerTime } from "@/components/microcosm/viewer-time";
import { StagingCalibrationMapPanel } from "@/components/microcosm/staging-calibration-map-panel";
import {
  parseStagingTab,
  StagingPageTabs,
  type StagingTab,
} from "@/components/microcosm/staging-page-tabs";
import { EmptyState } from "@/components/shared/empty-state";
import {
  differingPercentDigits,
  fmt,
  fmtCompact,
  fmtDecimal,
  fmtMoney,
  fmtSignedMoney,
  shortReleaseId,
} from "@/components/shared/format";
import { HelpHint } from "@/components/shared/help-hint";
import { KpiCard } from "@/components/shared/kpi-card";
import { LoadingBlock } from "@/components/shared/LoadingBlock";
import {
  overviewMetricLabelTypographyClassName,
  overviewMetricValueClassName,
} from "@/components/shared/overview-metric";
import { PageHeader } from "@/components/shared/page-header";
import { SectionCard } from "@/components/shared/section-card";
import { StatusPill, type StatusTone } from "@/components/shared/status-pill";
import {
  useMicrocosmStagingCompare,
  useMicrocosmStagingRun,
  useMicrocosmStagingRuns,
  type MicrocosmStagedBundle,
  type MicrocosmStagedBundleDetail,
  type MicrocosmStagingRunResponse,
  type MicrocosmStagingRunSummary,
} from "@/lib/api/hooks/use-microcosm";
import type { CandidateRunState } from "@/lib/microcosm/staging-run-state";
import { shortDateTime, type ViewerZone } from "@/lib/microcosm/viewer-time";
import { countryRegistration, hasCapability } from "@policyengine/calibration-tree/countries";
import {
  formatCandidateCurrentStatus,
  formatStagingCurrentStatus,
  formatStagingStatus,
  formatStateSource,
} from "@/lib/microcosm/staging-status";
import { formatWeightedTargetError } from "@/lib/microcosm/target-change-visualization";
import { stagingComparisonBaseline } from "@/lib/microcosm/calibration-selection";
import { candidateRunSelection } from "@/lib/microcosm/build-run-selection";
import {
  stagingCandidateEntries,
  type StagingCandidateEntry,
  type VerificationGroupChecks,
} from "@/lib/microcosm/staging-candidates";
import { stagingRunForCountry, withStagingRun } from "@/lib/microcosm/staging-run-url";
import type { VerificationGroupMode } from "@policyengine/calibration-tree/staging-run-files";

type LossKind = "normalized_target_loss" | "raw_optimizer_objective" | undefined;

function fmtLoss(value: number | null | undefined, kind: LossKind): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return kind === "normalized_target_loss"
    ? fmt(value, { pct: true, digits: 2 })
    : fmtDecimal(value);
}

function pct(value: number | null | undefined) {
  return value == null ? "—" : fmt(value, { pct: true, digits: 1 });
}

function validationTone(absRel: number | null | undefined): "positive" | "neutral" | "negative" {
  if (absRel == null) return "neutral";
  if (absRel <= 0.1) return "positive";
  if (absRel <= 0.25) return "neutral";
  return "negative";
}

// Where a candidate's calibration diagnostics came from. A staged bundle is
// the dataset the build uploaded to the release repository under
// staged/<run_id>/ for inspection before any release: unreleased by
// definition, and flagged as such wherever its diagnostics are shown.
type CalibrationOrigin = "staged_bundle" | "telemetry_upload" | null;

function calibrationOrigin(
  calibration: { source?: string | null } | null | undefined,
): CalibrationOrigin {
  if (!calibration) return null;
  return calibration.source === "huggingface_staged_bundle"
    ? "staged_bundle"
    : "telemetry_upload";
}

function CalibrationOriginPill({ origin }: { origin: CalibrationOrigin }) {
  if (origin === "staged_bundle") {
    return (
      <StatusPill tone="warning">Unreleased · staged dataset</StatusPill>
    );
  }
  if (origin === "telemetry_upload") {
    return <StatusPill tone="neutral">Uploaded with telemetry</StatusPill>;
  }
  return null;
}
function statusTone(status: string | null | undefined): StatusTone {
  if (status === "passed" || status === "published" || status === "completed") {
    return "success";
  }
  if (status === "failed") return "danger";
  if (status === "blocked" || status === "stalled") return "warning";
  if (status === "running" || status === "queued") return "info";
  return "neutral";
}

function timestampFromId(value: string | null | undefined): string | null {
  const match = value?.match(/(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$/);
  if (!match) return null;
  const [, year, month, day, hour, minute, second] = match;
  return `${year}-${month}-${day}T${hour}:${minute}:${second}Z`;
}

function runStartTimestamp(run: MicrocosmStagingRunSummary): string | null | undefined {
  return (
    run.started_at ??
    timestampFromId(run.candidate_release_id) ??
    timestampFromId(run.run_id) ??
    run.updated_at
  );
}

// A run in the picker: its start in the viewer's zone, with the zone's short
// name, and its short identifier.
export function runLabel(run: MicrocosmStagingRunSummary, zone: ViewerZone | null): string {
  return `${shortDateTime(runStartTimestamp(run), zone, { zoneName: true })} · ${shortReleaseId(
    run.candidate_release_id || run.run_id,
  )}`;
}

// A staged build without a run in the picker: when it was staged, in the
// viewer's zone, and the build its report names, else its run ID.
export function stagedBuildLabel(
  stagedBundle: Pick<MicrocosmStagedBundle, "run_id" | "staged_at" | "build">,
  zone: ViewerZone | null,
): string {
  return `${shortDateTime(stagedBundle.staged_at, zone, { zoneName: true })} · ${
    stagedBundle.build ?? stagedBundle.run_id
  }`;
}

function verdictTone(verdict: MicrocosmStagedBundle["verdict"]): StatusTone {
  if (verdict === "passed") return "success";
  if (verdict === "failed") return "danger";
  return "neutral";
}

function verdictLabel(verdict: MicrocosmStagedBundle["verdict"]): string {
  if (verdict === "passed") return "Passed";
  if (verdict === "failed") return "Failed";
  return "No report";
}

type CandidateEntry = StagingCandidateEntry<MicrocosmStagingRunSummary>;

// A picker entry's label: a run's, else its staged build's.
function entryLabel(entry: CandidateEntry, zone: ViewerZone | null): string {
  return entry.run
    ? runLabel(entry.run, zone)
    : stagedBuildLabel(entry.staged_bundle!, zone);
}

// A picker entry's state: a run's status, else its staged build's verdict.
function entryState(entry: CandidateEntry): { tone: StatusTone; label: string; title?: string } {
  if (entry.run) {
    return {
      tone: statusTone(entry.run.status),
      label: formatStagingStatus(entry.run.status),
      title: stateSourceTitle(entry.run),
    };
  }
  const verdict = entry.staged_bundle?.verdict ?? null;
  return { tone: verdictTone(verdict), label: verdictLabel(verdict) };
}

// The staged build's verdict beside a picker entry: a diamond, where a run's
// status is a dot.
function VerdictMarker({ stagedBundle }: { stagedBundle: MicrocosmStagedBundle | null }) {
  if (!stagedBundle) return null;
  const label = `Verdict: ${verdictLabel(stagedBundle.verdict)}`;
  return (
    <span
      title={label}
      className={`h-2 w-2 shrink-0 rotate-45 ${STATUS_INDICATOR_CLASS[verdictTone(stagedBundle.verdict)]}`}
    >
      <span className="sr-only">{label}</span>
    </span>
  );
}

// Where the run picker's states come from; each option's tooltip names it.
function stateSourceTitle(run: MicrocosmStagingRunSummary): string {
  return `State from the ${formatStateSource(run.state_source).toLowerCase()}`;
}

const STATUS_INDICATOR_CLASS: Record<StatusTone, string> = {
  success: "swatch-pos",
  warning: "swatch-warn",
  danger: "swatch-neg",
  info: "swatch-info",
  neutral: "swatch-neutral",
};

function RunSelect({
  entries,
  selected,
  placeholder,
  zone,
  onSelect,
}: {
  entries: CandidateEntry[];
  selected: string;
  placeholder: string;
  zone: ViewerZone | null;
  onSelect: (runId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const selectedEntry = entries.find((entry) => entry.run_id === selected);
  const selectedState = selectedEntry ? entryState(selectedEntry) : null;
  const disabled = !entries.length;

  useEffect(() => {
    if (!open) return;
    const closeOnOutsideClick = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", closeOnOutsideClick);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("mousedown", closeOnOutsideClick);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative w-[28rem] max-w-full">
      <button
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((current) => !current)}
        className={`flex h-9 w-full min-w-0 items-center gap-1.5 rounded-md border px-3 text-left text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
          selectedEntry
            ? "border-primary bg-primary/5"
            : "border-border bg-background hover:bg-muted/40"
        }`}
      >
        {selectedEntry && selectedState ? (
          <span
            aria-hidden="true"
            className={`h-2 w-2 shrink-0 rounded-full ${
              selectedEntry.run ? STATUS_INDICATOR_CLASS[selectedState.tone] : ""
            }`}
          />
        ) : null}
        <span className="min-w-0 flex-1 truncate font-medium">
          {selectedEntry ? entryLabel(selectedEntry, zone) : placeholder}
        </span>
        {selectedEntry && selectedState ? (
          <>
            <VerdictMarker stagedBundle={selectedEntry.staged_bundle} />
            <span className="shrink-0 text-xs text-muted-foreground" title={selectedState.title}>
              {selectedState.label}
            </span>
          </>
        ) : null}
        <svg
          width="10"
          height="6"
          viewBox="0 0 10 6"
          fill="none"
          className={`shrink-0 text-muted-foreground transition-transform ${
            open ? "rotate-180" : ""
          }`}
        >
          <path
            d="M1 1l4 4 4-4"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>

      {open ? (
        <div className="absolute right-0 top-10 z-50 w-full min-w-[22rem] overflow-hidden rounded-md border border-border bg-popover shadow-lg">
          <ul role="listbox" aria-label="Run" className="max-h-80 overflow-y-auto p-1 text-sm">
            {entries.map((entry) => {
              const active = entry.run_id === selected;
              const state = entryState(entry);
              return (
                <li key={entry.run_id} role="presentation">
                  <button
                    type="button"
                    role="option"
                    aria-selected={active}
                    onClick={() => {
                      onSelect(entry.run_id);
                      setOpen(false);
                    }}
                    className={`flex w-full items-center gap-2 rounded px-2 py-2 text-left hover:bg-muted ${
                      active ? "bg-muted/40" : ""
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        entry.run ? STATUS_INDICATOR_CLASS[state.tone] : ""
                      }`}
                    />
                    <span className="min-w-0 flex-1 truncate font-medium">{entryLabel(entry, zone)}</span>
                    <VerdictMarker stagedBundle={entry.staged_bundle} />
                    <span className="shrink-0 text-xs text-muted-foreground" title={state.title}>
                      {state.label}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
          <p className="border-t border-border px-3 py-2 text-[11px] leading-snug text-muted-foreground">
            States come from the telemetry collector when it has a record of the run, otherwise
            from the Hugging Face staging repository.
          </p>
        </div>
      ) : null}
    </div>
  );
}

function agoLabel(value: string | null | undefined): string {
  const t = value ? new Date(value).valueOf() : NaN;
  if (!Number.isFinite(t)) return "";
  const mins = Math.round((Date.now() - t) / 60000);
  if (mins < 60) return `${mins}m ago`;
  if (mins < 60 * 48) return `${Math.round(mins / 60)}h ago`;
  return `${Math.round(mins / 60 / 24)}d ago`;
}

// An overview time in the viewer's zone and named, with how long ago it was:
// "Nov 3, 09:50 PM GMT+4 · 3d ago".
function timeWithAgo(value: string | null | undefined, zone: ViewerZone | null): string {
  const ago = agoLabel(value);
  return `${shortDateTime(value, zone, { zoneName: true })}${ago ? ` · ${ago}` : ""}`;
}

// How far a time is from now: "3d ago" before it, "in 27d" after it.
function relativeLabel(value: string | null | undefined): string {
  const time = value ? new Date(value).valueOf() : NaN;
  if (!Number.isFinite(time)) return "";
  const minutes = Math.round((time - Date.now()) / 60000);
  if (minutes <= 0) return agoLabel(value);
  if (minutes < 60) return `in ${minutes}m`;
  if (minutes < 60 * 48) return `in ${Math.round(minutes / 60)}h`;
  return `in ${Math.round(minutes / 60 / 24)}d`;
}

// A future time, such as when a staged build may be deleted, in the viewer's
// zone and named, with how long until it: "Jan 19, 05:00 AM EST · in 27d".
function timeWithRelative(value: string | null | undefined, zone: ViewerZone | null): string {
  const relative = relativeLabel(value);
  return `${shortDateTime(value, zone, { zoneName: true })}${relative ? ` · ${relative}` : ""}`;
}

const GROUP_MODE_LABEL: Record<VerificationGroupMode, string> = {
  enforce: "Enforce",
  report: "Report",
  skip: "Skip",
};

// Check names by group: "Build: a, b · Promotion: c", or "None".
function groupChecksLabel(checks: VerificationGroupChecks): string {
  const groups = [
    ["Build", checks.build],
    ["Promotion", checks.promotion],
  ] as const;
  const named = groups.filter(([, names]) => names.length > 0);
  return named.length
    ? named.map(([group, names]) => `${group}: ${names.join(", ")}`).join(" · ")
    : "None";
}

// A staged build without a run: the selected entry has a staged build and no
// copy of a run's documents.
export function isStagedBuildWithoutRun(run: {
  staged_bundle?: Pick<MicrocosmStagedBundleDetail, "has_run"> | null;
}): boolean {
  return run.staged_bundle?.has_run === false;
}

// The selected staged build's rows: its verdict, and its report's release,
// build and groups when it has a report; when it was staged and may be
// deleted; and any problem with its files.
function StagedBundleRows({
  stagedBundle,
  zone,
}: {
  stagedBundle: MicrocosmStagedBundleDetail;
  zone: ViewerZone | null;
}) {
  const problems = [stagedBundle.problem, stagedBundle.report_problem].filter(
    (problem): problem is string => Boolean(problem),
  );
  return (
    <>
      <OverviewRow label="Verdict" value={verdictLabel(stagedBundle.verdict)} />
      {stagedBundle.verdict != null && (
        <>
          {stagedBundle.release && <OverviewRow label="Release" value={stagedBundle.release} />}
          {stagedBundle.build && <OverviewRow label="Build" value={stagedBundle.build} />}
          {stagedBundle.release_candidate != null && (
            <OverviewRow
              label="Release candidate"
              value={stagedBundle.release_candidate ? "Yes" : "No"}
            />
          )}
          {stagedBundle.modes && (
            <>
              <OverviewRow
                label="Build checks"
                value={GROUP_MODE_LABEL[stagedBundle.modes.build]}
              />
              <OverviewRow
                label="Promotion checks"
                value={GROUP_MODE_LABEL[stagedBundle.modes.promotion]}
              />
            </>
          )}
          {stagedBundle.blocking && (
            <OverviewRow label="Failed checks" value={groupChecksLabel(stagedBundle.blocking)} wrap />
          )}
          {stagedBundle.waived && (
            <OverviewRow label="Waived checks" value={groupChecksLabel(stagedBundle.waived)} wrap />
          )}
          {stagedBundle.verified_at && (
            <OverviewRow label="Verified" value={timeWithAgo(stagedBundle.verified_at, zone)} />
          )}
        </>
      )}
      <OverviewRow label="Staged" value={timeWithAgo(stagedBundle.staged_at, zone)} />
      <OverviewRow
        label="Expires"
        value={stagedBundle.expires_at ? timeWithRelative(stagedBundle.expires_at, zone) : "—"}
      />
      {problems.length > 0 && (
        <OverviewRow label="Staged build problem" value={problems.join("; ")} wrap />
      )}
    </>
  );
}

// What the run's Hugging Face copy last recorded: "Running, Calibration,
// epoch 273 of 1500 · updated Oct 20, 06:09 · 2d ago".
function huggingFaceCopyLabel(
  state: CandidateRunState,
  progress: Record<string, unknown>,
  zone: ViewerZone | null,
): string {
  const recorded = [formatStagingStatus(state.hugging_face_status)];
  if (state.hugging_face_stage) {
    recorded.push(formatStagingCurrentStatus({ ...progress, stage: state.hugging_face_stage }));
  }
  return `${recorded.join(", ")} · updated ${timeWithAgo(state.hugging_face_updated_at, zone)}`;
}

// Whether the Run internals sections read a Hugging Face copy that has fallen
// behind the collector's record, which the note below then says. An
// unfinished run's stage events and calibration progress come from the
// collector's record instead, so no copy is behind them.
export function runInternalsReadTheCopy(run: {
  state?: CandidateRunState | null;
  run_internals_source?: string | null;
}): boolean {
  return run.run_internals_source !== "collector" && Boolean(run.state?.hugging_face_differs);
}

// The Run internals note when the run's Hugging Face copy, which those
// sections read, has fallen behind the collector's record.
export function HuggingFaceCopyNote({
  state,
  progress,
  zone,
}: {
  state: CandidateRunState;
  progress: Record<string, unknown>;
  zone: ViewerZone | null;
}) {
  return (
    <span>
      These sections read the run&apos;s Hugging Face copy ({huggingFaceCopyLabel(state, progress, zone)}); the
      status above comes from the telemetry collector.
    </span>
  );
}

// A stage event's start in the Stage timeline table.
export function StageEventTime({ time, zone }: { time: string | null; zone: ViewerZone | null }) {
  const ms = time ? Date.parse(time) : NaN;
  if (Number.isNaN(ms)) return <>{shortDateTime(time, zone)}</>;
  return (
    <ViewerTime ms={ms}>{shortDateTime(time, zone, { zoneName: true })}</ViewerTime>
  );
}

// An overview row. Hovering over the value shows it in full, as it may be
// truncated.
function OverviewRow({
  label,
  value,
  wrap = false,
}: {
  label: string;
  value: string;
  // Long text, such as a failure message, wraps to three lines instead of one.
  wrap?: boolean;
}) {
  return (
    <>
      <div
        className={`whitespace-nowrap px-5 text-primary ${overviewMetricLabelTypographyClassName}`}
      >
        {label}
      </div>
      <div
        className={`min-w-0 pr-5 text-xs ${wrap ? "line-clamp-3 break-words" : "truncate"} ${overviewMetricValueClassName}`}
        title={value}
      >
        {value}
      </div>
    </>
  );
}

// The selected candidate's identity and state, and its staged build when it
// has one. The state is the telemetry collector's when it has a record of
// the run, else the Hugging Face copy's; when the copy has fallen behind the
// collector, the card also says what the copy still records. A staged build
// without a run has no run state to show.
export function CandidateOverview({
  candidateReleaseId,
  state,
  progress,
  calibration,
  collectorNote,
  zone,
  stagedBundle = null,
}: {
  candidateReleaseId: string;
  state: CandidateRunState | null;
  progress: Record<string, unknown>;
  calibration: MicrocosmStagingRunResponse["calibration"];
  collectorNote: string | null;
  zone: ViewerZone | null;
  stagedBundle?: MicrocosmStagedBundleDetail | null;
}) {
  // A staged build without a run has no run rows: the route gives it no state.
  const withoutRun = isStagedBuildWithoutRun({ staged_bundle: stagedBundle });
  const currentStatus = state
    ? formatCandidateCurrentStatus(state)
    : formatStagingCurrentStatus(progress);
  const huggingFaceCopy = state?.hugging_face_differs
    ? huggingFaceCopyLabel(state, progress, zone)
    : null;
  const lastUpdate = timeWithAgo(state?.updated_at, zone);
  const lastHeartbeat = state?.heartbeat_at ? timeWithAgo(state.heartbeat_at, zone) : null;
  return (
    <SectionCard title="Candidate overview" className="w-full" padded={false}>
      <div className="grid grid-cols-[min-content_minmax(0,1fr)] items-baseline gap-y-3 py-3.5">
        <OverviewRow label="Candidate" value={candidateReleaseId} />
        {!withoutRun && (
          <>
            <OverviewRow label="Status" value={formatStagingStatus(state?.status ?? null)} />
            {state && <OverviewRow label="Status from" value={formatStateSource(state.state_source)} />}
            <OverviewRow label="Last update" value={lastUpdate} />
            {state?.heartbeat_at && lastHeartbeat && (
              <OverviewRow label="Last heartbeat" value={lastHeartbeat} />
            )}
            <OverviewRow label="Current status" value={currentStatus} />
            {state?.failure?.message && (
              <OverviewRow label="Failure" value={state.failure.message} wrap />
            )}
            {huggingFaceCopy && (
              <OverviewRow label="Hugging Face copy" value={huggingFaceCopy} />
            )}
          </>
        )}
        {stagedBundle && <StagedBundleRows stagedBundle={stagedBundle} zone={zone} />}
        {calibration && (
          <>
            <div
              className={`whitespace-nowrap px-5 text-primary ${overviewMetricLabelTypographyClassName}`}
            >
              Dataset
            </div>
            <div className={`min-w-0 text-xs ${overviewMetricValueClassName}`}>
              <CalibrationOriginPill origin={calibrationOrigin(calibration)} />
            </div>
          </>
        )}
      </div>
      {collectorNote && (
        <p className="border-t border-border/60 px-5 py-2 text-xs text-muted-foreground">
          {collectorNote}
        </p>
      )}
    </SectionCard>
  );
}

// Human rendering for the small details dicts events carry (n_targets,
// learning_rate, gate results, repair factors…).
function detailChips(details: unknown): [string, string][] {
  if (!details || typeof details !== "object") return [];
  return Object.entries(details as Record<string, unknown>)
    .filter(
      ([, v]) =>
        v == null ||
        ["string", "number", "boolean"].includes(typeof v) ||
        // A list of names, such as the gates that refused a candidate.
        (Array.isArray(v) && v.every((item) => typeof item === "string")),
    )
    .slice(0, 8)
    .map(([k, v]) => {
      const num = typeof v === "number";
      const shown = Array.isArray(v)
        ? v.length
          ? v.join(", ")
          : "none"
        : num
          ? Math.abs(v as number) >= 1000
            ? fmtCompact(v as number)
            : fmt(v as number, { digits: Math.abs(v as number) < 1 ? 4 : 2 })
          : String(v);
      return [k, shown] as [string, string];
    });
}

function durationLabel(ms: number | null): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return "—";
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m`;
}

function LossSparkline({ values }: { values: number[] }) {
  if (!values.length) return <div className="text-sm text-muted-foreground">No loss points yet.</div>;
  const finite = values.filter((value) => Number.isFinite(value));
  const min = Math.min(...finite);
  const max = Math.max(...finite);
  const span = max - min || 1;
  return (
    <div className="flex h-24 items-end gap-0.5 rounded-md border border-border bg-muted/20 p-2">
      {finite.slice(-120).map((value, index) => (
        <div
          key={`${index}-${value}`}
          className="min-w-0 flex-1 rounded-t bg-primary/70"
          style={{ height: `${Math.max(4, ((value - min) / span) * 88)}px` }}
          title={fmt(value, { digits: 4 })}
        />
      ))}
    </div>
  );
}

function RunInternalsPanel({
  runData,
  lossValues,
  status,
  stage,
  huggingFaceCopyNote,
  buildManifest,
  artifacts,
  open,
  onOpenChange,
  zone,
  className = "",
}: {
  runData: MicrocosmStagingRunResponse;
  lossValues: number[];
  status: string | null;
  stage: string | null;
  // Set when the run's state comes from the collector and its Hugging Face
  // copy, which every section here reads, has fallen behind.
  huggingFaceCopyNote: ReactNode;
  buildManifest: Record<string, unknown> | null;
  artifacts: Record<string, { path?: string; staging_path?: string }>;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  zone: ViewerZone | null;
  className?: string;
}) {
  return (
    <details
      open={open}
      onToggle={(event) => onOpenChange(event.currentTarget.open)}
      className={`group overflow-hidden rounded-lg border border-border/80 bg-card shadow-[var(--elev-1)] ${className}`}
    >
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 rounded-lg bg-muted/20 px-5 py-3 [&::-webkit-details-marker]:hidden">
        <div className="min-w-0">
          <div className="text-sm font-semibold leading-tight text-foreground">Run internals</div>
          <div className="mt-1 max-w-2xl text-xs leading-snug text-muted-foreground">
            Optimizer progress, stage timeline with logged numbers, build manifest (versions,
            hashes, validation results), and uploaded artifacts.
          </div>
          {huggingFaceCopyNote ? (
            <div className="mt-1 max-w-2xl text-xs leading-snug tone-warn">
              {huggingFaceCopyNote}
            </div>
          ) : null}
        </div>
        <span className="shrink-0 text-xs text-muted-foreground transition-transform group-open:rotate-180">
          ▾
        </span>
      </summary>
      <div className="flex flex-col gap-5 border-t border-border p-4">
        <SectionCard
          title="Calibration progress"
          description="Loss points emitted by the Microcosm calibrator while the staging build runs."
        >
          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_220px]">
            <LossSparkline values={lossValues} />
            <div className="grid gap-2 text-sm">
              <div>
                <div className="text-xs uppercase tracking-wider text-muted-foreground">
                  Latest loss
                </div>
                <div className="font-mono">{fmt(lossValues.at(-1), { digits: 4 })}</div>
              </div>
              <div>
                <div className="text-xs uppercase tracking-wider text-muted-foreground">
                  Best loss
                </div>
                <div className="font-mono">
                  {lossValues.length ? fmt(Math.min(...lossValues), { digits: 4 }) : "—"}
                </div>
              </div>
              <div>
                <div className="text-xs uppercase tracking-wider text-muted-foreground">Stage</div>
                <StatusPill tone={statusTone(status)}>
                  {stage || formatStagingStatus(status)}
                </StatusPill>
              </div>
            </div>
          </div>
        </SectionCard>

        {runData.calibration ? (
          <SectionCard
            title="Candidate calibration"
            description={
              calibrationOrigin(runData.calibration) === "staged_bundle"
                ? "Final calibration diagnostics read from the dataset bundle this run staged in the release repository (staged/<run id>/, at the commit its receipt records). This is an unreleased candidate, not a published release."
                : "Final calibration diagnostics uploaded by this staging run."
            }
            actions={<CalibrationOriginPill origin={calibrationOrigin(runData.calibration)} />}
          >
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <KpiCard
                label="Targets"
                value={fmt(runData.calibration.total_targets, { digits: 0 })}
                hint={`${fmt(runData.calibration.included_target_count, { digits: 0 })} included`}
              />
              <KpiCard
                label="Within 10%"
                value={fmt(runData.calibration.fraction_within_10pct, {
                  pct: true,
                  digits: 0,
                })}
                hint={`${fmt(runData.calibration.within_tolerance_count, { digits: 0 })} in tolerance`}
              />
              <KpiCard
                label={
                  runData.calibration.loss_kind === "normalized_target_loss"
                    ? "Weighted target error"
                    : "Raw optimizer loss"
                }
                value={fmtLoss(runData.calibration.final_loss, runData.calibration.loss_kind)}
                hint={`initial ${fmtLoss(
                  runData.calibration.initial_loss,
                  runData.calibration.loss_kind,
                )}`}
              />
              <KpiCard
                label="Non-zero records"
                value={fmt(runData.calibration.n_nonzero, { digits: 0 })}
                hint={`${fmt(runData.calibration.n_records, { digits: 0 })} records`}
              />
            </div>
          </SectionCard>
        ) : (
          <SectionCard
            title="Candidate calibration"
            description="This appears once the run uploads calibration_diagnostics.json."
          >
            <EmptyState title="Calibration diagnostics not uploaded yet." variant="compact" />
          </SectionCard>
        )}

        <SectionCard
          title="Stage timeline"
          description="Every stage the build reported, with how long it ran and the numbers it logged. A run that stops mid-list without a failed event ended without reporting a failure; the last row shows where."
          padded={false}
        >
          {(runData.events ?? []).length ? (
            <div className="max-h-96 overflow-y-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-border text-[11px] uppercase tracking-wider text-muted-foreground">
                    <th className="px-3 py-2 font-semibold">Stage</th>
                    <th className="px-3 py-2 font-semibold">Started</th>
                    <th className="px-3 py-2 text-right font-semibold">Duration</th>
                    <th className="px-3 py-2 font-semibold">Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {(runData.events ?? []).map((event, index, all) => {
                    const time = typeof event.time === "string" ? event.time : null;
                    const next = all[index + 1];
                    const nextTime = next && typeof next.time === "string" ? next.time : null;
                    const duration =
                      time && nextTime
                        ? new Date(nextTime).valueOf() - new Date(time).valueOf()
                        : null;
                    const chips = detailChips(event.details);
                    const failed = event.status === "failed";
                    const blocked = event.status === "blocked";
                    return (
                      <tr
                        key={index}
                        className={`border-b border-border/60 last:border-b-0 ${
                          failed ? "row-neg" : ""
                        }`}
                      >
                        <td className="whitespace-nowrap px-3 py-1.5">
                          <span className={failed ? "font-medium tone-neg" : ""}>
                            {String(event.stage ?? "—")}
                          </span>
                          {failed && <StatusPill tone="danger">failed</StatusPill>}
                          {blocked && <StatusPill tone="warning">blocked</StatusPill>}
                        </td>
                        <td className="whitespace-nowrap px-3 py-1.5 text-xs text-muted-foreground">
                          <StageEventTime time={time} zone={zone} />
                        </td>
                        <td className="whitespace-nowrap px-3 py-1.5 text-right font-mono text-xs tabular-nums text-muted-foreground">
                          {index === all.length - 1 && event.stage !== "complete" && !failed && !blocked
                            ? status === "running" || status == null
                              ? "…"
                              : "⚠ last event"
                            : durationLabel(duration)}
                        </td>
                        <td className="px-3 py-1.5">
                          <div className="text-xs text-muted-foreground">
                            {String(event.message ?? "—")}
                          </div>
                          {chips.length > 0 && (
                            <div className="mt-0.5 flex flex-wrap gap-1">
                              {chips.map(([key, value]) => (
                                <span
                                  key={key}
                                  className="rounded border border-border bg-muted/40 px-1.5 py-0.5 font-mono text-[10px] text-foreground/80"
                                >
                                  {key}={value}
                                </span>
                              ))}
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState title="No stage events yet." variant="compact" />
          )}
        </SectionCard>

        {buildManifest && (
          <SectionCard
            title="Build manifest"
            description="The code commit, package versions, artifact hashes, and validation results that produced this candidate."
          >
            <div className="flex flex-col gap-4">
              {(() => {
                const code = (buildManifest.code ?? {}) as Record<string, unknown>;
                const runtime = (buildManifest.runtime ?? {}) as Record<string, unknown>;
                const gates = (buildManifest.gates ?? {}) as Record<string, unknown>;
                const dataset = (buildManifest.dataset ?? {}) as Record<string, unknown>;
                return (
                  <>
                    <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-xs sm:grid-cols-3 lg:grid-cols-4">
                      <div className="flex justify-between gap-2 border-b border-border/40 py-1">
                        <span className="text-muted-foreground">Commit</span>
                        <a
                          href={`https://github.com/PolicyEngine/microcosm/commit/${String(code.git_commit ?? "")}`}
                          target="_blank"
                          rel="noreferrer"
                          className="font-mono text-primary hover:underline"
                        >
                          {String(code.git_commit ?? "—").slice(0, 7)}
                          {code.git_dirty ? " (dirty)" : ""}
                        </a>
                      </div>
                      {Object.entries(runtime)
                        .filter(([key]) =>
                          ["python", "policyengine-us", "policyengine-core", "torch"].includes(
                            key,
                          ),
                        )
                        .map(([key, value]) => (
                          <div
                            key={key}
                            className="flex justify-between gap-2 border-b border-border/40 py-1"
                          >
                            <span className="text-muted-foreground">{key}</span>
                            <span className="font-mono text-foreground">{String(value)}</span>
                          </div>
                        ))}
                      <div className="flex justify-between gap-2 border-b border-border/40 py-1">
                        <span className="text-muted-foreground">Dataset sha256</span>
                        <span className="font-mono text-foreground">
                          {String(dataset.sha256 ?? "—").slice(0, 12)}…
                        </span>
                      </div>
                    </div>
                    {Object.keys(gates).length > 0 && (
                      <div>
                        <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                          Validation results
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {Object.entries(gates).map(([name, result]) => {
                            const validation = (result ?? {}) as Record<string, unknown>;
                            const passed = validation.passed === true;
                            const failures = Array.isArray(validation.failures)
                              ? validation.failures
                              : [];
                            return (
                              <div
                                key={name}
                                className={`rounded-md border px-2 py-1 text-xs ${
                                  passed ? "pill-pos" : "pill-neg"
                                }`}
                              >
                                <span className="font-medium">{name}</span>{" "}
                                {passed ? "passed" : "failed"}
                                {failures.length > 0 && (
                                  <span className="ml-1 font-mono text-[10px]">
                                    {failures.map((failure) => String(failure)).join("; ")}
                                  </span>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </>
                );
              })()}
            </div>
          </SectionCard>
        )}

        {Object.keys(artifacts).length > 0 && (
          <SectionCard
            title="Uploaded artifacts"
            description="Files this run has published to the staging repository so far."
            padded={false}
          >
            <table className="w-full text-left text-sm">
              <tbody>
                {Object.entries(artifacts).map(([name, metadata]) => (
                  <tr key={name} className="border-b border-border/60 last:border-b-0">
                    <td className="px-3 py-1.5 font-medium">{name}</td>
                    <td className="px-3 py-1.5 text-xs text-muted-foreground">
                      {metadata.staging_path ? (
                        <a
                          href={`https://huggingface.co/datasets/${runData.source_repo}/blob/${runData.revision ?? "main"}/${metadata.staging_path}`}
                          target="_blank"
                          rel="noreferrer"
                          className="underline decoration-dotted underline-offset-2 hover:text-primary"
                        >
                          {metadata.staging_path}
                        </a>
                      ) : (
                        (metadata.path ?? "—")
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </SectionCard>
        )}
      </div>
    </details>
  );
}

// Unweighted common-target statistics are computed on the same targets because
// rates over different target sets are not directly comparable.
interface SideStats {
  n: number;
  within10: number;
  median: number | null;
}

const VALIDATION_METHOD_HELP = {
  targetWithin10:
    "Measures the share of targets present in both releases whose absolute relative error is at most 10% of the benchmark value; higher is better. This metric is restricted to shared targets to ensure direct comparability.",
  targetMedianAbsoluteError:
    "Calculates the median absolute relative error across targets present in both releases. Lower is better.",
  weightedTargetError:
    "Calculates the importance-weighted mean of each release's scaled target errors after applying its target-loss cap. This is the same aggregate used by the Calibration map and the reported Target error change comparison; lower is better.",
  reformMeanAbsoluteError:
    "Calculates the mean absolute relative error between the candidate's estimated reform effects and the external benchmarks for out-of-sample reforms. Out-of-sample means that the reform includes values that are not used as calibration targets; lower is better.",
  reformWithin10:
    "Measures the share of scored out-of-sample reforms whose estimated effect is within 10% of the external benchmark. Out-of-sample means that the reform includes values that are not used as calibration targets; higher is better.",
  targetCoverage:
    "Counts the complete set of calibration targets available in each release, including targets that are not shared. The verdict reports how many targets the candidate adds and removes relative to the release it is compared with.",
} as const;

function sideStats(errors: number[]): SideStats {
  if (!errors.length) return { n: 0, within10: 0, median: null };
  const sorted = [...errors].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return {
    n: errors.length,
    within10: errors.filter((e) => e <= 0.1).length,
    median: sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2,
  };
}

// One row of the validation scorecard: a metric on both sides plus a verdict.
function ScoreRow({
  label,
  about,
  currentRelease,
  candidate,
  higherBetter,
  render = pct,
}: {
  label: string;
  about: string;
  currentRelease: number | null;
  candidate: number | null;
  higherBetter: boolean;
  render?: (v: number | null | undefined) => string;
}) {
  const better =
    currentRelease != null && candidate != null
      ? higherBetter
        ? candidate > currentRelease + 1e-6
        : candidate < currentRelease - 1e-6
      : null;
  const worse =
    currentRelease != null && candidate != null
      ? higherBetter
        ? candidate < currentRelease - 1e-6
        : candidate > currentRelease + 1e-6
      : null;
  return (
    <tr className="col-span-full grid grid-cols-subgrid border-b border-border/60 last:border-b-0">
      <td className="whitespace-nowrap py-1.5 font-medium">{label}</td>
      <td className="whitespace-nowrap py-1.5 text-right tabular-nums text-muted-foreground">
        {render(currentRelease)}
      </td>
      <td className="whitespace-nowrap py-1.5 text-right font-medium tabular-nums">
        {render(candidate)}
      </td>
      <td
        className={`whitespace-nowrap py-1.5 text-right text-xs font-semibold ${
          better ? "tone-pos" : worse ? "tone-neg" : "text-muted-foreground"
        }`}
      >
        {better ? "candidate better" : worse ? "candidate worse" : currentRelease == null || candidate == null ? "—" : "tie"}
      </td>
      <td className="whitespace-nowrap py-1.5 text-center">
        <HelpHint
          label={<span className="sr-only">About {label}</span>}
          tooltip={about}
          interaction="click"
          underline={false}
        />
      </td>
    </tr>
  );
}

export function MicrocosmStagingView({
  localRunsEnabled,
}: {
  // Whether the server names a local runs folder for the build monitor.
  localRunsEnabled: boolean;
}) {
  const { country } = useCountry();
  const searchParams = useSearchParams();
  const [tab, setTab] = useState<StagingTab>(() => parseStagingTab(searchParams.get("view")));
  // The run selected on either tab, so switching tabs keeps the same run. A
  // link names it in the `run` query parameter, and choosing a run writes it
  // there with the country, so the page's URL opens the same run. It is read
  // from the URL on every render, so Back and Forward follow it, and a run of
  // another country is ignored.
  const runId = stagingRunForCountry(searchParams, country);
  const chooseRun = useCallback(
    (next: string) => {
      window.history.replaceState(null, "", withStagingRun(window.location.href, next, country));
    },
    [country],
  );

  const changeTab = useCallback((next: StagingTab) => {
    setTab(next);
    const url = new URL(window.location.href);
    if (next === "candidate") url.searchParams.delete("view");
    else url.searchParams.set("view", next);
    window.history.replaceState(null, "", url);
  }, []);

  if (!hasCapability(country, "staging")) {
    return (
      <div className="flex flex-col gap-5">
        <PageHeader eyebrow="Microcosm · staging" title="Staging candidates" />
        <EmptyState
          title="Staging unavailable"
          description={`${countryRegistration(country).label} has no staging repository.`}
        />
      </div>
    );
  }

  const tabs = <StagingPageTabs value={tab} onChange={changeTab} />;
  return tab === "progress" ? (
    <BuildMonitorView
      tabs={tabs}
      preferredRunId={runId || undefined}
      onRunChange={chooseRun}
      localRunsEnabled={localRunsEnabled}
    />
  ) : (
    <MicrocosmStagingRunsView tabs={tabs} preferredRunId={runId || undefined} onRunChange={chooseRun} />
  );
}

function MicrocosmStagingRunsView({
  tabs,
  preferredRunId,
  onRunChange,
}: {
  tabs?: ReactNode;
  preferredRunId?: string;
  onRunChange?: (runId: string) => void;
}) {
  const { data: runsData, isLoading: runsLoading, error: runsError } = useMicrocosmStagingRuns();
  const runs = useMemo(() => runsData?.runs ?? [], [runsData]);
  // The runs, each with its staged build, and the staged builds without a run.
  const entries = useMemo(
    () => stagingCandidateEntries(runs, runsData?.staged_bundles ?? []),
    [runs, runsData],
  );
  const [selectedRun, setSelectedRun] = useState("");
  const zone = useViewerZone();
  const [runInternalsOpen, setRunInternalsOpen] = useState(false);
  const [pageIntroHeight, setPageIntroHeight] = useState(0);

  const resetRunVisualState = useCallback((runId: string) => {
    setRunInternalsOpen(false);
    setSelectedRun(runId);
  }, []);

  const selectRun = useCallback(
    (runId: string) => {
      resetRunVisualState(runId);
      onRunChange?.(runId);
    },
    [onRunChange, resetRunVisualState],
  );

  // Whenever the list or the page's run changes, apply one rule: the run a
  // link names, or the one carried over from the Build progress tab, when it
  // is a staging candidate; else the run shown while the list holds it; else
  // the newest. The notice comes from the same answer, so the two agree after
  // every refresh. A choice made here has already written the page's run.
  const candidateRunIds = useMemo(() => entries.map((entry) => entry.run_id), [entries]);
  const candidateRunIdsKey = candidateRunIds.join("\n");
  const candidateSelection = candidateRunSelection(candidateRunIds, selectedRun, preferredRunId);
  // The page's run the last time the rule ran, so a change of it (a link
  // that removes or replaces the run) is told apart from a list refresh.
  const lastPreferredRunId = useRef(preferredRunId);
  useEffect(() => {
    const pageRunChanged = lastPreferredRunId.current !== preferredRunId;
    lastPreferredRunId.current = preferredRunId;
    const { runId } = candidateRunSelection(candidateRunIds, selectedRun, preferredRunId, pageRunChanged);
    if (runId && runId !== selectedRun) resetRunVisualState(runId);
  }, [candidateRunIdsKey, preferredRunId]);
  // The named run is not a staging candidate in this repository.
  const preferredRunMissing = candidateRunIds.length > 0 && candidateSelection.missing;

  const { data: runData, isLoading: runLoading, error: runError } =
    useMicrocosmStagingRun(selectedRun);
  const {
    data: compareData,
    isLoading: compareLoading,
    error: compareError,
  } = useMicrocosmStagingCompare(
    runData?.has_calibration ? selectedRun : undefined,
    "latest",
  );
  // A local-area candidate is compared with the local-area release, not the
  // current (national) release; the page names which.
  const comparisonBaseline = stagingComparisonBaseline(compareData?.comparison_release);
  // Fit stats on the targets both sides share — the honest better-or-worse basis.
  const commonStats = useMemo(() => {
    const rows = compareData?.rows ?? [];
    const a: number[] = [];
    const b: number[] = [];
    for (const row of rows) {
      const ae = row.a_relative_error;
      const be = row.b_relative_error;
      if (ae == null || be == null) continue;
      // Drop tiny-denominator artifacts, same convention as the highlights.
      if (Math.abs(ae) > 10 || Math.abs(be) > 10) continue;
      a.push(Math.abs(ae));
      b.push(Math.abs(be));
    }
    return { a: sideStats(a), b: sideStats(b) };
  }, [compareData]);
  const medianAbsoluteErrorDigits = differingPercentDigits(
    commonStats.a.median,
    commonStats.b.median,
  );
  const weightedTargetErrorChange =
    compareData?.a.weighted_target_error != null &&
    compareData.b.weighted_target_error != null
      ? compareData.b.weighted_target_error - compareData.a.weighted_target_error
      : null;
  const calibrationEvents = runData?.calibration_progress?.events ?? [];
  const lossValues = useMemo(
    () =>
      calibrationEvents
        .map((event) => (typeof event.loss === "number" ? event.loss : null))
        .filter((value): value is number => value != null),
    [calibrationEvents],
  );
  const progress = runData?.progress ?? {};
  // The collector's state when it has a record of the run, else the Hugging
  // Face copy's, derived on the server with the Build progress tab's rule.
  const candidateState = runData?.state ?? null;
  const status = candidateState?.status ?? null;
  const stage = candidateState?.stage ?? null;
  // Run internals read the Hugging Face copy; say so when it has fallen behind.
  const internalsCopyNote = candidateState && runData && runInternalsReadTheCopy(runData) ? (
    <HuggingFaceCopyNote state={candidateState} progress={progress} zone={zone} />
  ) : null;
  // The selected run's own note: the collector may have answered for it even
  // when the run list's request failed, or the other way round.
  const collectorNote = runData?.collector_note ?? null;
  const candidateReleaseId = runData?.candidate_release_id ?? selectedRun;
  // A staged build without a run has no run internals to show.
  const stagedBuildAlone = runData ? isStagedBuildWithoutRun(runData) : false;
  const buildManifest = (runData?.build_manifest ?? null) as Record<string, unknown> | null;
  const artifacts = ((runData?.run_manifest as Record<string, unknown> | null)?.artifacts ??
    {}) as Record<string, { path?: string; staging_path?: string }>;
  const hasCandidateValidation = Boolean(compareData?.summary || runData?.reform_validation);
  const targetComparisonPending = Boolean(
    runData?.has_calibration && compareLoading && !compareData,
  );
  const candidateValidationPending = targetComparisonPending && !hasCandidateValidation;
  const showsCandidateValidation = hasCandidateValidation || candidateValidationPending;
  const runSelectPlaceholder = runsLoading
    ? "Loading runs…"
    : runsError || runsData?.available === false
      ? "Runs unavailable"
      : "No staging runs";

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Microcosm · staging"
        title="Staging candidates"
        status={tabs}
        actions={
          <RunSelect
            entries={entries}
            selected={selectedRun}
            placeholder={runSelectPlaceholder}
            zone={zone}
            onSelect={selectRun}
          />
        }
        onHeightChange={setPageIntroHeight}
      />

      <div className="flex flex-col gap-5">
        {preferredRunMissing && (
          <div role="status" className="rounded-md border px-3 py-2 text-sm pill-warn">
            Run {preferredRunId} is not a staging candidate in this repository, so another candidate is shown.
            The Build progress tab may still have it.
          </div>
        )}
        {runsLoading && !entries.length ? (
            <LoadingBlock label="Loading staging runs…" />
          ) : runsError ? (
            <EmptyState
              title="Staging runs unavailable"
              description={runsError instanceof Error ? runsError.message : "Unknown error."}
            />
          ) : runsData && runsData.available === false ? (
            <EmptyState
              title="Staging repository not reachable"
              description={runsData.detail || "The staging repository could not be read."}
            />
          ) : !entries.length ? (
            <EmptyState title="No staging runs found" />
          ) : !selectedRun ? (
            <div>
              <EmptyState title="Select a staging run." />
            </div>
          ) : runLoading ? (
            <div>
              <LoadingBlock label="Loading staging run…" />
            </div>
          ) : runError || !runData ? (
            <div>
              <EmptyState
                title="Staging run unavailable"
                description={runError instanceof Error ? runError.message : "Unknown error."}
              />
            </div>
          ) : (
            <>
              {runData.has_calibration && (
                <CalibrationExplorerDataPrefetch stagingRunId={selectedRun} />
              )}
              <div className="flex min-w-0 flex-col gap-5">
              <CandidateOverview
                candidateReleaseId={candidateReleaseId}
                state={candidateState}
                progress={progress}
                calibration={runData.calibration ?? null}
                collectorNote={collectorNote}
                zone={zone}
                stagedBundle={runData.staged_bundle ?? null}
              />

              {candidateValidationPending && (
                <SectionCard
                  title="Candidate validation"
                >
                  <LoadingBlock
                    label="Comparing the candidate with its comparison release (loads both calibration packages)…"
                    height="h-24"
                  />
                </SectionCard>
              )}

              {hasCandidateValidation && (
                <SectionCard
                  title="Candidate validation"
                  description={comparisonBaseline.note ?? undefined}
                  padded={false}
                >
                  <div className="overflow-x-auto px-5">
                    <table className="grid w-full grid-cols-[max-content_max-content_max-content_max-content_max-content] justify-between gap-x-2 text-left text-xs">
                    <thead className="col-span-full grid grid-cols-subgrid">
                      <tr className="col-span-full grid grid-cols-subgrid border-b border-border text-[10px] uppercase tracking-wider text-muted-foreground">
                        <th className="whitespace-nowrap py-2 font-semibold">Validation point</th>
                        <th className="whitespace-nowrap py-2 text-right font-semibold">{comparisonBaseline.releaseLabel}</th>
                        <th className="whitespace-nowrap py-2 text-right font-semibold">Candidate</th>
                        <th className="whitespace-nowrap py-2 text-right font-semibold">Verdict</th>
                        <th className="whitespace-nowrap py-2 text-center font-semibold">About</th>
                      </tr>
                    </thead>
                    <tbody className="col-span-full grid grid-cols-subgrid">
                      {targetComparisonPending && (
                        <tr className="col-span-full grid grid-cols-subgrid border-b border-border/60">
                          <td
                            colSpan={5}
                            className="col-span-full py-3 text-muted-foreground"
                          >
                            Loading target comparison…
                          </td>
                        </tr>
                      )}
                      {compareData?.summary && (
                        <>
                          <ScoreRow
                            label="Targets within 10% of benchmark (shared)"
                            about={VALIDATION_METHOD_HELP.targetWithin10}
                            currentRelease={commonStats.a.n ? commonStats.a.within10 / commonStats.a.n : null}
                            candidate={commonStats.b.n ? commonStats.b.within10 / commonStats.b.n : null}
                            higherBetter
                          />
                          <ScoreRow
                            label="Target median absolute error (shared)"
                            about={VALIDATION_METHOD_HELP.targetMedianAbsoluteError}
                            currentRelease={commonStats.a.median}
                            candidate={commonStats.b.median}
                            higherBetter={false}
                            render={(value) => fmt(value, {
                              pct: true,
                              digits: medianAbsoluteErrorDigits,
                            })}
                          />
                          <ScoreRow
                            label="Weighted target error"
                            about={VALIDATION_METHOD_HELP.weightedTargetError}
                            currentRelease={compareData.a.weighted_target_error}
                            candidate={compareData.b.weighted_target_error}
                            higherBetter={false}
                            render={formatWeightedTargetError}
                          />
                        </>
                      )}
                      {runData.reform_validation && (
                        <>
                          <ScoreRow
                            label="Reform out-of-sample mean absolute error"
                            about={VALIDATION_METHOD_HELP.reformMeanAbsoluteError}
                            currentRelease={null}
                            candidate={
                              runData.reform_validation.summary
                                ?.out_of_sample_mean_abs_relative_error ?? null
                            }
                            higherBetter={false}
                          />
                          <ScoreRow
                            label="Reform out-of-sample within 10% of benchmark"
                            about={VALIDATION_METHOD_HELP.reformWithin10}
                            currentRelease={null}
                            candidate={
                              (runData.reform_validation.summary?.n_out_of_sample_scored ?? 0) > 0
                                ? (runData.reform_validation.summary?.out_of_sample_within_10pct ??
                                    0) /
                                  (runData.reform_validation.summary?.n_out_of_sample_scored ?? 1)
                                : null
                            }
                            higherBetter
                          />
                        </>
                      )}
                      {compareData?.summary && (
                        <tr className="col-span-full grid grid-cols-subgrid border-b border-border/60 last:border-b-0">
                          <td className="whitespace-nowrap py-1.5 font-medium">Coverage target surface</td>
                          <td className="whitespace-nowrap py-1.5 text-right tabular-nums text-muted-foreground">
                            {fmt(compareData.a.total_targets, { digits: 0 })}
                          </td>
                          <td className="whitespace-nowrap py-1.5 text-right font-medium tabular-nums">
                            {fmt(compareData.b.total_targets, { digits: 0 })}
                          </td>
                          <td className="whitespace-nowrap py-1.5 text-right text-xs text-muted-foreground">
                            +{fmt(compareData.summary.added, { digits: 0 })} new / -
                            {fmt(compareData.summary.removed, { digits: 0 })} dropped
                          </td>
                          <td className="whitespace-nowrap py-1.5 text-center">
                            <HelpHint
                              label={<span className="sr-only">About Coverage target surface</span>}
                              tooltip={VALIDATION_METHOD_HELP.targetCoverage}
                              interaction="click"
                              underline={false}
                            />
                          </td>
                        </tr>
                      )}
                    </tbody>
                    </table>
                  </div>
                  {compareData?.summary && (
                    <div className="border-t border-border/60 px-5 py-2 text-xs text-muted-foreground">
                      <div>
                        <span className="tone-pos">
                          {fmt(compareData.summary.improved, { digits: 0 })} targets improved
                        </span>
                        {" · "}
                        <span className="tone-neg">
                          {fmt(compareData.summary.regressed, { digits: 0 })} regressed
                        </span>
                      </div>
                    </div>
                  )}
                </SectionCard>
              )}

              {!showsCandidateValidation && !stagedBuildAlone && (
                <RunInternalsPanel
                  runData={runData}
                  lossValues={lossValues}
                  status={status}
                  stage={stage}
                  huggingFaceCopyNote={internalsCopyNote}
                  buildManifest={buildManifest}
                  artifacts={artifacts}
                  open={runInternalsOpen}
                  onOpenChange={setRunInternalsOpen}
                  zone={zone}
                />
              )}
              </div>

              <div className="contents">
                {runData.has_calibration && (
                  <StagingCalibrationMapPanel
                    key={`calibration-map-panel:${selectedRun}`}
                    runId={selectedRun}
                    comparisonReleaseId={
                      compareData?.summary ? compareData.a.release_id : undefined
                    }
                    comparisonRelease={compareData?.comparison_release}
                    comparisonRows={compareData?.rows}
                    weightedTargetErrorChange={weightedTargetErrorChange}
                    pageIntroHeight={pageIntroHeight}
                    comparisonLoading={compareLoading}
                    comparisonError={compareError}
                    comparisonDetail={compareData?.detail}
                  />
                )}

              {showsCandidateValidation && !stagedBuildAlone && (
                <RunInternalsPanel
                  runData={runData}
                  lossValues={lossValues}
                  status={status}
                  stage={stage}
                  huggingFaceCopyNote={internalsCopyNote}
                  buildManifest={buildManifest}
                  artifacts={artifacts}
                  open={runInternalsOpen}
                  onOpenChange={setRunInternalsOpen}
                  zone={zone}
                />
              )}
              </div>
            </>
          )}
      </div>
    </div>
  );
}
