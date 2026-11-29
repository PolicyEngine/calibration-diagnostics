import { expect, test } from "bun:test";

import { hasCapability, selectableCountries } from "@policyengine/calibration-tree/countries";

import { isCrossDatasetOnlyCountry } from "@/lib/microcosm/cross-dataset-only";

import type { Country } from "./country-context";
import {
  activeNavItem,
  countryHasPage,
  countryLandingPage,
  countrySelectorGroups,
  dashboardPage,
  isActive,
  navGroupsForCountry,
  navItemHref,
  navLinkAttributes,
  NAV_GROUPS,
  splitDashboardPath,
} from "./nav-items";

function datasetAccuracyItems() {
  const group = NAV_GROUPS.find((item) => item.label === "Dataset accuracy");
  if (!group) throw new Error("Dataset accuracy nav group not found");
  return group.items;
}

test("keeps calibration targets out of the sidebar", () => {
  const items = datasetAccuracyItems();

  expect(items.some((item) => item.label === "Calibration targets")).toBe(false);
  expect(items.some((item) => item.href === "/microcosm/targets")).toBe(false);
});

test("places external checks at the bottom of dataset accuracy", () => {
  const items = datasetAccuracyItems();

  expect(items.at(-1)?.href).toBe("https://www.policyengine.org/scorecard");
  expect(items.at(-1)?.label).toBe("External checks");
});

test("models the external checks icon separately from its label", () => {
  const externalChecks = datasetAccuracyItems().find(
    (item) => item.href === "https://www.policyengine.org/scorecard",
  );

  expect(externalChecks?.label).toBe("External checks");
  expect(externalChecks?.external).toBe(true);
});

test("targets path does not activate calibration fit", () => {
  const items = datasetAccuracyItems();
  const calibrationFit = items.find((item) => item.label === "Calibration fit");

  if (!calibrationFit) {
    throw new Error("Calibration fit nav item not found");
  }

  expect(calibrationFit.also ?? []).not.toContain("/microcosm/targets");
  expect(isActive("/microcosm", calibrationFit)).toBe(true);
  expect(isActive("/microcosm/targets", calibrationFit)).toBe(false);
});
test("opens external navigation in a new tab without changing internal navigation", () => {
  const items = datasetAccuracyItems();
  const externalChecks = items.find(
    (item) => item.href === "https://www.policyengine.org/scorecard",
  );
  const calibrationFit = items.find((item) => item.href === "/microcosm");

  if (!externalChecks || !calibrationFit) {
    throw new Error("Expected navigation items not found");
  }

  expect(navLinkAttributes(externalChecks)).toEqual({
    target: "_blank",
    rel: "noopener noreferrer",
  });
  expect(navLinkAttributes(calibrationFit)).toEqual({});
});

test("preserves the Cross-dataset navigation label and route", () => {
  const item = datasetAccuracyItems().find((candidate) => candidate.label === "Cross-dataset");
  expect(item).toEqual({
    href: "/microcosm/datasets",
    label: "Cross-dataset",
    capability: "cross_dataset",
  });
  expect(isActive("/microcosm/datasets", item!)).toBe(true);
});

test("every navigation item is gated by a capability, never by a country code", () => {
  const items = NAV_GROUPS.flatMap((group) => group.items);
  expect(items.every((item) => item.capability != null)).toBe(true);
  expect(items.find((item) => item.href === "/microcosm/staging")?.capability).toBe("staging");
  expect(items.find((item) => item.href === "/microcosm/model-coverage")?.capability).toBe(
    "model_coverage",
  );
  expect(items.find((item) => item.href === "/microcosm/pipeline")?.capability).toBe("pipeline");
  expect(items.find((item) => item.href === "/microcosm/variables")?.capability).toBe(
    "variables",
  );
  expect(items.find((item) => item.label === "External checks")?.capability).toBe(
    "external_checks",
  );
});

test("Belgium navigation keeps country-ready pages and hides pages it lacks capabilities for", () => {
  const items = navGroupsForCountry("be").flatMap((group) => group.items);
  expect(items.map((item) => item.href)).toEqual([
    "/microcosm",
    "/microcosm/datasets",
  ]);
  expect(items.every((item) => hasCapability("be", item.capability!))).toBe(true);
  expect(items.map((item) => navItemHref(item, "be"))).toEqual([
    "/microcosm?country=be",
    "/microcosm/datasets?country=be",
  ]);
});

test("US navigation lists every page", () => {
  expect(navGroupsForCountry("us").flatMap((group) => group.items)).toEqual(
    NAV_GROUPS.flatMap((group) => group.items),
  );
});

test("artifact-narrowed capabilities hide pages the release does not serve", () => {
  const groups = navGroupsForCountry("us", ["calibration", "targets"]);
  expect(groups.map((group) => group.label)).toEqual(["Dataset accuracy"]);
  expect(groups[0].items.map((item) => item.href)).toEqual(["/microcosm"]);
});

test("shows Cross-dataset navigation for every selectable country", () => {
  for (const country of selectableCountries()) {
    expect(
      navGroupsForCountry(country)
        .flatMap((group) => group.items)
        .some((item) => item.href === "/microcosm/datasets"),
    ).toBe(true);
  }
});

