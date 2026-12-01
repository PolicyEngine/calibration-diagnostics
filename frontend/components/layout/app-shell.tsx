"use client";

import { useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";

import { CountryNotConfiguredState } from "@/components/microcosm/country-not-configured";
import { EmptyState } from "@/components/shared/empty-state";
import { countryRegistration } from "@policyengine/calibration-tree/countries";

import { GlobalLoader } from "./global-loader";
import { useCountry, type Country } from "./country-context";
import { countryHasPage, countryLandingPage, dashboardPage, navItemHref } from "./nav-items";
import { MobileNav } from "./mobile-nav";
import { NavSidebar } from "./nav-sidebar";
import { SiteHeader } from "./site-header";
import { SiteFooter } from "./site-footer";

// The dashboard chrome, skinned to microcosm.institute. We deliberately do NOT use
// ui-kit's <DashboardShell>/<Header> here: the shell paints an opaque bg-muted
// that would hide the body's paper wash + grain, and the header read as a hard
// exit from microcosm.institute. The shell stays transparent so the site atmosphere
// (app/globals.css body::before + .site-grain) shows through, and the header /
// footer come from the microcosm.institute-style components.
//
// Below md the sidebar gives way to <MobileNav>, a one-line bar whose menu
// opens the same nav, so phone-width content keeps the full width with a 16 px
// gutter. From md up the layout is the sidebar + 24 px content padding.
//
// A URL naming a country with no configured release (?country=nz before New
// Zealand is registered) renders the not-configured state in place of the
// page, so no page loads another country's release under that code.
//
// A page that needs a capability the selected country lacks (Calibration fit
// for a country registered for cross-dataset results only, reached from a
// remembered country or an old link) is not rendered either: the shell opens
// the country's landing page instead, so the page never asks for a release
// the country will not have.
export function AppShell({ children }: { children: React.ReactNode }) {
  const { country, unconfiguredCountry } = useCountry();
  const pathname = usePathname();
  const router = useRouter();
  const pageUnavailable = unconfiguredCountry == null && !countryHasPage(country, pathname);
  const landingHref = navItemHref(countryLandingPage(country), country);
  useEffect(() => {
    if (pageUnavailable) router.replace(landingHref, { scroll: false });
  }, [landingHref, pageUnavailable, router]);
  return (
    <div className="flex h-dvh min-h-0 flex-col overflow-hidden text-foreground">
      <GlobalLoader />
      <SiteHeader />
      <MobileNav />
      <div className="flex min-h-0 flex-1">
        <aside className="hidden min-h-0 w-56 shrink-0 overflow-y-auto border-r border-border-light bg-card/50 backdrop-blur-sm md:block">
          <NavSidebar />
        </aside>
        <main className="flex min-h-0 flex-1 flex-col overflow-auto">
          <div key={unconfiguredCountry ?? country} className="flex-1 px-4 pb-6 md:px-6">
            {unconfiguredCountry != null ? (
              <CountryNotConfiguredState requested={unconfiguredCountry} />
            ) : pageUnavailable ? (
              <CountryPageUnavailableState country={country} pathname={pathname} />
            ) : (
              children
            )}
          </div>
          <SiteFooter />
        </main>
      </div>
    </div>
  );
}

// Shown for the moment before the shell's redirect lands, and to a reader
// whose browser does not follow it.
export function CountryPageUnavailableState({
  country,
  pathname,
}: {
  country: Country;
  pathname: string;
}) {
  const label = countryRegistration(country).label;
  const page = dashboardPage(pathname)?.label ?? "This page";
  const landing = countryLandingPage(country);
  return (
    <div className="pt-6">
      <EmptyState
        title={`${page} is not available for ${label}`}
        description={`Opening ${landing.label} for ${label}.`}
        actions={
          <Link
            href={navItemHref(landing, country)}
            className="rounded-md border border-border bg-card px-3 py-1.5 text-xs font-medium hover:bg-muted"
          >
            Open {landing.label}
          </Link>
        }
      />
    </div>
  );
}
