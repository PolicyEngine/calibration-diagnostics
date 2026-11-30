import { createHash } from "node:crypto";

import { expect, test } from "bun:test";

import {
  CrossDatasetArtifactReader,
  type CrossDatasetBundleManifest,
  type CrossDatasetFact,
  type CrossDatasetGroup,
  type SourceSummary,
} from "./artifact";
import { PUBLISHED_BELGIUM_RUN_ID, sourcePresentation } from "./presentation";
import { crossDatasetApiResponse } from "./query";

const SCHEMA = "cross_dataset.frontend_bundle.v1";
const SNAPSHOT_ID = "chronicle-test-snapshot";
const INPUT_BASIS =
  "EUROMOD totals simulated on uprated EU-SILC survey input, not administrative statistics.";
const FR_REPORT = "https://euromod-web.jrc.ec.europa.eu/sites/default/files/2026-02/Y16_CR_FR.pdf";
const BE_2025_REPORT =
  "https://euromod-web.jrc.ec.europa.eu/sites/default/files/2025-02/Y15_CR_BE_final.pdf";

function serialized(value: unknown): string {
  return `${JSON.stringify(value)}\n`;
}

function sha256(value: string): string {
  return createHash("sha256").update(value).digest("hex");
}

const BUCKETS = { within_bounds: 1, outside_bounds: 1, far_outside_bounds: 0, unavailable: 1, total: 3 };

function source(id: string, extra: Partial<SourceSummary> = {}): SourceSummary {
  return {
    source_id: id,
    label: id,
    source_type: "model_dataset_pair",
    capability_count: 3,
    result_count: 2,
    score: { covered: 2, scored: 2, relative_error_count: 2, display_score: "90", loss: "0.1" },
    performance_buckets: BUCKETS,
    capability_statuses: { evaluable_via_model: 2, unsupported_concept: 1 },
    reason_codes: { mapping_not_found: 1 },
    period_treatments: { native: 2, unsupported: 1 },
    ...extra,
  };
}

function groupCell() {
  return {
    evaluable: 2,
    scored: 2,
    relative_error_count: 2,
    display_score: "90",
    loss: "0.1",
    performance_buckets: BUCKETS,
    reason_codes: { mapping_not_found: 1 },
  };
}

