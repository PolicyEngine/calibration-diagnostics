"use client";

import { recordedGateOutcome } from "@/lib/microcosm/gate-status";

/** The gates a build manifest records, each with its outcome and any failures. */
export function BuildManifestGates({ gates }: { gates: Record<string, unknown> }) {
  return (
    <div className="flex flex-wrap gap-2">
      {Object.entries(gates).map(([name, gate]) => {
        const { passed, label } = recordedGateOutcome(gate);
        const recorded = ((gate ?? {}) as Record<string, unknown>).failures;
        const failures = Array.isArray(recorded) ? recorded : [];
        const tone = passed == null ? "pill-neutral" : passed ? "pill-pos" : "pill-neg";
        return (
          <div key={name} className={`rounded-md border px-2 py-1 text-xs ${tone}`}>
            <span className="font-medium">{name}</span> {label}
            {failures.length > 0 && (
              <>
                {" "}
                <span className="font-mono text-[10px]">
                  {failures.map((failure) => String(failure)).join("; ")}
                </span>
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}
