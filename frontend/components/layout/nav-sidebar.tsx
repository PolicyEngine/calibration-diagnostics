"use client";

import { useId } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { useCountry } from "@/components/layout/country-context";
import {
  countrySelectorGroups,
  isActive,
  navGroupsForCountry,
  navItemHref,
  navLinkAttributes,
  type CountryOption,
} from "@/components/layout/nav-items";
import {
  countryRegistration,
  isSelectableCountry,
} from "@policyengine/calibration-tree/countries";

function CountryOptions({ options }: { options: CountryOption[] }) {
  return options.map((option) => (
    <option key={option.value} value={option.value}>
      {option.label}
    </option>
  ));
}

export function NavSidebar({ onNavigate }: { onNavigate?: () => void } = {}) {
  const pathname = usePathname();
  const { country, unconfiguredCountry, setCountry } = useCountry();
  const dataset = countryRegistration(country);
  const groups = navGroupsForCountry(country);
  const selectId = useId();
  return (
    <div className="flex flex-col gap-5 py-5">
      <div className="px-3">
        {/* Labels and nav speak in the identity's mono voice (like the site's
            nav links and kickers); display and content inherit Inter. */}
        <label
          htmlFor={selectId}
          className="block font-mono text-[11px] font-medium uppercase tracking-[0.08em] text-muted-foreground"
        >
          Dataset
        </label>
        {/* A native select, so the list scales past a handful of countries
            (EU countries register one by one) and phones get their own picker. */}
        <select
          id={selectId}
          value={unconfiguredCountry == null ? country : ""}
          onChange={(event) => {
            const next = event.target.value;
            if (isSelectableCountry(next)) setCountry(next);
          }}
          className="mt-1.5 block h-8 w-full rounded-md border border-border bg-card px-2 font-mono text-xs font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          {unconfiguredCountry != null ? (
            <option value="" disabled>
              Choose a country
            </option>
          ) : null}
          {countrySelectorGroups().map((group) =>
            group.label ? (
              <optgroup key={group.label} label={group.label}>
                <CountryOptions options={group.options} />
              </optgroup>
            ) : (
              <CountryOptions key="all" options={group.options} />
            ),
          )}
        </select>
        <div className="mt-1.5 text-sm font-semibold text-foreground">
          {unconfiguredCountry != null ? "No dataset selected" : dataset.dataset_label}
        </div>
        {unconfiguredCountry == null && dataset.visibility === "public" ? (
          <div className="font-mono text-xs text-muted-foreground">{dataset.repo}</div>
        ) : null}
      </div>
      <nav className="flex flex-col gap-4 px-3">
        {groups.map((group) => (
          <div key={group.label}>
            <div className="px-3 pb-1 font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-muted-foreground/80">
              {group.label}
            </div>
            <div className="flex flex-col gap-0.5">
              {group.items.map((item) => {
                const active = isActive(pathname, item);
                return (
                  <Link
                    key={item.href}
                    href={navItemHref(item, country)}
                    {...navLinkAttributes(item)}
                    onClick={onNavigate}
                    className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 font-mono text-[13px] leading-tight transition-colors ${
                      active
                        ? "bg-primary/10 font-medium text-primary"
                        : "text-foreground/80 hover:bg-muted/60 hover:text-foreground"
                    }`}
                  >
                    {item.label}
                    {item.external ? (
                      <span aria-hidden="true" className="shrink-0 text-muted-foreground">
                        ↗
                      </span>
                    ) : null}
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>
    </div>
  );
}
