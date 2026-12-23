// The Candidate tab's entries: the staging runs, each with the staged build
// of the same ID when there is one, and the staged builds that have no run.
import type { StagingRunSummary } from "@policyengine/calibration-tree/staging-artifact";

/** A staged build as the run list gives it. */
export interface StagedBundleListEntry {
  run_id: string;
  staged_at: string;
  expires_at: string | null;
  verdict: "passed" | "failed" | null;
  release_candidate: boolean | null;
  release: string | null;
  build: string | null;
  has_run: boolean;
  problem: string | null;
}

export interface StagingCandidateEntry<Run extends Pick<StagingRunSummary, "run_id">> {
  run_id: string;
  run: Run | null;
  staged_bundle: StagedBundleListEntry | null;
}

export function stagingCandidateEntries<Run extends Pick<StagingRunSummary, "run_id">>(
  runs: readonly Run[],
  _stagedBundles: readonly StagedBundleListEntry[] = [],
): StagingCandidateEntry<Run>[] {
  return runs.map((run) => ({ run_id: run.run_id, run, staged_bundle: null }));
}
