import { expect, test } from "bun:test";

import { releaseCorrection } from "./release-corrections";

const CORRECTED =
  "microcosm-nz-2026-national/microcosm-nz-2026-wave4-bb96be4-20261220T213423Z";

test("returns the correction for the exact release build", () => {
  const correction = releaseCorrection(CORRECTED);
  expect(correction).toStartWith("We're correcting three inputs to this release.");
  expect(correction).toEndWith(
    "please wait for the corrected release before using its household or benefit results.",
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