// A bundle of three facts on two pages, with its page index derived from the
// rows, read through the real reader.
function bundle(runId: string, sources: SourceSummary[], rows: CrossDatasetFact[]) {
  const summary = {
    schema_version: SCHEMA,
    run_id: runId,
    snapshot_id: SNAPSHOT_ID,
    jurisdictions: ["BE"],
    fact_count: rows.length,
    matrix_complete: true,
    sources,
  };
  const groups = {
    schema_version: SCHEMA,
    run_id: runId,
    snapshot_id: SNAPSHOT_ID,
    groups: [
      {
        dimension: "ledger_source",
        key: "eurostat",
        label: "Eurostat",
        fact_count: rows.length,
        sources: Object.fromEntries(sources.map((item) => [item.source_id, groupCell()])),
      },
    ] satisfies CrossDatasetGroup[],
  };
  const pageSize = 2;
  const pageRows = [rows.slice(0, pageSize), rows.slice(pageSize)].filter((part) => part.length);
  const pages = pageRows.map((part, index) => ({
    schema_version: SCHEMA,
    run_id: runId,
    snapshot_id: SNAPSHOT_ID,
    page: index + 1,
    page_size: pageSize,
    total: rows.length,
    rows: part,
  }));
  const facet = (key: (row: CrossDatasetFact) => string) => {
    const result: Record<string, number[]> = {};
    pages.forEach((page) =>
      page.rows.forEach((row) => {
        const values = (result[key(row)] ??= []);
        if (!values.includes(page.page)) values.push(page.page);
      }),
    );
    return result;
  };
  const perSource = (field: "status" | "period_treatment" | "calibration_exposure") =>
    Object.fromEntries(
      sources.map((item) => {
        const result: Record<string, number[]> = {};
        pages.forEach((page) =>
          page.rows.forEach((row) => {
            const value = row.sources[item.source_id]?.[field] ?? "unknown";
            const values = (result[value] ??= []);
            if (!values.includes(page.page)) values.push(page.page);
          }),
        );
        return [item.source_id, result];
      }),
    );
  const index = {
    schema_version: SCHEMA,
    run_id: runId,
    snapshot_id: SNAPSHOT_ID,
    facts: Object.fromEntries(pages.flatMap((page) => page.rows.map((row) => [row.fact_key, page.page]))),
    facets: {
      ledger_source: facet((row) => row.ledger_source),
      measure: facet((row) => row.measure),
      period: facet((row) => row.observed_period),
      geography: facet((row) => row.geography_level),
      source_status: perSource("status"),
      source_period_treatment: perSource("period_treatment"),
      source_calibration_exposure: perSource("calibration_exposure"),
    },
  };
  const files: Record<string, string> = {
    "summary.json": serialized(summary),
    "groups.json": serialized(groups),
    "fact-index.json": serialized(index),
  };
  pages.forEach((page) => {
    files[`facts/${String(page.page).padStart(5, "0")}.json`] = serialized(page);
  });
  const manifest: CrossDatasetBundleManifest = {
    schema_version: SCHEMA,
    run_id: runId,
    snapshot_id: SNAPSHOT_ID,
    jurisdictions: ["BE"],
    fact_count: rows.length,
    source_ids: sources.map((item) => item.source_id),
    page_size: pageSize,
    page_count: pages.length,
    partitions: {
      summary: { path: "summary.json", sha256: sha256(files["summary.json"]) },
      groups: { path: "groups.json", sha256: sha256(files["groups.json"]) },
      fact_index: { path: "fact-index.json", sha256: sha256(files["fact-index.json"]) },
      facts: pages.map((page) => {
        const path = `facts/${String(page.page).padStart(5, "0")}.json`;
        return { page: page.page, path, count: page.rows.length, sha256: sha256(files[path]) };
      }),
    },
  };
  files["manifest.json"] = serialized(manifest);
  const reads: string[] = [];
  const reader = new CrossDatasetArtifactReader({
    readText: async (path) => {
      reads.push(path);
      const value = files[path];
      if (value == null) throw new Error(`missing ${path}`);
      return value;
    },
  });
  const api = async (query: string) => {
    const response = await crossDatasetApiResponse(`http://example.test/api?${query}`, reader);
    expect(response.status).toBe(200);
    return response.body as Record<string, unknown>;
  };
  return { reader, reads, api, files };
}

function fact(factKey: string, cells: CrossDatasetFact["sources"]): CrossDatasetFact {
  return {
    fact_key: factKey,
    label: factKey,
    ledger_source: "eurostat",
    measure: "eurostat.amount",
    unit: "eur",
    observed_period: "calendar_year:2023",
    observed_value: "100",
    geography_level: "country",
    geography_id: "BE",
    entity: "government",
    dimensions: {},
    sources: cells,
  };
}

function compared(extra: Record<string, unknown> = {}) {
  return {
    status: "evaluable_via_model",
    execution_method: "precomputed",
    period_treatment: "native",
    calibration_exposure: "out_of_sample",
    estimate: "110",
    benchmark_value: "100",
    benchmark_period: "calendar_year:2023",
    absolute_relative_error: "0.1",
    ...extra,
  };
}

const UNSUPPORTED = {
  status: "unsupported_concept",
  execution_method: "none",
  reason_code: "mapping_not_found",
  calibration_exposure: "unknown_exposure",
};

