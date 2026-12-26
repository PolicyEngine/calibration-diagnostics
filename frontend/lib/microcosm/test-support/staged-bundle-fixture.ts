// Test support: a staged build's two copied files as Microcosm writes them,
// the staged manifest of a bundle under `staged/<run ID>/` and the
// verification report it lists (Microcosm's `VerificationReportV1`, with
// each group's `waived` list).
import { fakeDocumentSha256 } from "@/lib/microcosm/test-support/fake-collector-store";

/** A US national build's verification report; `changes` replace its fields. */
export function stagedVerificationReport(
  changes: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    kind: "microcosm_verification_report",
    schema_version: 1,
    country: "us",
    verdict: "failed",
    release_candidate: false,
    release: "microcosm-us-2024-national",
    build: "populace-us-2024-b2-20261220T090000Z",
    verified_at: "2026-12-20T09:30:00Z",
    groups: {
      build: {
        mode: "enforce",
        verdict: "failed",
        entries: [],
        blocking: ["target_compilation", "weight_sum"],
        waived: ["state_income_tax_ny"],
      },
      promotion: {
        mode: "report",
        verdict: "passed",
        entries: [],
        blocking: [],
        waived: [],
      },
    },
    ...changes,
  };
}

/**
 * A bundle's staged manifest, listing its report and its calibration
 * diagnostics by SHA-256 when they are given; `changes` replace its fields.
 */
export function stagedManifestFor(
  runId: string,
  {
    report = null,
    diagnosticsSha256 = null,
    expiresAt = "2027-01-19T10:00:00Z",
    changes = {},
  }: {
    report?: Record<string, unknown> | null;
    diagnosticsSha256?: string | null;
    expiresAt?: string | null;
    changes?: Record<string, unknown>;
  } = {},
): Record<string, unknown> {
  return {
    schema_name: "microcosm.staged-dataset.manifest",
    schema_version: 1,
    run_id: runId,
    files: {
      "microcosm_us_2024.h5": { sha256: "5".repeat(64), bytes: 4 },
      ...(diagnosticsSha256
        ? { "calibration_diagnostics.json": { sha256: diagnosticsSha256, bytes: 2 } }
        : {}),
      ...(report
        ? { "verification_report.json": { sha256: fakeDocumentSha256(report), bytes: 2 } }
        : {}),
    },
    telemetry: null,
    expires_at: expiresAt,
    ...changes,
  };
}
