import { redirect } from "next/navigation";

import type { Country } from "@/components/layout/country-context";
import {
  countryHasPage,
  countryLandingPage,
  navItemHref,
} from "@/components/layout/nav-items";

// The landing page href a server page sends `country` to when it lacks the
// page at `pathname`, or null when the country has the page.
export function countryLandingRedirect(country: Country, pathname: string): string | null {
  if (countryHasPage(country, pathname)) return null;
  return navItemHref(countryLandingPage(country), country);
}

// Server pages call this for an explicit `?country=`: a country without the
// page is redirected (redirect() adds the base path) to its landing page.
export function redirectToCountryLanding(country: Country, pathname: string): void {
  const href = countryLandingRedirect(country, pathname);
  if (href != null) redirect(href);
}
