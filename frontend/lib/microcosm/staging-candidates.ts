// The Candidate tab's entries: the staging runs, each with the staged build
// of the same ID when there is one, and the staged builds that have no run.
// A staged build is a finished build's files under `staged/<run ID>/` in a
// staging repository, which the collector's staging index records with its
// staged manifest and verification report. Nothing here reads the store, so
// the page uses it too.
import type { StagingRunSummary } from "@policyengine/calibration-tree/staging-artifact";
import type { VerificationGroupMode } from "@policyengine/calibration-tree/staging-run-files";

/** A staged build as the run list gives it, from the collector's summary. */
export interface StagedBundleListEntry {
  run_id: string;
  /** The date of the bundle folder's last commit. */
  staged_at: string;
  /** When the bundle may be deleted, as its staged manifest records it. */
  expires_at: string | null;
  /** Null for a staged build without a usable report. */
  verdict: "passed" | "failed" | null;
  release_candidate: boolean | null;
  release: string | null;
  build: string | null;
  /** The Candidate list has a run of the same ID. */
  has_run: boolean;
  /** Why the collector couldn't read the bundle's files as its summary needs. */
  problem: string | null;
}

/** Two lists of check names, one per group of a verification report. */
export interface VerificationGroupChecks {
  build: string[];
  promotion: string[];
}

/** A staged build as one run's answer gives it: its summary and its report's groups. */
export interface StagedBundleDetail extends StagedBundleListEntry {
  modes: { build: VerificationGroupMode; promotion: VerificationGroupMode } | null;
  /** The failed checks of each group. */
  blocking: VerificationGroupChecks | null;
  /** The checks each group waived, from the stored copy of the report. */
  waived: VerificationGroupChecks | null;
  verified_at: string | null;
  /** Why the stored copy of the report couldn't be read. */
  report_problem: string | null;
}

export interface StagingCandidateEntry<Run extends CandidateRun> {
  run_id: string;
  run: Run | null;
  staged_bundle: StagedBundleListEntry | null;
}

type CandidateRun = Pick<StagingRunSummary, "run_id" | "updated_at" | "started_at">;

function timeOf(value: string | null | undefined): number {
  const time = value == null ? Number.NaN : Date.parse(value);
  return Number.isNaN(time) ? Number.NEGATIVE_INFINITY : time;
}

/**
 * Staged builds newest first, by staged time, then by run ID; a time that
 * doesn't parse sorts last, so the order is the same wherever it is used.
 */
export function newestStagedFirst(
  left: Pick<StagedBundleListEntry, "run_id" | "staged_at">,
  right: Pick<StagedBundleListEntry, "run_id" | "staged_at">,
): number {
  const leftTime = timeOf(left.staged_at);
  const rightTime = timeOf(right.staged_at);
  if (leftTime !== rightTime) return leftTime < rightTime ? 1 : -1;
  return right.run_id.localeCompare(left.run_id);
}

/**
 * The Candidate tab's entries, newest first: each run, in the order the run
 * list gives it, with the staged build of the same ID; and each staged build
 * without a run, placed among them by its staged time, a run by its last
 * update (else its start). A run and a staged build of the same time keep
 * the run first.
 */
export function stagingCandidateEntries<Run extends CandidateRun>(
  runs: readonly Run[],
  stagedBundles: readonly StagedBundleListEntry[] = [],
): StagingCandidateEntry<Run>[] {
  const runIds = new Set(runs.map((run) => run.run_id));
  const stagedById = new Map(stagedBundles.map((bundle) => [bundle.run_id, bundle]));
  const alone = stagedBundles
    .filter((bundle) => !runIds.has(bundle.run_id))
    .sort(newestStagedFirst);
  const entries: StagingCandidateEntry<Run>[] = [];
  let next = 0;
  for (const run of runs) {
    const runTime = timeOf(run.updated_at ?? run.started_at);
    while (next < alone.length && timeOf(alone[next].staged_at) > runTime) {
      entries.push({ run_id: alone[next].run_id, run: null, staged_bundle: alone[next] });
      next += 1;
    }
    entries.push({ run_id: run.run_id, run, staged_bundle: stagedById.get(run.run_id) ?? null });
  }
  for (const bundle of alone.slice(next)) {
    entries.push({ run_id: bundle.run_id, run: null, staged_bundle: bundle });
  }
  return entries;
}
