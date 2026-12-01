import { expect, test } from "bun:test";

import { resolveHfWebhookConfig } from "./hf-webhook-config";
import { isCrossDatasetOnlyCountry, releaseRepositoryCountries } from "./cross-dataset-only";
import {
  isSelectableCountry,
  selectableCountries,
  type MicrocosmCountry,
} from "@policyengine/calibration-tree/countries";

test("resolves the registered release and staging repositories without ambient state", () => {
  const config = resolveHfWebhookConfig({});

  expect(Array.from(config.repositories.entries())).toEqual([
    ["policyengine/populace-us", { country: "us", kind: "release", repo: "policyengine/populace-us" }],
    ["policyengine/populace-us-staging", { country: "us", kind: "staging", repo: "policyengine/populace-us-staging" }],
    ["policyengine/populace-uk-private", { country: "uk", kind: "release", repo: "policyengine/populace-uk-private" }],
    ["policyengine/populace-uk-staging", { country: "uk", kind: "staging", repo: "policyengine/populace-uk-staging" }],
    ["policyengine/populace-be-private", { country: "be", kind: "release", repo: "policyengine/populace-be-private" }],
  ]);
  expect(config.secret).toBeUndefined();
});

test("maps a release repository for every selectable country except the cross-dataset-only ones", () => {
  const config = resolveHfWebhookConfig({});
  const mapped = new Set([...config.repositories.values()].map((entry) => entry.country));

  expect(releaseRepositoryCountries()).toEqual(["us", "uk", "be"]);
  for (const country of selectableCountries()) {
    expect(mapped.has(country), country).toBe(!isCrossDatasetOnlyCountry(country));
  }
  // A cross-dataset-only registration names the shared evaluation dataset,
  // whose uploads are bundles, not any country's release.
  expect(config.repositories.has("policyengine/microcosm-evaluation")).toBe(false);
});

test("the cross-dataset-only EU countries are selectable but map no repository", () => {
  const config = resolveHfWebhookConfig({});
  const mapped = new Set<string>([...config.repositories.values()].map((entry) => entry.country));
  for (const code of ["es", "fr", "ie", "lt", "nl"]) {
    expect(isSelectableCountry(code), code).toBe(true);
    expect(isCrossDatasetOnlyCountry(code as MicrocosmCountry), code).toBe(true);
    expect(mapped.has(code), code).toBe(false);
    expect(releaseRepositoryCountries() as string[]).not.toContain(code);
  }
});

test("applies the webhook secret and repository overrides from an explicit environment", () => {
  const config = resolveHfWebhookConfig({
    HF_WEBHOOK_SECRET: "configured-secret",
    POPULACE_UK_HF_REPO: "example/uk-release",
    POPULACE_UK_STAGING_HF_REPO: "example/uk-staging",
  });

  expect(config.secret).toBe("configured-secret");
  expect(config.repositories.get("example/uk-release")).toEqual({
    country: "uk",
    kind: "release",
    repo: "example/uk-release",
  });
  expect(config.repositories.get("example/uk-staging")).toEqual({
    country: "uk",
    kind: "staging",
    repo: "example/uk-staging",
  });
  expect(config.repositories.has("policyengine/populace-uk-private")).toBe(
    false,
  );
  expect(config.repositories.has("policyengine/populace-uk-staging")).toBe(
    false,
  );
});

test("the configuration holds the webhook secret, the repositories and the collector address: no Hugging Face token and no Slack setting", () => {
  const config = resolveHfWebhookConfig({
    HF_WEBHOOK_SECRET: "configured-secret",
    MICROCOSM_TELEMETRY_COLLECTOR_URL: "https://collector.example",
    HF_TOKEN: "former-hf-token",
    HUGGINGFACE_TOKEN: "former-huggingface-token",
    SLACK_WEBHOOK_MICROCOSM_UK: "https://hooks.slack.example/uk",
    SLACK_WEBHOOK_POPULACE_US: "https://hooks.slack.example/us", // compat: populace alias, remove after 0.2.0
  });

  expect(Object.keys(config).sort()).toEqual(["collector", "repositories", "secret"]);
  const serialized = JSON.stringify({ ...config, repositories: [...config.repositories] });
  for (const value of ["former-hf-token", "former-huggingface-token", "hooks.slack.example"]) {
    expect(serialized).not.toContain(value);
  }
});

