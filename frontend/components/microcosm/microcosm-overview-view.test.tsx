import { afterEach, expect, test } from "bun:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { apiGet } from "@/lib/api/client";
import type { MicrocosmResponse } from "@/lib/api/hooks/use-microcosm";
import {
  fmtLoss,
  MicrocosmReleaseHeader,
  MicrocosmReleaseUnavailable,
  MicrocosmVerificationCard,
} from "./microcosm-overview-view";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

test("formats normalized loss as a percentage and raw loss as a decimal", () => {
  expect(fmtLoss(0.015491, "normalized_target_loss")).toBe("1.55%");
  expect(fmtLoss(0.015491, "raw_optimizer_objective")).toBe("0.01549");
  expect(fmtLoss(0, "normalized_target_loss")).toBe("0.00%");
  expect(fmtLoss(null, "raw_optimizer_objective")).toBe("—");
});

test("keeps the release selector available without selected release data", () => {
  const markup = renderToStaticMarkup(
    createElement(MicrocosmReleaseHeader, {
      release: "unavailable-release",
      releaseOptions: [
        { value: "", label: "Current" },
        { value: "unavailable-release", label: "Unavailable release" },
        { value: "working-release", label: "Working release" },
      ],
      onReleaseChange: () => {},
    }),
  );

  expect(markup).toContain("What the data is anchored to");
  expect(markup).toContain("Release:");
  expect(markup).toContain("Unavailable release");
  expect(markup).toContain("Working release");
  // Titles and values only: the header carries no description sentence.
  expect(markup).not.toContain(
    "Select a published Microcosm release to review its calibration fit.",
  );
  expect(markup).not.toContain("View on Hugging Face");
});

test("a current build without a stored tree shows that state", async () => {
  const release = "microcosm-nz-2026-national";
  const build = "microcosm-nz-2026-wave4-bb96be4-20261220T213423Z";
  globalThis.fetch = (async () =>
    Response.json(
      {
        error: "current_build_not_stored",
        country: "nz",
        release,
        build,
        release_id: `${release}/${build}`,
        detail: `No stored calibration tree yet: ${release} · ${build}`,
      },
      { status: 409 },
    )) as unknown as typeof fetch;
  const error = await apiGet("/microcosm", { country: "nz" }).catch((caught: unknown) => caught);

  const markup = renderToStaticMarkup(createElement(MicrocosmReleaseUnavailable, { error }));

  expect(markup).toContain("No stored calibration tree yet");
  expect(markup).toContain(`${release} · ${build}`);
  expect(markup).not.toContain("Microcosm release data unavailable");
});

test("the verification card shows each group", () => {
  const data = {
    verification: {
      verdict: "failed",
      release_candidate: true,
      release: "microcosm-us-2024-national",
      build: "populace-us-2024-3b3de63-5f8ee819d241-20261216T170247Z",
      verified_at: "2026-12-16T18:00:00Z",
      groups: {
        build: {
          mode: "enforce",
          verdict: "passed",
          blocking: [],
          waived: ["target_compilation.dropped_targets"],
        },
        promotion: {
          mode: "report",
          verdict: "failed",
          blocking: ["release_comparison.national_loss"],
          waived: [],
        },
      },
    },
    verification_problem: null,
    promotion: {
      change: "promote",
      accepted_at: "2026-12-17T09:30:00Z",
      previous_current: "populace-us-2024-spm-20260915",
      forced_reason: "The release owner accepted the national loss change.",
    },
  } as unknown as MicrocosmResponse;

  const markup = renderToStaticMarkup(createElement(MicrocosmVerificationCard, { data }));

  for (const text of [
    "Verification",
    "Failed",
    "Build checks",
    "enforce · passed",
    "Promotion checks",
    "report · failed",
    "release_comparison.national_loss",
    "target_compilation.dropped_targets",
    "promote",
    "populace-us-2024-spm-20260915",
    "The release owner accepted the national loss change.",
  ]) {
    expect(markup).toContain(text);
  }
});

test("a build without a report shows No report", () => {
  const data = {
    verification: null,
    verification_problem: null,
    promotion: null,
  } as unknown as MicrocosmResponse;

  const markup = renderToStaticMarkup(createElement(MicrocosmVerificationCard, { data }));

  expect(markup).toContain("No report");
});

test("an unreadable promotion record is named on the card", () => {
  const data = {
    verification: null,
    verification_problem: null,
    promotion: null,
    promotion_problem: "Promotion record could not be read: the record names another build.",
  } as unknown as MicrocosmResponse;

  const markup = renderToStaticMarkup(createElement(MicrocosmVerificationCard, { data }));

  expect(markup).toContain("Unreadable promotion record");
  expect(markup).toContain("Promotion record could not be read: the record names another build.");
});
