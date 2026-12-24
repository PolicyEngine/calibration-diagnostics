import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// The views need live queries to render, so this reads their source: each must
// hand the banner the correction for the release it shows.
for (const [file, releaseId] of [
  ["microcosm-overview-view.tsx", "cal.release_id"],
  ["microcosm-targets-view.tsx", "data?.release_id"],
]) {
  test(`${file} passes its release's correction to the Provenance box`, () => {
    const source = readFileSync(join(import.meta.dir, file), "utf8");
    const banner = source.match(/<ArtifactDescriptionBanner[^>]*\/>/)?.[0] ?? "";
    expect(banner).toContain(`correction={releaseCorrection(${releaseId})}`);
  });
}