const REPORTED_PRESENTATION = {
  kind: "published_totals",
  input_basis: INPUT_BASIS,
  system_year: "2022–2025 (one row per tax-benefit system year)",
  silc_income_year: "2023",
  credit: "Figures by the JRC and the French EUROMOD national team, CC BY 4.0.",
};

test("the API withholds every summary measure of a reported-totals source, and only of one", async () => {
  // A reported-totals source whose bundle still carries its measures (one
  // built before the publisher withheld them), a Microcosm build whose
  // presentation declares no kind, and a source with no presentation.
  const { api } = bundle(
    "evaluation-eu",
    [
      source("euromod_fr2026_jrc_silc", { presentation: REPORTED_PRESENTATION }),
      source("microcosm_be", { presentation: { system_year: "2026" } }),
      source("plain"),
    ],
    [
      fact("f1", {
        euromod_fr2026_jrc_silc: compared({ estimate_source: { report_url: FR_REPORT } }),
        microcosm_be: compared(),
        plain: compared(),
      }),
      fact("f2", { euromod_fr2026_jrc_silc: UNSUPPORTED, microcosm_be: compared(), plain: UNSUPPORTED }),
      fact("f3", {
        euromod_fr2026_jrc_silc: compared({ estimate_source: { report_url: FR_REPORT } }),
        microcosm_be: UNSUPPORTED,
        plain: compared(),
      }),
    ],
  );
  const summary = (await api("view=summary")) as { sources: SourceSummary[] };
  const [reported, microcosm, plain] = summary.sources;
  expect(reported.score).toEqual({
    covered: 2,
    scored: 2,
    relative_error_count: 2,
    display_score: null,
    loss: null,
  });
  expect("performance_buckets" in reported).toBe(false);
  // Its card can link the report its figures name.
  expect(reported.presentation).toEqual({ ...REPORTED_PRESENTATION, report_url: FR_REPORT });
  for (const kept of [microcosm, plain]) {
    expect(kept.score.display_score).toBe("90");
    expect(kept.score.loss).toBe("0.1");
    expect(kept.performance_buckets).toEqual(BUCKETS);
  }
  expect(microcosm.presentation).toEqual({ system_year: "2026" });
  expect(plain.presentation).toBeUndefined();

  for (const query of ["view=groups", "view=groups&dimension=ledger_source"]) {
    const groups = (await api(query)) as { groups: CrossDatasetGroup[] };
    const cells = groups.groups[0].sources;
    expect(cells.euromod_fr2026_jrc_silc).toEqual({
      evaluable: 2,
      scored: 2,
      relative_error_count: 2,
      reason_codes: { mapping_not_found: 1 },
    });
    expect(cells.microcosm_be).toEqual(groupCell());
    expect(cells.plain).toEqual(groupCell());
  }
  const filtered = (await api("view=groups&source=euromod_fr2026_jrc_silc")) as {
    groups: CrossDatasetGroup[];
  };
  expect(Object.keys(filtered.groups[0].sources)).toEqual(["euromod_fr2026_jrc_silc"]);
  expect(filtered.groups[0].sources.euromod_fr2026_jrc_silc.display_score).toBeUndefined();

  const one = (await api("view=source&source=euromod_fr2026_jrc_silc")) as {
    source: SourceSummary;
    groups: CrossDatasetGroup[];
  };
  expect(one.source).toEqual(reported);
  expect(one.groups[0].sources.euromod_fr2026_jrc_silc.performance_buckets).toBeUndefined();
  const kept = (await api("view=source&source=microcosm_be")) as {
    source: SourceSummary;
    groups: CrossDatasetGroup[];
  };
  expect(kept.source.score.display_score).toBe("90");
  expect(kept.groups[0].sources.microcosm_be).toEqual(groupCell());

  // Figures keep their own fact-level comparison.
  const facts = (await api("view=facts")) as { rows: CrossDatasetFact[] };
  expect(facts.rows[0].sources.euromod_fr2026_jrc_silc.absolute_relative_error).toBe("0.1");
});

