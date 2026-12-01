import {
  resolveRegisteredRepository,
  resolveRegisteredStagingRepository,
  type MicrocosmCountry,
  type RepositoryEnvironment,
} from "@policyengine/calibration-tree/countries";

import { releaseRepositoryCountries } from "@/lib/microcosm/cross-dataset-only";
import { telemetryCollectorBaseUrl } from "@/lib/server/microcosm/telemetry-collector-url";

export interface WebhookRepositoryRegistration {
  country: MicrocosmCountry;
  kind: "release" | "staging";
  /**
   * The repository's name as configured, in its configured letter case. The
   * map of registrations is keyed by its lower-case form, so a delivery that
   * spells the name differently still finds it; the collector requests
   * name the repository this way, since the collector compares names
   * exactly.
   */
  repo: string;
}

/**
 * Where the webhook asks the telemetry collector to queue calibration-tree
 * builds and to post release alerts: the base address from
 * MICROCOSM_TELEMETRY_COLLECTOR_URL, or, for a value that breaks the address
 * rules (telemetryCollectorBaseUrl), the problem, a fixed sentence that never
 * repeats the value.
 */
export type CollectorAddress =
  | { baseUrl: string }
  | { problem: string };

export interface HfWebhookConfig {
  secret: string | undefined;
  repositories: ReadonlyMap<string, WebhookRepositoryRegistration>;
  /**
   * The collector address for calibration-tree build and release-alert
   * requests, read once, when the server module starts, like the rest of
   * this configuration: a changed MICROCOSM_TELEMETRY_COLLECTOR_URL takes
   * effect with the next deployment. Absent when the setting is unset or
   * empty: the webhook then sends no request and answers tree_build and
   * release_alerts "not_configured". An invalid address is kept as its
   * problem and never thrown here, so the webhook still answers; each
   * delivery reports its requests as failed.
   */
  collector?: CollectorAddress;
}

export type HfWebhookEnvironment = RepositoryEnvironment;

export function resolveHfWebhookConfig(
  environment: HfWebhookEnvironment,
): HfWebhookConfig {
  const repositories = new Map<string, WebhookRepositoryRegistration>();

  // A cross-dataset-only registration names the shared evaluation dataset, so
  // a delivery from it is never a country's release (and several such
  // countries would otherwise collide on one repository key).
  for (const country of releaseRepositoryCountries()) {
    const releaseRepository = resolveRegisteredRepository(country, environment);
    repositories.set(releaseRepository.repo.toLowerCase(), {
      country,
      kind: "release",
      repo: releaseRepository.repo,
    });

    const stagingRepository = resolveRegisteredStagingRepository(
      country,
      environment,
    );
    if (stagingRepository) {
      repositories.set(stagingRepository.repo.toLowerCase(), {
        country,
        kind: "staging",
        repo: stagingRepository.repo,
      });
    }
  }

  return {
    secret: environment.HF_WEBHOOK_SECRET,
    repositories,
    collector: collectorAddress(environment.MICROCOSM_TELEMETRY_COLLECTOR_URL),
  };
}

function collectorAddress(
  value: string | undefined,
): CollectorAddress | undefined {
  const rawUrl = value?.trim();
  if (!rawUrl) return undefined;
  try {
    return { baseUrl: telemetryCollectorBaseUrl(rawUrl) };
  } catch (error) {
    // The rule's own errors are fixed sentences. The TypeError of `new URL`
    // can repeat the value, so it is replaced by one.
    return {
      problem:
        error instanceof TypeError || !(error instanceof Error)
          ? "Telemetry collector URL is not a valid URL."
          : error.message,
    };
  }
}

export function loadHfWebhookConfig(): HfWebhookConfig {
  return resolveHfWebhookConfig(process.env);
}