test("each registration keeps its repository's name as configured, in its configured letter case", () => {
  const config = resolveHfWebhookConfig({
    POPULACE_UK_HF_REPO: "Example/UK-Release",
    POPULACE_UK_STAGING_HF_REPO: "Example/UK-Staging",
  });

  expect(config.repositories.get("example/uk-release")).toEqual({
    country: "uk",
    kind: "release",
    repo: "Example/UK-Release",
  });
  expect(config.repositories.get("example/uk-staging")).toEqual({
    country: "uk",
    kind: "staging",
    repo: "Example/UK-Staging",
  });
});

// The collector address for calibration-tree build and release-alert
// requests follows the build monitor's rules for
// MICROCOSM_TELEMETRY_COLLECTOR_URL. All addresses are placeholders.

function collectorAddress(value: string | undefined) {
  return resolveHfWebhookConfig({ MICROCOSM_TELEMETRY_COLLECTOR_URL: value }).collector;
}

test("the collector address is MICROCOSM_TELEMETRY_COLLECTOR_URL: HTTPS except on localhost, without its trailing slash", () => {
  expect(collectorAddress("https://collector.example")).toEqual({ baseUrl: "https://collector.example" });
  expect(collectorAddress("  https://collector.example/  ")).toEqual({ baseUrl: "https://collector.example" });
  expect(collectorAddress("https://collector.example/prefix/")).toEqual({
    baseUrl: "https://collector.example/prefix",
  });
  expect(collectorAddress("http://localhost:8080/")).toEqual({ baseUrl: "http://localhost:8080" });
  expect(collectorAddress("http://127.0.0.1:8080")).toEqual({ baseUrl: "http://127.0.0.1:8080" });
});

test("collector requests need only the collector address, not the build monitor's read credential setting", () => {
  const config = resolveHfWebhookConfig({ MICROCOSM_TELEMETRY_COLLECTOR_URL: "https://collector.example" });

  expect(config.collector).toEqual({ baseUrl: "https://collector.example" });
  // The build monitor refuses this value of its Vercel OIDC setting; the
  // webhook never reads it.
  const withInvalidOidcSetting = resolveHfWebhookConfig({
    MICROCOSM_TELEMETRY_COLLECTOR_URL: "https://collector.example",
    MICROCOSM_TELEMETRY_VERCEL_OIDC: "not-a-setting",
  });
  expect(withInvalidOidcSetting.collector).toEqual({ baseUrl: "https://collector.example" });
});

test("an invalid collector address is kept as a problem, never thrown, and the problem does not repeat it", () => {
  const invalid: Array<[string, string]> = [
    ["http://collector.example", "HTTPS"],
    ["ftp://collector.example", "HTTPS"],
    ["https://user:secret-password@collector.example", "credentials"],
    ["https://collector.example/?key=value", "query"],
    ["https://collector.example/#fragment", "query"],
    ["::not-an-address::", "not a valid URL"],
  ];
  for (const [value, reason] of invalid) {
    const config = resolveHfWebhookConfig({ MICROCOSM_TELEMETRY_COLLECTOR_URL: value });

    expect(config.collector).toEqual({ problem: expect.stringContaining(reason) });
    expect(JSON.stringify(config.collector)).not.toContain(value);
    expect(JSON.stringify(config.collector)).not.toContain("secret-password");
    // The rest of the configuration still resolves, so the webhook keeps answering.
    expect(config.repositories.size).toBe(5);
  }
});

test("an unset or empty collector address leaves collector requests not configured", () => {
  expect(resolveHfWebhookConfig({}).collector).toBeUndefined();
  expect(collectorAddress("")).toBeUndefined();
  expect(collectorAddress("   ")).toBeUndefined();
  // A set address is configured, so the checks above are not met merely
  // because the address is never read.
  expect(collectorAddress("https://collector.example")).toBeDefined();
});
