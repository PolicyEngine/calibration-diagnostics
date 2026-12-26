import { NextResponse } from "next/server";

import { requestedCountry } from "@/lib/api/request-country";
import type { MicrocosmCountry } from "@policyengine/calibration-tree/countries";
import {
  mergeReleaseInventory,
  recordedReleaseInventory,
  scrub,
  type ReleaseEntry,
} from "@policyengine/calibration-tree/latest-artifact";
import type { ReleasesRecord } from "@policyengine/calibration-tree/release-record";
import {
  currentBuildsOf,
  loadStoredTaggedReleases,
  loadStoredReleaseFolders,
  loadStoredReleasesRecord,
  readStoreManifest,
  type StoredCurrentBuild,
} from "@/lib/microcosm/collector-store";

export const revalidate = 60;

// Every read is of the collector's store: its copy of releases.json, the
// tree manifest, and each listed build's copy of its release manifest.
interface MicrocosmReleasesRouteDependencies {
  loadReleasesRecord: typeof loadStoredReleasesRecord;
  loadReleases: typeof loadStoredReleaseFolders;
  readManifest: typeof readStoreManifest;
  loadPublishedCutReleases: typeof loadStoredTaggedReleases;
}

interface ReleaseInventory {
  releases: ReleaseEntry[];
  currentBuilds: StoredCurrentBuild[];
  /** When the default release's current build's tree was stored; null without one. */
  updatedAt: string | null;
}

export function createMicrocosmReleasesHandler(
  dependencies: MicrocosmReleasesRouteDependencies = {
    loadReleasesRecord: loadStoredReleasesRecord,
    loadReleases: loadStoredReleaseFolders,
    readManifest: readStoreManifest,
    loadPublishedCutReleases: loadStoredTaggedReleases,
  },
) {
  // A repository with releases.json lists the builds it names and nothing
  // else; which of them are calibrated comes from the dashboard manifest, so
  // the listing needs it. Each release's current build is the one the record
  // names.
  async function recordedInventory(
    country: MicrocosmCountry,
    record: ReleasesRecord,
  ): Promise<ReleaseInventory> {
    const { manifest } = await dependencies.readManifest();
    const currentBuilds = currentBuildsOf(record, manifest, country);
    const defaultBuild = currentBuilds.find((build) => build.is_default);
    const storedTree = defaultBuild
      ? manifest.countries[country]?.builds.find(
          (build) => build.kind === "release" && build.releaseId === defaultBuild.release_id,
        )
      : undefined;
    return {
      releases: recordedReleaseInventory(record, country, manifest),
      currentBuilds,
      updatedAt: storedTree?.updatedAt ?? null,
    };
  }

  // A repository without releases.json lists the folders on main beside its
  // published tagged builds. It names no current build.
  async function folderInventory(country: MicrocosmCountry): Promise<ReleaseInventory> {
    const [folders, manifest] = await Promise.all([
      dependencies.loadReleases(revalidate, country),
      dependencies.readManifest()
        .then(({ manifest }) => manifest)
        .catch(() => null),
    ]);
    // Per-attempt tags and releases published only as a tag are named only
    // by the tree manifest, which the folder listing also reads, so a failed
    // manifest read fails the listing.
    const tagged = manifest
      ? await dependencies
        .loadPublishedCutReleases(revalidate, country, manifest, folders)
        .catch(() => [])
      : [];
    return {
      releases: mergeReleaseInventory(folders, tagged, null),
      currentBuilds: [],
      updatedAt: null,
    };
  }

  return async function GET(request: Request) {
    const country = requestedCountry(new URL(request.url).searchParams);
    if (country instanceof Response) return country;
    try {
      // releases.json decides which listing applies. One that cannot be read
      // or is refused fails the request: tags and pointer files are never
      // read in its place.
      const record = await dependencies.loadReleasesRecord(revalidate, country);
      const { releases, currentBuilds, updatedAt } = record
        ? await recordedInventory(country, record)
        : await folderInventory(country);
      // The default release's current build, as a build folder ID. Both
      // names stay: other readers read either.
      const defaultReleaseId =
        currentBuilds.find((build) => build.is_default)?.release_id ?? null;
      return NextResponse.json(
        scrub({
          latest_release_id: defaultReleaseId,
          default_release_id: defaultReleaseId,
          selection_mode: "release_record",
          updated_at: updatedAt,
          current_builds: currentBuilds,
          // Releases that carry the per-target diagnostics (compare-able).
          releases: releases.filter((r) => r.has_calibration),
          all_releases: releases,
        }),
      );
    } catch (error) {
      return NextResponse.json(
        { detail: error instanceof Error ? error.message : String(error) },
        { status: 502 },
      );
    }
  };
}

export const GET = createMicrocosmReleasesHandler();
