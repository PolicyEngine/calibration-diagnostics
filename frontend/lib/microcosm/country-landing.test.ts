import { expect, test } from "bun:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import MicrocosmOverviewPage from "@/app/microcosm/page";
import MicrocosmTargetsPage from "@/app/microcosm/targets/page";
import { AppShell, CountryPageUnavailableState } from "@/components/layout/app-shell";
import type { Country } from "@/components/layout/country-context";
import { selectableCountries } from "@policyengine/calibration-tree/countries";

import { countryLandingRedirect } from "./country-landing";

const CROSS_DATASET_ONLY = ["es", "fr", "ie", "lt", "nl"];

// The digest Next.js gives the error redirect() throws: NEXT_REDIRECT;<type>;<url>;<status>;
async function redirectTarget(pending: Promise<unknown>): Promise<string | null> {
  try {
    await pending;
    return null;
  } catch (error) {
    const digest = (error as { digest?: unknown }).digest;
    if (typeof digest !== "string" || !digest.startsWith("NEXT_REDIRECT;")) throw error;
    return digest.split(";")[2] ?? null;
  }
}

test("a country with a page is not redirected from it", () => {
  // Every selectable country has Cross-dataset, and a path no page claims
  // needs no capability.
  for (const country of selectableCountries()) {
    expect(countryLandingRedirect(country, "/microcosm/datasets"), country).toBeNull();
    expect(countryLandingRedirect(country, "/"), country).toBeNull();
  }
  expect(countryLandingRedirect("us", "/microcosm")).toBeNull();
  expect(countryLandingRedirect("be", "/microcosm/targets")).toBeNull();
  expect(countryLandingRedirect("be", "/microcosm/staging")).toBe("/microcosm?country=be");
});

test("the calibration pages render their views for a country that has them", async () => {
  for (const page of [MicrocosmOverviewPage, MicrocosmTargetsPage]) {
    const element = await page({ searchParams: Promise.resolve({ country: "be" }) });
    expect(element.type).toBe(AppShell);
    const fallback = await page({ searchParams: Promise.resolve({}) });
    expect(fallback.type).toBe(AppShell);
  }
});

test("a cross-dataset-only country is sent from the calibration pages to Cross-dataset", async () => {
  for (const code of CROSS_DATASET_ONLY) {
    const country = code as Country;
    expect(countryLandingRedirect(country, "/microcosm")).toBe(`/microcosm/datasets?country=${code}`);
    expect(countryLandingRedirect(country, "/microcosm/targets")).toBe(
      `/microcosm/datasets?country=${code}`,
    );
    expect(countryLandingRedirect(country, "/microcosm/datasets")).toBeNull();
    for (const page of [MicrocosmOverviewPage, MicrocosmTargetsPage]) {
      const target = await redirectTarget(
        page({ searchParams: Promise.resolve({ country: code, release: "x" }) }),
      );
      expect(target, code).toBe(`/microcosm/datasets?country=${code}`);
    }
  }
});

test("the unavailable-page state names the page, the country and where it opens", () => {
  const markup = renderToStaticMarkup(
    createElement(CountryPageUnavailableState, { country: "be", pathname: "/microcosm/staging" }),
  );
  expect(markup).toContain("Staging candidates is not available for Belgium");
  expect(markup).toContain("Opening Calibration fit for Belgium.");
  expect(markup).toContain("Open Calibration fit");
});

test("a cross-dataset-only country's unavailable-page state points to Cross-dataset", () => {
  const markup = renderToStaticMarkup(
    createElement(CountryPageUnavailableState, {
      country: "fr" as Country,
      pathname: "/microcosm",
    }),
  );
  expect(markup).toContain("Calibration fit is not available for France");
  expect(markup).toContain("Opening Cross-dataset for France.");
  expect(markup).toContain("country=fr");
});
