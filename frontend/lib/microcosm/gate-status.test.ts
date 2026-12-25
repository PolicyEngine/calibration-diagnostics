import { expect, test } from "bun:test";

import { gateStatusIsClear, recordedGateOutcome } from "@/lib/microcosm/gate-status";

test("a status is clear when its gate refused nothing", () => {
  for (const status of ["pass", "passed", "ok", "skipped", "not_applicable"]) {
    expect(gateStatusIsClear(status)).toBe(true);
  }
  for (const status of ["fail", "failed", "blocked", "not_evaluated", "Passed", ""]) {
    expect(gateStatusIsClear(status)).toBe(false);
  }
});

test("a gate's outcome comes from its status, or from passed when it has no status", () => {
  for (const [gate, passed, label] of [
    [{ status: "passed" }, true, "passed"],
    [{ status: "ok" }, true, "ok"],
    [{ status: "failed" }, false, "failed"],
    [{ status: "blocked" }, false, "blocked"],
    [{ passed: true }, true, "passed"],
    [{ passed: false }, false, "failed"],
    [{ status: null, passed: true }, true, "passed"],
    [{ status: "passed", passed: true }, true, "passed"],
    [{ status: "failed", passed: false }, false, "failed"],
  ] as const) {
    expect(recordedGateOutcome(gate)).toEqual({ passed, label });
  }
});

test("a gate with no pass or failure to report has no outcome", () => {
  for (const [gate, label] of [
    [{}, "no outcome recorded"],
    [null, "no outcome recorded"],
    [3, "no outcome recorded"],
    [{ status: " ", passed: "yes" }, "no outcome recorded"],
    [{ status: "not_applicable" }, "not applicable"],
    [{ status: "not_evaluated" }, "not evaluated"],
    [{ status: "not_evaluated", passed: false }, "status not evaluated, passed false"],
    [{ status: "passed", passed: false }, "status passed, passed false"],
    [{ status: "failed", passed: true }, "status failed, passed true"],
  ] as const) {
    expect(recordedGateOutcome(gate)).toEqual({ passed: null, label });
  }
});
