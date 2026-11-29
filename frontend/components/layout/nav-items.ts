import type { Country } from "@/components/layout/country-context";
import {
  countryCapabilities,
  countryRegistration,
  selectableCountries,
  type CountryCapability,
} from "@policyengine/calibration-tree/countries";
import { isCrossDatasetOnlyCountry } from "@/lib/microcosm/cross-dataset-only";

// A page is shown when the country (or the release artifact, which can narrow
// a registration) serves its capability. Pages that run on country-specific
// data/runtimes (JCT scores, the PolicyEngine-US variable runtime, the staging
// repository) are granted only to the countries wired for them.
export interface NavItem {
  href: string;
  label: string;
  capability?: CountryCapability;
  external?: boolean;
  // Extra path prefixes that keep this item highlighted (drill-down views).
  also?: string[];
}

// Grouped by what the reader is doing: judging accuracy (the two validation
// legs, then the blind spots), managing releases, or looking things up.
export const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: "Dataset accuracy",
    items: [
      { href: "/microcosm", label: "Calibration fit", capability: "calibration" },
      {
        href: "/microcosm/model-coverage",
        label: "Validation reach",
        capability: "model_coverage",
      },
      // External checks (reform scores vs JCT/fiscal notes/admin actuals)
      // moved to the PolicyEngine scorecard, which owns all external
      // comparisons; per-release history was ingested there (issue #15).
      { href: "/microcosm/datasets", label: "Cross-dataset", capability: "cross_dataset" },
      {
        href: "https://www.policyengine.org/scorecard",
        label: "External checks",
        capability: "external_checks",
        external: true,
      },
    ],
  },
  {
    label: "Releases",
    items: [
      { href: "/microcosm/staging", label: "Staging candidates", capability: "staging" },
    ],
  },
  {
    label: "Reference",
    items: [
      { href: "/microcosm/pipeline", label: "Pipeline", capability: "pipeline" },
      { href: "/microcosm/variables", label: "Variable lookup", capability: "variables" },
    ],
  },
];

export function navGroupsForCountry(
  country: Country,
  capabilities: readonly CountryCapability[] = countryCapabilities(country),
) {
  return NAV_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter(
      (item) => item.capability == null || capabilities.includes(item.capability),
    ),
  })).filter((group) => group.items.length > 0);
}

export function isActive(pathname: string, item: NavItem): boolean {
  const matches = (href: string) =>
    href === "/microcosm" ? pathname === "/microcosm" : pathname.startsWith(href);
  return matches(item.href) || (item.also ?? []).some((href) => pathname.startsWith(href));
}

// The page the reader is on, for the phone-width nav bar's location label.
// Drill-down routes that no item claims (e.g. /microcosm/targets) return
// undefined.
export function activeNavItem(
  pathname: string,
  groups: readonly { items: readonly NavItem[] }[],
): NavItem | undefined {
  return groups.flatMap((group) => group.items).find((item) => isActive(pathname, item));
}

// Pages no nav item lists, each with the capability it needs. Drill-down
// views reached from a listed page (Calibration targets, from Calibration
// fit) still belong to one capability.
const UNLISTED_PAGES: readonly NavItem[] = [
  { href: "/microcosm/targets", label: "Calibration targets", capability: "targets" },
];

function isInternal(item: NavItem): boolean {
  return !item.external && !/^https?:\/\//.test(item.href);
}

// The dashboard page at `pathname` (below the base path, as usePathname gives
// it), or undefined for a path no page claims.
export function dashboardPage(pathname: string): NavItem | undefined {
  return [...UNLISTED_PAGES, ...NAV_GROUPS.flatMap((group) => group.items)]
    .filter(isInternal)
    .find((item) => isActive(pathname, item));
}

// Whether `country` has the page at `pathname`: a page that needs a capability
// the country lacks is not its page, wherever the reader came from.
export function countryHasPage(
  country: Country,
  pathname: string,
  capabilities: readonly CountryCapability[] = countryCapabilities(country),
): boolean {
  const capability = dashboardPage(pathname)?.capability;
  return capability == null || capabilities.includes(capability);
}

// The page a country opens on: its first page in the nav. That is Calibration
// fit for a country with a Microcosm build, and Cross-dataset for a country
// registered for cross-dataset results only.
export function countryLandingPage(
  country: Country,
  capabilities: readonly CountryCapability[] = countryCapabilities(country),
): NavItem {
  return (
    navGroupsForCountry(country, capabilities)
      .flatMap((group) => group.items)
      .find(isInternal) ?? NAV_GROUPS[0].items[0]
  );
}

// `pathname` split at its first `/microcosm` segment into the base path the
// app is mounted under and the page path below it.
export function splitDashboardPath(pathname: string): { base: string; page: string } {
  const match = /\/microcosm(?=\/|$)/.exec(pathname);
  if (!match) return { base: "", page: pathname };
  return { base: pathname.slice(0, match.index), page: pathname.slice(match.index) };
}

export function navLinkAttributes(
  item: NavItem,
): { target?: "_blank"; rel?: "noopener noreferrer" } {
  const external = item.href.startsWith("https://") || item.href.startsWith("http://");
  return external ? { target: "_blank", rel: "noopener noreferrer" } : {};
}

export function navItemHref(item: NavItem, country: Country): string {
  if (item.external || /^https?:\/\//.test(item.href)) return item.href;
  const separator = item.href.includes("?") ? "&" : "?";
  return `${item.href}${separator}country=${country}`;
}

export interface CountryOption {
  value: Country;
  // "FR · France"
  label: string;
}

export interface CountryOptionGroup {
  // Null when every selectable country is in one group.
  label: string | null;
  options: CountryOption[];
}

// The Dataset selector's options, in registry order: countries with a
// Microcosm build, then countries registered for cross-dataset results only.
// One group needs no heading.
export function countrySelectorGroups(
  countries: readonly Country[] = selectableCountries(),
): CountryOptionGroup[] {
  const option = (value: Country): CountryOption => ({
    value,
    label: `${value.toUpperCase()} · ${countryRegistration(value).label}`,
  });
  const built = countries.filter((country) => !isCrossDatasetOnlyCountry(country));
  const crossDatasetOnly = countries.filter(isCrossDatasetOnlyCountry);
  if (!built.length || !crossDatasetOnly.length) {
    return countries.length ? [{ label: null, options: countries.map(option) }] : [];
  }
  return [
    { label: "Microcosm builds", options: built.map(option) },
    { label: "Cross-dataset only", options: crossDatasetOnly.map(option) },
  ];
}
