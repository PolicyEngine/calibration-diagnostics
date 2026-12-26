import { expect, test } from "bun:test";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { CountryContext, type Country } from "@/components/layout/country-context";
import type { MicrocosmReleasesResponse } from "@/lib/api/hooks/use-microcosm";
import { HOSTED_US_RELEASE } from "@/lib/microcosm/production-release";

import { MicrocosmVariableLookupView } from "./microcosm-variable-lookup-view";

const US_NATIONAL = "microcosm-us-2024-national";
const NEWER_US_BUILD = "populace-us-2024-3b3de63-5f8ee819d241-20261216T170247Z";

// A country's release inventory whose default release's current build is `build`.
function inventory(release: string, build: string): MicrocosmReleasesResponse {
  const releaseId = `${release}/${build}`;
  return {
    latest_release_id: releaseId,
    default_release_id: releaseId,
    updated_at: null,
    current_builds: [
      {
        release,
        role: "national",
        build,
        release_id: releaseId,
        is_default: true,
        build_artifact_id: "a".repeat(64),
      },
    ],
    releases: [],
    all_releases: [],
  };
}

// The page as the browser renders it for the country it has stored, with the
// release inventories the dashboard has already read.
function renderPage(
  storedCountry: Country,
  inventories: Partial<Record<Country, MicrocosmReleasesResponse>>,
): string {
  const client = new QueryClient();
  for (const [country, releases] of Object.entries(inventories)) {
    client.setQueryData(["microcosm", "releases", country], releases);
  }
  return renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client },
      createElement(
        CountryContext.Provider,
        { value: { country: storedCountry, unconfiguredCountry: null, setCountry: () => {} } },
        createElement(MicrocosmVariableLookupView),
      ),
    ),
  );
}

// The text of the "US national current build" row's value.
function currentBuildRow(markup: string): string | null {
  const match = /US national current build(?:<\/[^>]+>)?\s*<[^>]+>([^<]*)</.exec(markup);
  return match ? match[1] : null;
}

test("the build is marked current or not", () => {
  const current = renderPage("us", {
    us: inventory(US_NATIONAL, HOSTED_US_RELEASE.release_id),
  });
  const notCurrent = renderPage("us", { us: inventory(US_NATIONAL, NEWER_US_BUILD) });

  expect(currentBuildRow(current)).toBe("Yes");
  expect(currentBuildRow(notCurrent)).toBe(`No · ${NEWER_US_BUILD}`);
});

test("another stored country still compares with the US national release", () => {
  const markup = renderPage("uk", {
    us: inventory(US_NATIONAL, HOSTED_US_RELEASE.release_id),
    uk: inventory("microcosm-uk-2024-25-national", "uk-frs-calibration-attempt-20261219T200441Z-ec078bb0"),
  });

  expect(currentBuildRow(markup)).toBe("Yes");
});
