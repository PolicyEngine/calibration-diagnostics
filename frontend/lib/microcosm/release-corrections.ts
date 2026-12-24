// Corrections to published releases, shown above the release's own description.
// A published build's files never change, so a correction found after
// publication goes here, under the exact release and build it applies to.
// Later builds of the same release don't inherit it.
const RELEASE_CORRECTIONS: Readonly<Record<string, string>> = {
  "microcosm-nz-2026-national/microcosm-nz-2026-wave4-bb96be4-20261220T213423Z":
    "We're correcting three inputs to this release. Our household targets fall about 10% short of Stats NZ's estimate for June 2025 (1.82 million against 2.04 million). Our in-work tax credit target covers July 2026 to June 2027, while we model April 2026 to March 2027. We also tested Jobseeker Support and Supported Living Payment on each person's own income, and the law counts a partner's income too. The fit figures below compare the release with its original targets, so please wait for the corrected release before using its household or benefit results.",
};

/** The correction for a `<release>/<build>`, or null when it has none. */
export function releaseCorrection(releaseId?: string | null): string | null {
  if (!releaseId || !Object.hasOwn(RELEASE_CORRECTIONS, releaseId)) return null;
  return RELEASE_CORRECTIONS[releaseId];
}