test("names the page the reader is on for the phone-width nav bar", () => {
  const uk = navGroupsForCountry("uk");
  expect(activeNavItem("/microcosm/staging", uk)?.label).toBe("Staging candidates");
  expect(activeNavItem("/microcosm", uk)?.label).toBe("Calibration fit");
  expect(activeNavItem("/microcosm/datasets", uk)?.label).toBe("Cross-dataset");
  // Drill-downs no item claims, and pages the country does not serve, have no label.
  expect(activeNavItem("/microcosm/targets", uk)).toBeUndefined();
  expect(activeNavItem("/microcosm/staging", navGroupsForCountry("be"))).toBeUndefined();
});

test("each dashboard page names the capability it needs, drill-down pages included", () => {
  expect(dashboardPage("/microcosm")?.capability).toBe("calibration");
  expect(dashboardPage("/microcosm/targets")?.capability).toBe("targets");
  expect(dashboardPage("/microcosm/datasets")?.capability).toBe("cross_dataset");
  expect(dashboardPage("/microcosm/staging")?.capability).toBe("staging");
  expect(dashboardPage("/microcosm/variables")?.capability).toBe("variables");
  expect(dashboardPage("/")).toBeUndefined();
  expect(dashboardPage("/elsewhere")).toBeUndefined();
});

test("a country registered for cross-dataset results only lands on Cross-dataset", () => {
  // Injected capabilities, so this holds whatever the registry lists.
  const crossDatasetOnly = ["cross_dataset"] as const;
  expect(
    navGroupsForCountry("us", crossDatasetOnly).flatMap((group) => group.items).map((item) => item.href),
  ).toEqual(["/microcosm/datasets"]);
  expect(countryLandingPage("us", crossDatasetOnly).href).toBe("/microcosm/datasets");
  expect(countryHasPage("us", "/microcosm", crossDatasetOnly)).toBe(false);
  expect(countryHasPage("us", "/microcosm/targets", crossDatasetOnly)).toBe(false);
  expect(countryHasPage("us", "/microcosm/datasets", crossDatasetOnly)).toBe(true);
  // A path no page claims needs no capability.
  expect(countryHasPage("us", "/", crossDatasetOnly)).toBe(true);
});

test("every selectable country lands on a page it has; calibration countries on Calibration fit", () => {
  for (const country of selectableCountries()) {
    const landing = countryLandingPage(country);
    expect(countryHasPage(country, landing.href), country).toBe(true);
    if (hasCapability(country, "calibration")) expect(landing.href, country).toBe("/microcosm");
  }
});

test("a dashboard path splits into its base path and page path", () => {
  expect(splitDashboardPath("/calibration/dashboard/microcosm/datasets")).toEqual({
    base: "/calibration/dashboard",
    page: "/microcosm/datasets",
  });
  expect(splitDashboardPath("/microcosm")).toEqual({ base: "", page: "/microcosm" });
  expect(splitDashboardPath("/calibration/dashboard/microcosm")).toEqual({
    base: "/calibration/dashboard",
    page: "/microcosm",
  });
  // A segment that only starts with "microcosm" is not the app's page path.
  expect(splitDashboardPath("/microcosms/x")).toEqual({ base: "", page: "/microcosms/x" });
});

test("the Dataset selector lists every selectable country once, Microcosm builds first", () => {
  const groups = countrySelectorGroups();
  const values = groups.flatMap((group) => group.options.map((option) => option.value));
  expect([...values].sort()).toEqual([...selectableCountries()].sort());
  expect(new Set(values).size).toBe(values.length);
  const firstCrossDatasetOnly = values.findIndex(isCrossDatasetOnlyCountry);
  if (firstCrossDatasetOnly >= 0) {
    expect(values.slice(firstCrossDatasetOnly).every(isCrossDatasetOnlyCountry)).toBe(true);
  }
  expect(groups[0].options[0]).toEqual({ value: "us", label: "US · United States" });
  // One kind of country needs no group headings.
  expect(countrySelectorGroups(["us", "uk", "be"])).toEqual([
    {
      label: null,
      options: [
        { value: "us", label: "US · United States" },
        { value: "uk", label: "UK · United Kingdom" },
        { value: "be", label: "BE · Belgium" },
      ],
    },
  ]);
});

test("the Dataset selector groups the cross-dataset-only EU countries after the Microcosm builds", () => {
  expect(countrySelectorGroups()).toEqual([
    {
      label: "Microcosm builds",
      options: [
        { value: "us", label: "US · United States" },
        { value: "uk", label: "UK · United Kingdom" },
        { value: "be", label: "BE · Belgium" },
      ],
    },
    {
      label: "Cross-dataset only",
      options: [
        { value: "es" as Country, label: "ES · Spain" },
        { value: "fr" as Country, label: "FR · France" },
        { value: "ie" as Country, label: "IE · Ireland" },
        { value: "lt" as Country, label: "LT · Lithuania" },
        { value: "nl" as Country, label: "NL · Netherlands" },
      ],
    },
  ]);
  for (const code of ["es", "fr", "ie", "lt", "nl"]) {
    const country = code as Country;
    expect(navGroupsForCountry(country).flatMap((group) => group.items).map((item) => item.href))
      .toEqual(["/microcosm/datasets"]);
    expect(navItemHref(countryLandingPage(country), country)).toBe(
      `/microcosm/datasets?country=${code}`,
    );
  }
});
