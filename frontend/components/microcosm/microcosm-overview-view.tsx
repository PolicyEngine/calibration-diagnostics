"use client";

import { useMemo, useState } from "react";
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
import { countryNotConfiguredError } from "@/lib/api/client";
import {
  releaseSelectOptions,
  useMicrocosm,
  useMicrocosmReleases,
  type MicrocosmResponse,
} from "@/lib/api/hooks/use-microcosm";
import { microcosmOverviewIntro } from "@/lib/microcosm/presentation";
import {
  microcosmPublicationUrl,
  microcosmSourceAttribution,
} from "@/lib/microcosm/source-attribution";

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
  country,
  release,
  releaseOptions,
  data,
  onReleaseChange,
  onHeightChange,
}: {
  country: Country;
  release: string;
  releaseOptions: { value: string; label: string }[];
  data?: MicrocosmResponse;
  onReleaseChange: (value: string) => void;
  onHeightChange?: (height: number) => void;
}) {
  const calibration = data?.calibration ?? null;
  const sourceAttribution = data
    ? microcosmSourceAttribution(
        country,
        data.source_repo,
        calibration?.country?.repository_visibility,
      )
    : null;
  const publicationUrl = data
    ? microcosmPublicationUrl(data.source_repo, data.release_id, data.revision)
    : null;
  const overviewIntro = data
    ? microcosmOverviewIntro(country, calibration?.presentation)
    : null;

  return (
    <PageHeader
      eyebrow="Microcosm · calibration fit"
      title="What the data is anchored to"
      description={
        data && sourceAttribution ? (
          <>
            {overviewIntro} Data is built live from{" "}
            {sourceAttribution.href ? (
              <a
                className="underline decoration-dotted underline-offset-2"
                href={sourceAttribution.href}
                target="_blank"
                rel="noreferrer"
              >
                {sourceAttribution.label}
              </a>
            ) : (
              sourceAttribution.label
            )}
            .
          </>
        ) : (
          "Select a published Microcosm release to review its calibration fit."
        )
      }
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

// The page body when the build route answers with an error.
export function MicrocosmReleaseUnavailable({ error }: { error: unknown }) {
  return (
    <EmptyState
      title="Microcosm release data unavailable"
      description={error instanceof Error ? error.message : "Unknown error."}
    />
  );
}

export function MicrocosmVerificationCard(_props: { data: MicrocosmResponse }) {
  return null;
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
      country={country}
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

      <ArtifactDescriptionBanner description={cal.description} />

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
