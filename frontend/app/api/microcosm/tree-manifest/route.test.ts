import { expect, test } from "bun:test";

import { emptyCalibrationTreeManifest, withCalibrationTreeManifestEntry } from "@policyengine/calibration-tree/calibration-tree-manifest";
import { createCalibrationTreeManifestHandler } from "./route";

test("manifest API returns one country's stored builds", async () => {
  const latest = {
    buildArtifactId: "a".repeat(64),
    kind: "release" as const,
    sourceId: "microcosm-us-release",
    label: "microcosm-us-release",
    releaseId: "microcosm-us-release",
    stagingRunId: null,
    hfRepo: "policyengine/populace-us",
    hfCommitSha: "1234567890abcdef1234567890abcdef12345678",
    treeSchemaVersion: 6 as const,
    indexSha256: "a".repeat(64),
    indexBytes: 1234,
    createdAt: "2026-09-15T12:00:00.000Z",
    updatedAt: "2026-09-15T12:00:00.000Z",
  };
  const manifest = withCalibrationTreeManifestEntry(
    emptyCalibrationTreeManifest(),
    "us",
    latest,
    true,
  );
  const handler = createCalibrationTreeManifestHandler({
    readManifest: async () => ({ manifest, etag: '"manifest"' }),
  });
  const response = await handler(new Request(
    "https://dashboard.example/api/microcosm/tree-manifest?country=us",
  ));
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({
    schemaVersion: 6,
    country: "us",
    builds: [latest],
  });
  expect(response.headers.get("vercel-cdn-cache-control")).toContain("max-age=60");
});

test("the answer names no latest build", async () => {
  const build = {
    buildArtifactId: "b".repeat(64),
    kind: "release" as const,
    sourceId: "microcosm-uk-2024-25-national/uk-frs-a-20261219T200441Z",
    label: "microcosm-uk-2024-25-national/uk-frs-a-20261219T200441Z",
    releaseId: "microcosm-uk-2024-25-national/uk-frs-a-20261219T200441Z",
    stagingRunId: null,
    hfRepo: "policyengine/populace-uk-private",
    hfCommitSha: "abcdef1234567890abcdef1234567890abcdef12",
    treeSchemaVersion: 6 as const,
    indexSha256: "b".repeat(64),
    indexBytes: 10,
    createdAt: "2026-12-19T20:04:41.000Z",
    updatedAt: "2026-12-19T20:04:41.000Z",
  };
  const manifest = withCalibrationTreeManifestEntry(
    emptyCalibrationTreeManifest(),
    "uk",
    build,
    true,
  );
  const handler = createCalibrationTreeManifestHandler({
    readManifest: async () => ({ manifest, etag: null }),
  });

  const response = await handler(new Request(
    "https://dashboard.example/api/microcosm/tree-manifest?country=uk",
  ));

  expect(response.status).toBe(200);
  expect(Object.keys(await response.json()).sort()).toEqual(["builds", "country", "schemaVersion"]);
});

test("manifest API refuses unselectable countries as not configured", async () => {
  let read = false;
  const handler = createCalibrationTreeManifestHandler({
    readManifest: async () => {
      read = true;
      return { manifest: emptyCalibrationTreeManifest(), etag: null };
    },
  });
  const response = await handler(new Request(
    "https://dashboard.example/api/microcosm/tree-manifest?country=zz",
  ));
  expect(response.status).toBe(404);
  expect(await response.json()).toMatchObject({
    error: "country_not_configured",
    requested_country: "zz",
    reason: "unknown_country",
  });
  expect(read).toBe(false);
});

test("manifest API requires a country", async () => {
  const handler = createCalibrationTreeManifestHandler({
    readManifest: async () => ({ manifest: emptyCalibrationTreeManifest(), etag: null }),
  });
  const response = await handler(new Request(
    "https://dashboard.example/api/microcosm/tree-manifest",
  ));
  expect(response.status).toBe(400);
});

test("manifest API reports a registered country with no published builds as not configured", async () => {
  const handler = createCalibrationTreeManifestHandler({
    readManifest: async () => ({ manifest: emptyCalibrationTreeManifest(), etag: null }),
  });
  const response = await handler(new Request(
    "https://dashboard.example/api/microcosm/tree-manifest?country=be",
  ));
  expect(response.status).toBe(404);
  expect(await response.json()).toEqual({
    error: "country_not_configured",
    requested_country: "be",
    reason: "no_published_release",
    detail: "No Microcosm calibration release has been published for Belgium yet.",
  });
});
