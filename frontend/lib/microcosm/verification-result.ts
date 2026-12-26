// A build's verification result, read from its `verification_report.json`
// (Microcosm's `VerificationReportV1`). The rules are those the collector's
// staged-bundle reader applies to a report (`reportFields` in the
// calibration tree package's `staging-run-files.ts`, which the package does
// not export), and each group's `waived` list and the report's
// `verified_at`, which that reader doesn't read. Isomorphic: the build route
// parses a stored report, and the pages show the result.

export const VERIFICATION_REPORT_KIND = "microcosm_verification_report";
export const VERIFICATION_VERDICTS = ["passed", "failed"] as const;
export const VERIFICATION_GROUP_MODES = ["enforce", "report", "skip"] as const;

export type VerificationVerdict = (typeof VERIFICATION_VERDICTS)[number];
export type VerificationGroupMode = (typeof VERIFICATION_GROUP_MODES)[number];

export interface VerificationGroupResult {
  mode: VerificationGroupMode;
  verdict: VerificationVerdict;
  /** The IDs of the group's entries that block. */
  blocking: string[];
  /** The IDs of the group's entries whose failure a waiver excused. */
  waived: string[];
}

export interface VerificationResult {
  verdict: VerificationVerdict;
  release_candidate: boolean;
  release: string;
  build: string;
  verified_at: string;
  groups: {
    build: VerificationGroupResult;
    promotion: VerificationGroupResult;
  };
}

/** The parsed result, or why the report can't be shown: exactly one is null. */
export type ParsedVerificationResult =
  | { result: VerificationResult; problem: null }
  | { result: null; problem: string };

const REPORT = "verification_report.json";

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value != null && typeof value === "object" && !Array.isArray(value);
}

function isStringList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isVerdict(value: unknown): value is VerificationVerdict {
  return (VERIFICATION_VERDICTS as readonly unknown[]).includes(value);
}

function group(
  groups: Record<string, unknown>,
  name: "build" | "promotion",
): VerificationGroupResult | string {
  const value = groups[name];
  if (!isPlainObject(value)) return `${REPORT}'s groups.${name} is not an object`;
  if (!(VERIFICATION_GROUP_MODES as readonly unknown[]).includes(value.mode)) {
    return `${REPORT}'s groups.${name}.mode is not enforce, report or skip`;
  }
  if (!isVerdict(value.verdict)) {
    return `${REPORT}'s groups.${name}.verdict is neither passed nor failed`;
  }
  if (!isStringList(value.blocking)) {
    return `${REPORT}'s groups.${name}.blocking is not a list of strings`;
  }
  if (!isStringList(value.waived)) {
    return `${REPORT}'s groups.${name}.waived is not a list of strings`;
  }
  return {
    mode: value.mode as VerificationGroupMode,
    verdict: value.verdict,
    blocking: [...value.blocking],
    waived: [...value.waived],
  };
}

/** A report's result, or the first field that breaks the report's rules. */
export function parseVerificationResult(payload: unknown): ParsedVerificationResult {
  const refuse = (problem: string): ParsedVerificationResult => ({ result: null, problem });
  if (!isPlainObject(payload)) return refuse(`${REPORT} is not a JSON object`);
  if (payload.kind !== VERIFICATION_REPORT_KIND) {
    return refuse(`${REPORT}'s kind is not ${VERIFICATION_REPORT_KIND}`);
  }
  if (payload.schema_version !== 1) return refuse(`${REPORT}'s schema_version is not 1`);
  if (!isVerdict(payload.verdict)) return refuse(`${REPORT}'s verdict is neither passed nor failed`);
  if (typeof payload.release_candidate !== "boolean") {
    return refuse(`${REPORT}'s release_candidate is not a boolean`);
  }
  if (typeof payload.release !== "string") return refuse(`${REPORT}'s release is not a string`);
  if (typeof payload.build !== "string") return refuse(`${REPORT}'s build is not a string`);
  if (typeof payload.verified_at !== "string") {
    return refuse(`${REPORT}'s verified_at is not a string`);
  }
  const groups = isPlainObject(payload.groups) ? payload.groups : {};
  const build = group(groups, "build");
  if (typeof build === "string") return refuse(build);
  const promotion = group(groups, "promotion");
  if (typeof promotion === "string") return refuse(promotion);
  return {
    result: {
      verdict: payload.verdict,
      release_candidate: payload.release_candidate,
      release: payload.release,
      build: payload.build,
      verified_at: payload.verified_at,
      groups: { build, promotion },
    },
    problem: null,
  };
}
