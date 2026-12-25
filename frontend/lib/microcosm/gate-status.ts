// The outcome a Microcosm gate records: a `status` string, a `passed`
// boolean, or both. Some entries under a build manifest's `gates` record
// neither, only measurements.

type JsonObject = Record<string, unknown>;

const PASSED_STATUSES = new Set(["pass", "passed", "ok"]);
const FAILED_STATUSES = new Set(["fail", "failed", "blocked"]);
// The gate did not run, so it refused nothing and passed nothing.
const NOT_RUN_STATUSES = new Set(["skipped", "not_applicable"]);

/** Whether a gate with this status refused nothing. */
export function gateStatusIsClear(status: string): boolean {
  return PASSED_STATUSES.has(status) || NOT_RUN_STATUSES.has(status);
}

export interface RecordedGateOutcome {
  // Null when the gate records no outcome, records one that is neither a pass
  // nor a failure, or records a `status` and a `passed` that do not agree.
  passed: boolean | null;
  label: string;
}

/** A gate's outcome as its build manifest records it. */
export function recordedGateOutcome(gate: unknown): RecordedGateOutcome {
  const record = (gate ?? {}) as JsonObject;
  const status = typeof record.status === "string" ? record.status.trim() : "";
  const passed = typeof record.passed === "boolean" ? record.passed : null;
  if (!status) {
    if (passed == null) return { passed: null, label: "no outcome recorded" };
    return { passed, label: passed ? "passed" : "failed" };
  }
  const statusPassed = PASSED_STATUSES.has(status)
    ? true
    : FAILED_STATUSES.has(status)
      ? false
      : null;
  const words = status.replaceAll("_", " ");
  return passed == null || passed === statusPassed
    ? { passed: statusPassed, label: words }
    : { passed: null, label: `status ${words}, passed ${passed}` };
}