test("a bundle that already withholds the measures is served as published", async () => {
  const withheld = source("euromod_fr2026_jrc_silc", {
    presentation: REPORTED_PRESENTATION,
    score: { covered: 2, scored: 2, relative_error_count: 2, display_score: null, loss: null },
  });
  delete withheld.performance_buckets;
  const { api, files } = bundle(
    "evaluation-eu",
    [withheld],
    [
      fact("f1", { euromod_fr2026_jrc_silc: compared({ estimate_source: { report_url: FR_REPORT } }) }),
      fact("f2", { euromod_fr2026_jrc_silc: UNSUPPORTED }),
    ],
  );
  const summary = (await api("view=summary")) as { sources: SourceSummary[] };
  const published = JSON.parse(files["summary.json"]) as { sources: SourceSummary[] };
  // Only the report's address is added.
  expect(summary.sources[0]).toEqual({
    ...published.sources[0],
    presentation: { ...REPORTED_PRESENTATION, report_url: FR_REPORT },
  });
});

test("a reported source's report link comes from its figures only when they agree", async () => {
  const cases: [Record<string, unknown>[], string | undefined][] = [
    // Every evaluated figure on the first page holding one names one report.
    [[{ report_url: FR_REPORT }, { report_url: FR_REPORT }], FR_REPORT],
    // Two reports: the source names no single report.
    [[{ report_url: FR_REPORT }, { report_url: "https://example.test/other.pdf" }], undefined],
    // Only https addresses count.
    [[{ report_url: "http://example.test/report.pdf" }, { report_url: "javascript:alert(1)" }], undefined],
    [[{}, {}], undefined],
  ];
  for (const [estimateSources, expected] of cases) {
    const { api } = bundle(
      "evaluation-eu",
      [source("euromod_fr2026_jrc_silc", { presentation: REPORTED_PRESENTATION })],
      estimateSources.map((estimateSource, index) =>
        fact(`f${index}`, {
          euromod_fr2026_jrc_silc: compared({ estimate_source: estimateSource }),
        }),
      ),
    );
    const summary = (await api("view=summary")) as { sources: SourceSummary[] };
    expect(sourcePresentation(summary.sources[0]).report_url).toBe(expected);
  }
  // A presentation that names its report keeps it, and no fact page is read.
  const named = bundle(
    "evaluation-eu",
    [
      source("euromod_fr2026_jrc_silc", {
        presentation: { ...REPORTED_PRESENTATION, report_url: FR_REPORT },
      }),
    ],
    [fact("f1", { euromod_fr2026_jrc_silc: compared({ estimate_source: { report_url: "https://example.test/x.pdf" } }) })],
  );
  const summary = (await named.api("view=summary")) as { sources: SourceSummary[] };
  expect(sourcePresentation(summary.sources[0]).report_url).toBe(FR_REPORT);
  expect(named.reads.some((path) => path.startsWith("facts/") || path === "fact-index.json")).toBe(
    false,
  );
  // A source that is not reported totals never gets one.
  const plain = bundle(
    "evaluation-eu",
    [source("microcosm_be")],
    [fact("f1", { microcosm_be: compared({ estimate_source: { report_url: FR_REPORT } }) })],
  );
  const plainSummary = (await plain.api("view=summary")) as { sources: SourceSummary[] };
  expect(plainSummary.sources[0].presentation).toBeUndefined();
  expect(plain.reads.some((path) => path.startsWith("facts/"))).toBe(false);
});

