import { expect, test } from "bun:test";

import { releaseCorrection } from "./release-corrections";

const CORRECTED =
  "microcosm-nz-2026-national/microcosm-nz-2026-wave4-bb96be4-20261220T213423Z";

test("returns the correction for the exact release build", () => {
  expect(releaseCorrection(CORRECTED)).toBe(
    "We're correcting three inputs to this release. Our household targets fall about 6% short: they total 1.82 million for June 2025, and we estimate 1.94 million from the 1.90 million households Stats NZ published for June 2023. Our in-work tax credit target covers July 2026 to June 2027, while we model April 2026 to March 2027. We also tested Jobseeker Support and Supported Living Payment on each person's own income, and the law counts a partner's income too. The fit figures below compare the release with its original targets, so please wait for the corrected release before using its household or benefit results.",
  );
});

test("returns nothing for any other release or build", () => {
  for (const releaseId of [
    null,
    undefined,
    "",
    "toString",
    "microcosm-nz-2026-national",
    "microcosm-nz-2026-wave4-bb96be4-20261220T213423Z",
    "microcosm-nz-2026-national/microcosm-nz-2026-preliminary-e1f08b2-20261211T014622Z",
    `${CORRECTED}-next`,
  ]) {
    expect(releaseCorrection(releaseId)).toBeNull();
  }
});
