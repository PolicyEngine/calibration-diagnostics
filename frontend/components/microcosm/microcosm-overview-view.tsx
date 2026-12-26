"use client";

import { useMemo, useState, type ReactNode } from "react";
import {
  Button,
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@policyengine/ui-kit";

import {
  CalibrationExplorerDataPrefetch,
  CalibrationExplorerMap,
} from "@/components/microcosm/calibration-explorer-map";
import { CalibrationTargetNavigationCards } from "@/components/microcosm/calibration-target-navigation-cards";
import { ArtifactDescriptionBanner } from "@/components/microcosm/artifact-description-banner";
import { WEIGHTED_TARGET_ERROR_HELP } from "@/components/microcosm/calibration-explorer-view";
import {
  selectedReleaseForCountry,
  useCountry,
  type Country,
} from "@/components/layout/country-context";
import { CountryNotConfiguredState } from "@/components/microcosm/country-not-configured";
import { EmptyState } from "@/components/shared/empty-state";
import { fmt, fmtCompact, fmtDecimal } from "@/components/shared/format";
import { LoadingBlock } from "@/components/shared/LoadingBlock";
import { OverviewMetric } from "@/components/shared/overview-metric";
import { PageHeader } from "@/components/shared/page-header";
import { SectionCard } from "@/components/shared/section-card";
import { StatusPill } from "@/components/shared/status-pill";
import { ToolbarSelect } from "@/components/shared/toolbar-select";
import { countryNotConfiguredError, currentBuildNotStoredError } from "@/lib/api/client";
import {
  releaseSelectOptions,
  useMicrocosm,
  useMicrocosmReleases,
  type MicrocosmResponse,
} from "@/lib/api/hooks/use-microcosm";
import { releaseCorrection } from "@/lib/microcosm/release-corrections";
import { microcosmPublicationUrl } from "@/lib/microcosm/source-attribution";
import type {
  VerificationGroupResult,
  VerificationResult,
} from "@/lib/microcosm/verification-result";

function formatPublishedAt(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString("en-US", {
    timeZone: "UTC",
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

// A UTC date and time, to the minute: "Dec 16, 2026, 18:00 UTC".
function formatUtcDateTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${date.toLocaleString("en-US", {
    timeZone: "UTC",
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  })} UTC`;
}

type LossKind = "normalized_target_loss" | "raw_optimizer_objective" | undefined;

function isNormalizedLoss(kind: LossKind): boolean {
  return kind === "normalized_target_loss";
}

export function fmtLoss(value: number | null | undefined, kind: LossKind): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return isNormalizedLoss(kind)
    ? fmt(value, { pct: true, digits: 2 })
    : fmtDecimal(value);
}

function MetricHelpLabel({ label, tooltip }: { label: string; tooltip: string }) {
  return (
    <span className="inline-flex items-center justify-center gap-1">
      <span>{label}</span>
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            aria-label={`About ${label}`}
            className="inline-flex cursor-pointer items-center text-inherit tracking-normal"
          >
            <span
              aria-hidden="true"
              className="inline-flex h-3.5 w-3.5 items-center justify-center rounded-full border border-border bg-card text-[10px] font-normal leading-none text-muted-foreground"
            >
              ?
            </span>
          </button>
        </PopoverTrigger>
        <PopoverContent
          side="top"
          sideOffset={8}
          collisionPadding={12}
          className="z-[100] max-h-[var(--radix-popper-available-height)] w-[min(18rem,calc(100vw-1.5rem))] overflow-y-auto border-border bg-popover p-3 text-left text-xs font-normal normal-case leading-snug tracking-normal text-popover-foreground shadow-lg"
        >
          {tooltip}
        </PopoverContent>
      </Popover>
    </span>
  );
}

export function MicrocosmReleaseHeader({
  release,
  releaseOptions,
  data,
  onReleaseChange,
  onHeightChange,
}: {
  release: string;
  releaseOptions: { value: string; label: string }[];
  data?: MicrocosmResponse;
  onReleaseChange: (value: string) => void;
  onHeightChange?: (height: number) => void;
}) {
  const publicationUrl = data
    ? microcosmPublicationUrl(data.source_repo, data.release_id, data.revision)
    : null;

  return (
    <PageHeader
      eyebrow="Microcosm · calibration fit"
      title="What the data is anchored to"
      status={data ? <VerificationPill data={data} /> : null}
      actions={
        <>
          <ToolbarSelect
            label="Release"
            value={release}
            onChange={onReleaseChange}
            options={releaseOptions}
          />
          {publicationUrl && (
            <Button
              asChild
              variant="outline"
              className="border-primary bg-background text-primary hover:bg-primary/5"
            >
              <a href={publicationUrl} target="_blank" rel="noopener noreferrer">
                View on Hugging Face
              </a>
            </Button>
          )}
        </>
      }
      onHeightChange={onHeightChange}
    />
  );
}

// The page body when the build route answers with an error. A release's
// current build whose tree the collector doesn't hold yet is its own state,
// named by its release and build.
export function MicrocosmReleaseUnavailable({ error }: { error: unknown }) {
  const notStored = currentBuildNotStoredError(error);
  if (notStored) {
    return (
      <EmptyState
        title="No stored calibration tree yet"
        description={`${notStored.release} · ${notStored.build}`}
      />
    );
  }
  return (
    <EmptyState
      title="Microcosm release data unavailable"
      description={error instanceof Error ? error.message : "Unknown error."}
    />
  );
}

// The shown build's verdict, beside the page title.
function VerificationPill({ data }: { data: MicrocosmResponse }) {
  const verdict = data.verification?.verdict;
  if (verdict === "passed") return <StatusPill tone="success">Passed</StatusPill>;
  if (verdict === "failed") return <StatusPill tone="danger">Failed</StatusPill>;
  if (data.verification_problem) {
    return <StatusPill tone="warning">Unreadable report</StatusPill>;
  }
  return <StatusPill tone="neutral">No report</StatusPill>;
}

function verdictLabel(verdict: VerificationResult["verdict"]): string {
  return verdict === "passed" ? "Passed" : "Failed";
}

function groupSummary(group: VerificationGroupResult): string {
  return `${group.mode} · ${group.verdict}`;
}

function checkList(ids: readonly string[]): ReactNode {
  return ids.length ? (
    <span className="break-all font-mono">{ids.join(", ")}</span>
  ) : (
    "None"
  );
}

/**
 * The shown build's verification result and, when the collector holds one,
 * how it last became its release's current build.
 */
export function MicrocosmVerificationCard({ data }: { data: MicrocosmResponse }) {
  const verification = data.verification ?? null;
  const promotion = data.promotion ?? null;
  const rows: { label: string; value: ReactNode }[] = verification
    ? [
        { label: "Verdict", value: verdictLabel(verification.verdict) },
        { label: "Verified", value: formatUtcDateTime(verification.verified_at) },
        { label: "Release candidate", value: verification.release_candidate ? "Yes" : "No" },
        { label: "Build checks", value: groupSummary(verification.groups.build) },
        { label: "Promotion checks", value: groupSummary(verification.groups.promotion) },
        {
          label: "Failed checks",
          value: checkList([
            ...verification.groups.build.blocking,
            ...verification.groups.promotion.blocking,
          ]),
        },
        {
          label: "Waived checks",
          value: checkList([
            ...verification.groups.build.waived,
            ...verification.groups.promotion.waived,
          ]),
        },
      ]
    : data.verification_problem
      ? [
          { label: "Verdict", value: "Unreadable report" },
          { label: "Problem", value: data.verification_problem },
        ]
      : [{ label: "Verdict", value: "No report" }];
  if (promotion) {
    rows.push(
      { label: "Change", value: promotion.change },
      { label: "Promoted", value: formatUtcDateTime(promotion.accepted_at) },
      { label: "Previous current build", value: promotion.previous_current ?? "None" },
      { label: "Forced reason", value: promotion.forced_reason ?? "None" },
    );
  } else if (data.promotion_problem) {
    rows.push(
      { label: "Change", value: "Unreadable promotion record" },
      { label: "Promotion problem", value: data.promotion_problem },
    );
  }
  return (
    <SectionCard title="Verification">
      <dl className="divide-y divide-border">
        {rows.map((row) => (
          <div key={row.label} className="grid gap-1 py-2 sm:grid-cols-[180px_1fr]">
            <dt className="text-xs font-medium text-muted-foreground">{row.label}</dt>
            <dd className="text-xs text-foreground">{row.value}</dd>
          </div>
        ))}
      </dl>
    </SectionCard>
  );
}

export function MicrocosmOverviewView({
  initialCountry = "us",
  initialRelease = "",
}: {
  initialCountry?: Country;
  initialRelease?: string;
}) {
  const { country } = useCountry();
  const [releaseSelection, setReleaseSelection] = useState({
    country: initialCountry,
    value: initialRelease,
  });
  const release = selectedReleaseForCountry(country, releaseSelection);
  const [pageIntroHeight, setPageIntroHeight] = useState(0);
  const { data: releaseData } = useMicrocosmReleases();
  const { data, isLoading, error } = useMicrocosm(release || undefined);

  const releaseOptions = useMemo(
    () => releaseSelectOptions(releaseData),
    [releaseData],
  );
  const releaseHeader = (
    <MicrocosmReleaseHeader
      release={release}
      releaseOptions={releaseOptions}
      data={data}
      onReleaseChange={(value) => setReleaseSelection({ country, value })}
      onHeightChange={setPageIntroHeight}
    />
  );

  if (isLoading) {
    return (
      <div className="flex flex-col gap-5">
        <CalibrationExplorerDataPrefetch release={release || undefined} />
        {releaseHeader}
        <LoadingBlock label="Loading microcosm release…" />
      </div>
    );
  }
  const notConfigured = countryNotConfiguredError(error);
  if (notConfigured) {
    return (
      <CountryNotConfiguredState
        requested={notConfigured.requested_country}
        reason={notConfigured.reason}
      />
    );
  }
  if (error || !data) {
    return (
      <div className="flex flex-col gap-5">
        {releaseHeader}
        <MicrocosmReleaseUnavailable error={error} />
      </div>
    );
  }

  const cal = data.calibration ?? { available: false };
  const totalTargets = cal.total_targets ?? 0;
  const includedTargets = cal.included_target_count ?? totalTargets;
  const lossKind = cal.loss_kind;
  const normalizedLoss = isNormalizedLoss(lossKind);
  const evenlyWeightedTargets =
    cal.target_loss_attribution?.basis_identifier ===
    "uniform_target_scale_cap_100pct_v1";
  const diagnosticsStatus = cal.diagnostics_status ?? "ok";
  const isNonDefault = cal.is_local_area === true || cal.is_default === false;
  const labelVariantCount = cal.label_variants?.count ?? 0;
  const labelVariantExamples = (cal.label_variants?.examples ?? []).slice(0, 2);

  return (
    <div className="flex flex-col gap-5">
      <CalibrationExplorerDataPrefetch release={release || undefined} />
      {releaseHeader}

      <ArtifactDescriptionBanner
        description={cal.description}
        correction={releaseCorrection(cal.release_id)}
      />

      {labelVariantCount > 0 ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-border/80 bg-card px-4 py-3 shadow-[var(--elev-1)]">
          <StatusPill tone="neutral">Publisher spellings vary</StatusPill>
          <p className="text-sm text-muted-foreground">
            {fmt(labelVariantCount, { digits: 0 })} identifier{labelVariantCount === 1 ? " is" : "s are"}{" "}
            labelled differently by different publishers in this file
            {labelVariantExamples.length ? ` (for example ${labelVariantExamples.join("; ")})` : ""}.
            The first spelling is shown; one canonical spelling per identifier is tracked in Chronicle.
          </p>
        </div>
      ) : null}

      {isNonDefault ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-border/80 bg-card px-4 py-3 shadow-[var(--elev-1)]">
          <StatusPill tone="warning">
            {cal.is_local_area ? "Non-default · local area · experimental" : "Non-default release"}
          </StatusPill>
          <p className="text-sm text-muted-foreground">
            {cal.dataset_role ? `Role ${cal.dataset_role}. ` : ""}
            This release is calibrated to a different target surface than the certified national
            default, so its loss and fit are not comparable across releases.
          </p>
        </div>
      ) : null}

      {diagnosticsStatus !== "ok" ? (
        <div
          role="status"
          className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-[var(--warn)] bg-card px-4 py-3 shadow-[var(--elev-1)]"
        >
          <StatusPill tone="warning">
            {diagnosticsStatus === "empty" ? "No target rows" : "Diagnostics incompatible"}
          </StatusPill>
          <p className="text-sm text-muted-foreground">
            {diagnosticsStatus === "empty"
              ? "This release's calibration diagnostics declare no target rows, so there is nothing to display. The dataset may still be valid — inspect its files on Hugging Face."
              : "This release's calibration diagnostics use a schema this dashboard does not recognize, so per-target fit can't be shown. This is a display limitation, not necessarily a bad release — inspect its files on Hugging Face."}
          </p>
        </div>
      ) : null}

      <MicrocosmVerificationCard data={data} />

      <SectionCard title="Calibration overview" padded={false}>
        <div className="mx-3 flex divide-x divide-border/70">
          <OverviewMetric
            label={
              <MetricHelpLabel
                label={normalizedLoss ? "Weighted target error" : "Raw optimizer loss"}
                tooltip={
                  normalizedLoss
                    ? `${WEIGHTED_TARGET_ERROR_HELP}${
                        evenlyWeightedTargets
                          ? " This dataset build weighted all targets evenly."
                          : ""
                      }`
                    : "Raw optimizer loss reported by this release. Its scale is producer-defined and is not a percentage."
                }
              />
            }
            value={fmtLoss(cal.final_loss, lossKind)}
          />
          <OverviewMetric
            label="Targets"
            value={diagnosticsStatus === "incompatible" ? "—" : fmt(includedTargets, { digits: 0 })}
          />
          <OverviewMetric
            label={
              <MetricHelpLabel
                label="Within 10% of target"
                tooltip="Share of calibration targets whose final aggregate is within 10% of the target value."
              />
            }
            value={fmt(cal.fraction_within_10pct, { pct: true, digits: 1 })}
          />
          <OverviewMetric
            label={
              <MetricHelpLabel
                label="Weighted synthetic households"
                tooltip="Synthetic households with a non-zero calibrated weight in this release."
              />
            }
            value={cal.n_nonzero == null ? "—" : fmtCompact(cal.n_nonzero)}
          />
          <OverviewMetric label="Published" value={formatPublishedAt(data.updated_at)} />
        </div>
      </SectionCard>

      <SectionCard title="Calibration map">
        <CalibrationExplorerMap
          release={release || undefined}
          pageIntroHeight={pageIntroHeight}
        />
      </SectionCard>

      <SectionCard title="Calibration target details">
        <CalibrationTargetNavigationCards release={release || undefined} />
      </SectionCard>

      <SectionCard title="Limitations">
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          {data.limitations.map((limitation) => (
            <li key={limitation}>{limitation}</li>
          ))}
        </ul>
      </SectionCard>
    </div>
  );
}