test("an unreadable fact partition costs the summary its report link alone, until it can be read", async () => {
  const id = "euromod_fr2026_jrc_silc";
  for (const path of ["facts/00001.json", "fact-index.json"]) {
    // Missing, or with other bytes than its descriptor's SHA-256.
    for (const damaged of [undefined, "{}\n"]) {
      const { reader, reads, api, files } = bundle(
        "evaluation-eu",
        [source(id, { presentation: REPORTED_PRESENTATION }), source("plain")],
        [
          fact("f1", {
            [id]: compared({ estimate_source: { report_url: FR_REPORT } }),
            plain: compared(),
          }),
          fact("f2", { [id]: UNSUPPORTED, plain: compared() }),
        ],
      );
      const stored = files[path];
      if (damaged === undefined) delete files[path];
      else files[path] = damaged;
      // The overview and the source page need neither partition: the source
      // keeps every label and loses only the link read from its figures.
      const summary = (await api("view=summary")) as { sources: SourceSummary[] };
      expect(summary.sources[0].presentation).toEqual(REPORTED_PRESENTATION);
      expect(summary.sources[0].score).toMatchObject({ display_score: null, loss: null });
      expect("performance_buckets" in summary.sources[0]).toBe(false);
      expect(summary.sources[1].score.display_score).toBe("90");
      const one = (await api(`view=source&source=${id}`)) as { source: SourceSummary };
      expect(one.source).toEqual(summary.sources[0]);
      // The facts view still says what it cannot read.
      const facts = () =>
        crossDatasetApiResponse("http://example.test/api?view=fact&fact_key=f1", reader);
      expect(await facts()).toMatchObject({
        status: 503,
        body: { artifact_error: damaged === undefined ? "partial_artifact" : "hash_mismatch" },
      });

      // A failed read is not kept: the next request reads the partition again.
      files[path] = stored;
      const later = (await api("view=summary")) as { sources: SourceSummary[] };
      expect(sourcePresentation(later.sources[0]).report_url).toBe(FR_REPORT);
      expect((await facts()).status).toBe(200);
      // What was read is kept.
      const count = reads.filter((read) => read === path).length;
      await api("view=summary");
      await facts();
      expect(reads.filter((read) => read === path).length).toBe(count);
    }
  }
});

// The published Belgian run's EUROMOD source as its bundle gives it: no
// presentation, its measures, and a legacy cell for child benefits 2023.
const LEGACY_SOURCES = [
  source("euromod_be2025_jrc_silc", {
    score: {
      covered: 4,
      scored: 4,
      relative_error_count: 4,
      display_score: "68.57553736170152175597546835",
      loss: "0.3142446263829847824402453165",
    },
  }),
  source("microcosm_be_v04_axiom"),
];
const CHILD_BENEFIT_KEY = "ledger.aggregate_fact.v2:d6604366320f01b3dd7b64c4";
const UNEMPLOYMENT_KEY = "ledger.aggregate_fact.v2:efa9548b7a6b3f75a328d879";
const LEGACY_CELL = compared({
  calibration_exposure: "related_calibration_family",
  estimate: "7454000000.0",
  estimate_basis: "engine_simulated",
  benchmark_value: "8191000000",
  absolute_relative_error: "0.08997680380905872298864607496",
});
const LEGACY_ROWS = [
  fact(CHILD_BENEFIT_KEY, { euromod_be2025_jrc_silc: LEGACY_CELL, microcosm_be_v04_axiom: compared() }),
  fact(UNEMPLOYMENT_KEY, {
    euromod_be2025_jrc_silc: { ...LEGACY_CELL, estimate: "11706000000.0" },
    microcosm_be_v04_axiom: compared(),
  }),
  fact("ledger.aggregate_fact.v2:not-a-legacy-figure", {
    euromod_be2025_jrc_silc: UNSUPPORTED,
    microcosm_be_v04_axiom: compared(),
  }),
];

