import { expect, test } from "bun:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import {
  US_V2_BUILD_MANIFEST,
  US_V2_RUN,
} from "@/lib/microcosm/test-support/us-version-2-staging-run";
import { RunInternalsPanel } from "./microcosm-staging-view";

// The gates the Candidate tab's Run internals panel shows for a build
// manifest: each one's tone and its text (name, outcome, then any failures).
function shownGates(buildManifest: Record<string, unknown>): [tone: string, text: string][] {
  const markup = renderToStaticMarkup(
    createElement(RunInternalsPanel, {
      runData: {
        available: true,
        source_repo: null,
        revision: null,
        run_id: US_V2_RUN,
        has_calibration: false,
      },
      lossValues: [],
      status: "completed",
      stage: "complete",
      huggingFaceCopyNote: null,
      buildManifest,
      artifacts: {},
      open: true,
      onOpenChange: () => {},
      zone: null,
    }),
  );
  return [
    ...markup.matchAll(/<div class="rounded-md border px-2 py-1 text-xs (pill-\w+)">(.*?)<\/div>/g),
  ].map(([, tone, content]) => [
    tone,
    // Tags go without a space in their place, so two words that run together show.
    content.replace(/<[^>]*>/g, "").replace(/\s+/g, " ").trim(),
  ]);
}

test("the US version 2 run's gate, recorded as a status, shows as passed", () => {
  expect(shownGates(US_V2_BUILD_MANIFEST)).toEqual([["pill-pos", "target_compilation passed"]]);
});

test("a gate recorded as passed true or false shows that outcome, with its failures", () => {
  expect(
    shownGates({
      gates: {
        exported_nonzero: { passed: true, stored_columns: 120 },
        critical_target_fit: { passed: false, failures: ["snap is 9% low", "ssi is 7% high"] },
      },
    }),
  ).toEqual([
    ["pill-pos", "exported_nonzero passed"],
    ["pill-neg", "critical_target_fit failed snap is 9% low; ssi is 7% high"],
  ]);
});

test("a gate whose status is failed shows as failed, with its failures", () => {
  expect(
    shownGates({ gates: { zero_support: { status: "failed", failures: ["2 targets have no records"] } } }),
  ).toEqual([["pill-neg", "zero_support failed 2 targets have no records"]]);
});

test("a gate that records no outcome is neutral", () => {
  expect(
    shownGates({
      gates: {
        calibration: { within_10pct_share: 0.9, loss: 0.02 },
        parity_gaps: 3,
        input_coverage: null,
        take_up: { passed: null, status: "" },
      },
    }),
  ).toEqual([
    ["pill-neutral", "calibration no outcome recorded"],
    ["pill-neutral", "parity_gaps no outcome recorded"],
    ["pill-neutral", "input_coverage no outcome recorded"],
    ["pill-neutral", "take_up no outcome recorded"],
  ]);
});

test("a gate that did not run, or whose two fields disagree, is neutral and shows what it records", () => {
  expect(
    shownGates({
      gates: {
        reform_smoke: { status: "skipped" },
        local_area_fit: { status: "not_applicable" },
        population: { status: "passed", passed: false, failures: ["population is 2% low"] },
        weights: { status: "failed", passed: true },
      },
    }),
  ).toEqual([
    ["pill-neutral", "reform_smoke skipped"],
    ["pill-neutral", "local_area_fit not applicable"],
    ["pill-neutral", "population status passed, passed false population is 2% low"],
    ["pill-neutral", "weights status failed, passed true"],
  ]);
});