test("the API serves the published Belgian run's EUROMOD source as reported totals", async () => {
  const { api } = bundle(PUBLISHED_BELGIUM_RUN_ID, LEGACY_SOURCES, LEGACY_ROWS);
  const summary = (await api("view=summary")) as { sources: SourceSummary[] };
  const [euromod, axiom] = summary.sources;
  expect(euromod.presentation).toMatchObject({
    kind: "published_totals",
    input_basis: INPUT_BASIS,
    system_year: "2023",
    input_period: "EU-SILC 2022 (BE_2022_c1), income reference year 2021",
    silc_income_year: "2021",
    report_url: BE_2025_REPORT,
  });
  expect(euromod.score).toMatchObject({ display_score: null, loss: null, scored: 4 });
  expect("performance_buckets" in euromod).toBe(false);
  expect(axiom.score.display_score).toBe("90");
  expect(axiom.performance_buckets).toEqual(BUCKETS);

  const groups = (await api("view=groups")) as { groups: CrossDatasetGroup[] };
  expect(groups.groups[0].sources.euromod_be2025_jrc_silc).toEqual({
    evaluable: 2,
    scored: 2,
    relative_error_count: 2,
    reason_codes: { mapping_not_found: 1 },
  });
  expect(groups.groups[0].sources.microcosm_be_v04_axiom).toEqual(groupCell());

  // Each recorded figure gains the report's labels, cell and gap line.
  const facts = (await api("view=facts")) as { rows: CrossDatasetFact[] };
  const child = facts.rows.find((row) => row.fact_key === CHILD_BENEFIT_KEY)!;
  expect(child.sources.euromod_be2025_jrc_silc).toEqual({
    ...LEGACY_CELL,
    input_basis: INPUT_BASIS,
    credit: expect.stringContaining("JRC and the Belgian EUROMOD national team"),
    silc_income_year: "2021",
    policy_period: "calendar_year:2023",
    estimate_source: {
      report_url: BE_2025_REPORT,
      table: "A3.6",
      table_row: 14,
      variable: "bch_s",
      simulated: "Y",
      pdf_page: 127,
      printed_value: "7,454",
      printed_unit: "million national currency per year",
    },
    gap_tags: [],
    tag_evidence: { pdf_page: 124, source: "NBB", comments: "-" },
    external_survey_based_stated: false,
    external_scope_beyond_private_households_stated: false,
  });
  // Other sources' cells, and cells without an estimate, are as published.
  expect(child.sources.microcosm_be_v04_axiom).toEqual(compared());
  const other = facts.rows.find((row) => row.fact_key.endsWith("not-a-legacy-figure"))!;
  expect(other).toEqual(LEGACY_ROWS[2]);

  // The report flags unemployment benefits Simulated = N.
  const single = (await api(`view=fact&fact_key=${encodeURIComponent(UNEMPLOYMENT_KEY)}`)) as {
    fact: CrossDatasetFact;
  };
  expect(single.fact.sources.euromod_be2025_jrc_silc).toMatchObject({
    estimate: "11706000000.0",
    estimate_basis: "input_carried",
    estimate_source: { table: "A3.6", table_row: 20, variable: "bun", simulated: "N" },
    gap_tags: [],
    tag_evidence: { pdf_page: 125, source: "RVA", comments: "-" },
  });
});

test("the same Belgian bundle under any other run ID is served as published", async () => {
  for (const runId of ["evaluation-21bc49f29379784a9e2d4cc7", "evaluation-other"]) {
    const { api, files } = bundle(runId, LEGACY_SOURCES, LEGACY_ROWS);
    const summary = await api("view=summary");
    expect(summary).toEqual(JSON.parse(files["summary.json"]));
    const groups = await api("view=groups");
    expect(groups).toEqual(JSON.parse(files["groups.json"]));
    const facts = (await api("view=facts&page_size=250")) as { rows: CrossDatasetFact[] };
    expect(facts.rows).toEqual(LEGACY_ROWS);
    const single = (await api(`view=fact&fact_key=${encodeURIComponent(CHILD_BENEFIT_KEY)}`)) as {
      fact: CrossDatasetFact;
    };
    expect(single.fact).toEqual(LEGACY_ROWS[0]);
  }
});
