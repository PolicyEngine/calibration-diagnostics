# Cross-dataset artifact API

> Deprecated artifact identifiers: version 1 bundles retain `ledger_source`,
> `populace_calibration_sample`, and the `populace_us_policyengine_us_2024`
> source ID; responses label those concepts Chronicle and Microcosm.

The Cross-dataset API serves immutable, jurisdiction-scoped evaluation
artifacts; an HTTP request never imports or runs a microsimulation model. Every
bundle records its explicit `jurisdictions` list, and the runner selects that
jurisdiction's source-plan registry before loading any source adapter. The
default remains `US`. A `--jurisdictions BE` run selects only the Belgium
registry, so it does not authenticate or execute any US source. Every other
country that `integrations/euromod_jrc_2026/reports.yaml` lists runs only the
standalone checkpoints given for it (see
[Standalone EUROMOD sources](#standalone-euromod-sources)).

The US registry contains Microcosm + PolicyEngine-US, Public CPS +
Tax-Calculator, Yale Tax-Data + Tax-Simulator (reconstruction), and raw 2024 ACS
PUMS. The Yale item is a byte-pinned, precomputed reconstruction checkpoint,
not official Yale output and not a claim that the underlying PUF-based run can
be reproduced from public inputs alone. The US run filters its immutable
Chronicle snapshot to US facts and explicitly excludes unsupported territory
geography IDs.

The Belgium registry always contains the two Microcosm checkpoints below and
one or more standalone checkpoints. A new Belgium run uses these three
immutable precomputed sources:

- `microcosm_be_v04_axiom` — Microcosm-BE v0.4 × Axiom rules engine. Provenance:
  Microcosm-BE: synthetic Belgian population calibrated to Belgian administrative and national-accounts targets (sums of Chronicle facts; surveys validation-only). Support records: US survey donor pool, reweighted; a Belgian donor pool is the planned upgrade.
- `microcosm_be_v04_euromod` — Microcosm-BE v0.4 × EUROMOD BE_2025. Provenance:
  Microcosm-BE: synthetic Belgian population calibrated to Belgian administrative and national-accounts targets (sums of Chronicle facts; surveys validation-only). Support records: US survey donor pool, reweighted; a Belgian donor pool is the planned upgrade.
- `euromod_be2026_jrc_silc` — EUROMOD J2.0+ on EU-SILC (JRC country report
  2026). Provenance: "EUROMOD totals simulated on uprated EU-SILC survey input,
  not administrative statistics.", then the report (JRC EUROMOD Country Report
  – Belgium 2022–2025, Annex 3) and the tables its rows use, the EU-SILC input,
  a sentence that rows the report flags Simulated = N are carried from that
  input rather than simulated, and that each total is compared with the
  Eurostat administrative total for the same concept and year. It follows
  `euromod_be2025_jrc_silc` (JRC country report 2025), whose rows were compared
  with the report's External column. See
  [JRC EUROMOD country reports 2026](#jrc-euromod-country-reports-2026).

The published Belgium run (`evaluation-f28ca06a0b0d2baf13c87f2f`, the
`latest.json` example below) predates the 2026 reports and uses
`euromod_be2025_jrc_silc`. Its checkpoint, and so its run summary, records the
Microcosm-BE text above as that source's provenance too. That text describes
the Microcosm builds, not EUROMOD on EU-SILC input, so the bundle publisher
leaves run-summary provenance out of any source whose checkpoint has no
`presentation` (see [Bundle fields](#bundle-fields)).

The two Microcosm checkpoints must describe the same Chronicle row surface,
and only they are checked against the Microcosm release's Chronicle commit and
receive its calibration-target record IDs. A standalone checkpoint (any source
ID that names neither `microcosm` nor `populace`) keeps its own row surface and
is loaded with an empty calibration-target set, so every one of its rows is
`out_of_sample`. The run summary's `microcosm_be_release` records this in
`calibration_exposure_source_ids`.

Jurisdictions are derived only from Chronicle producer evidence. UK evidence
is checked first. Belgium comes from the source package ID `belgium` or a NIS
geography vintage. A Eurostat fact whose `geo` dimension is one of BE, ES, FR,
IE, LT and NL takes that code: these six are the countries
`integrations/euromod_jrc_2026/reports.yaml` lists, and
`EUROSTAT_JURISDICTIONS` in `evaluation_harness/snapshot.py` names exactly
them (a test keeps the two equal). Every other geo code, another member state
or an aggregate such as `EU27_2020` or `EA20`, and these codes from any other
source, stay `unknown`. Unknown or foreign
comparator rows are never defaulted to a country. Each checkpoint row joins to
snapshot facts through `lineage.source_record_id`; multi-record rows use one
score-eligible anchor and a semantic alignment to the exact Chronicle sum.

`evaluation-harness chronicle snapshot --bundle` reads Chronicle consumer rows
`ledger.consumer_fact.v1` and `chronicle.consumer_fact.v2` through `v5`, with
an optional `policyengine_ledger.consumer_artifact.v1` or `v2` manifest. The
snapshot identity namespace stays `ledger.consumer_fact.v1`, so snapshots
compiled from unchanged inputs keep their IDs.

## Standalone EUROMOD sources

EUROMOD publishes, in each JRC country report's Annex 3, totals simulated on
uprated EU-SILC survey input. A standalone checkpoint carries those totals for
a country with no Microcosm build, and each total is compared with the
administrative Chronicle fact (for example Eurostat) for the same concept and
year. Run one country at a time:

```bash
uv run python scripts/run_full_chronicle_evaluation.py \
  --jurisdiction FR \
  --snapshot /path/to/chronicle-snapshot \
  --checkpoint /path/to/euromod_fr2026_jrc_silc.json \
  [--checkpoint /path/to/another-standalone-checkpoint.json] \
  --output /path/to/evaluation-run
```

`integrations/euromod_jrc_2026/reports.yaml` lists six countries: BE, ES, FR,
IE, LT and NL. Belgium runs with its Microcosm pair (below). For each of the
six with no Microcosm build (the runner's `STANDALONE_JURISDICTIONS`; a test
keeps it equal to the reports' countries without `BE`), the plan is exactly
the checkpoints given. The runner refuses any other EU member state as an
unregistered jurisdiction. No Microcosm release is read, and
`--microcosm-release-dir` is refused. Each
checkpoint must declare the run's jurisdiction and a source ID that names
neither `microcosm` nor `populace`. Every row is `out_of_sample`. The run
summary records `evaluation_scope.jurisdictions` as `[<CC>]` and, under
`precomputed_checkpoints.<source_id>`, the checkpoint's `label`, `provenance`,
`checkpoint_sha256`, row counts, and `presentation` and `benchmark_sources`
when the checkpoint has them. When any row carries a `comparison`, it also
records `row_annotations`: each such row's `comparison` object, keyed by the
row's anchor fact key. The runner then publishes and verifies the frontend
bundle.

Belgium keeps its Microcosm pair and accepts standalone checkpoints alongside
it, still with the earlier option names:

```bash
uv run python scripts/run_full_chronicle_evaluation.py \
  --jurisdictions BE \
  --snapshot /path/to/chronicle-snapshot \
  --precomputed-checkpoint /path/to/microcosm_be_v04_axiom.json \
  --precomputed-checkpoint /path/to/microcosm_be_v04_euromod.json \
  --precomputed-checkpoint integrations/euromod_jrc_2026/checkpoints/euromod_be2026_jrc_silc.json \
  --microcosm-release-dir /path/to/microcosm-be-release \
  --output /path/to/evaluation-run
```

`--jurisdiction` and `--jurisdictions`, and `--checkpoint` and
`--precomputed-checkpoint`, are the same options.

Do not pass the published run's `euromod_be2025_jrc_silc` checkpoint to a new
run: it carries no `presentation`, so the new bundle would publish that
source's summary measures and give its figures no input basis, credit or SILC
income year, and the API's own record of that source covers the published run
alone (see [How the dashboard shows these fields](#how-the-dashboard-shows-these-fields)).

### JRC EUROMOD country reports 2026

`integrations/euromod_jrc_2026/` holds the standalone EUROMOD sources for BE,
ES, FR, IE, LT and NL:

- `reports.yaml`: each country report's URL, SHA-256, input dataset, input
  period, national team and, for each tax-benefit system year, the EU-SILC
  income reference year(s) of the input that system runs on
  (`silc_income_years_by_system_year`, from the "Income reference period" row
  of the report's database tables; an empty list where the report does not
  plainly state them). The input period states every listed year as "income
  reference year 2023" or, for Ireland, "income reference period the previous
  calendar year (2023)"; the builder reads only a year directly after those
  words and requires the two to agree exactly, so the wave year ("EU-SILC
  2024") never stands in for the income year. EUROMOD J2.0+ prints the 2022 to
  2025 tax-benefit systems, and three reports say in plain words that the 2022
  system runs on an earlier input: France (its 2023 dataset, whose income year
  the report does not state plainly: section 3.5 lists twelve datasets and
  thirteen income years), Ireland (Annex 4, "Dataset For 2022 Simulations":
  IE_2023_b1, income year 2022) and Lithuania (EU-SILC 2022, income year
  2021). Ireland's tables print the previous calendar year as the income
  reference period, and its text says the income information relates to the 12
  months prior to the interview; its input period states both. The Belgian and
  Dutch reports do not say which input the Annex 3 figures of their 2022
  system rest on. A sentence about the extended database for consumption taxes
  does not count as saying so: Belgium's Table A4.2 ties BE_2023_c1, which its
  Annex 4 describes, to "the policy system of 2022" in one, the Dutch Table
  3.2 ties EU-SILC 2024 to "the policy systems of 2022-2025" in another, and
  the Irish report prints that one for both of its inputs. So the Belgian and
  Dutch input datasets name an input for the 2023–2025 systems alone. Spain's
  report lists two waves (income years 2022 and 2023) without saying which
  feeds which system. Every 2023–2025 figure therefore rests on income year
  2023 (Spain: 2022 or 2023); the 2022 figures rest on 2022 (Ireland), 2021
  (Lithuania), 2022 or 2023 (Spain) or a year the report does not plainly
  state (Belgium, France, the Netherlands). The file also holds the input basis, the
  credit and the acknowledgement text the builder writes into every
  checkpoint's `presentation`.
- `cells/<cc>.csv`: every EUROMOD cell the report prints in Annex 3 tables
  A3.1 to A3.6 (3,522 cells in all), with the row's Simulated flag, its PDF
  page, and the report's External value for the same row and year. Income-list
  totals (`ils_sic*`) print no flag; `components_simulated` records whether
  every component row under them is flagged Y.
- `mappings.yaml`: for each country, the EUROMOD amount rows that describe a
  Eurostat administrative category (`gov_10a_taxag` taxes and social
  contributions, ESSPROS periodic cash benefits), and the concept-gate
  tolerance.
- `tags.yaml`: for each mapping candidate (table, row and variable), its gap
  tags (an empty list when the report's cells, and any prose sentence
  recorded for the row, state no gap type), the report's
  Source and Comments cells for that row verbatim with the PDF page, two flags
  recording what those cells state about the report's External figure,
  optionally the tagger's one-line `note` on the cells, and, when a tag rests
  on a statement in the report's prose rather than its cells, `prose`: the
  exact sentence (line breaks joined) and its PDF page, counted from 1. Only
  Belgium's income support (`bsa_s`, table A3.6, row 9) has one: its
  `definitional` tag rests on section 4.1.2, footnote 35 (PDF page 107,
  printed page 105), "Therefore, the validation is carried out using the
  amounts and beneficiaries of regular income support only." The builder
  refuses a `tags.yaml` that lists different candidates from `mappings.yaml`,
  or an entry with a missing or unknown field.
- `checkpoints/`: the built checkpoints and `gate_report.csv`.

Rebuild them with:

```bash
uv run python scripts/build_euromod_jrc_checkpoints.py extract \
  --pdf-dir /path/to/Y16-reports [--check]
uv run python scripts/build_euromod_jrc_checkpoints.py build \
  --snapshot /path/to/chronicle-snapshot \
  --output integrations/euromod_jrc_2026/checkpoints
```

`extract` checks each PDF's SHA-256 and reads it with `pdftotext -layout` and
`scripts/jrc_euromod_annex.py`; `--check` fails if a committed cell file
differs. `build` resolves each benchmark in the snapshot by Eurostat dataset,
item code, geo and year, and needs exactly one administrative EUR fact.

A (row, year) becomes a checkpoint row only when the report prints an External
value for it and |Eurostat benchmark / External − 1| ≤ 0.10. The External
value is the report's own comparator for exactly that row, so the gate checks
that the Eurostat category describes the same concept. It never becomes a
benchmark. A candidate whose Source cell repeats another row's Source
(`external_source_repeats` in `mappings.yaml`, for example Lithuania's
`bsa00_s`, whose printed Source is the housing-allowance row's, `bho`) has an
External value that does not confirm its concept, so it stays uncompared. The
builder refuses an `external_source_repeats` that names no variable among the
same country's extracted cells.
`gate_report.csv` lists every candidate cell with its status, in the order the
gate checks them (`excluded_no_external_value`, `excluded_no_eurostat_fact`,
`excluded_external_source_mismatch`, `excluded_concept_gap`,
`excluded_total_flag_unverified`, otherwise `compared`), its ratio, its
`gap_tags` (separated by spaces; empty when the report's cells and any
recorded prose sentence state no gap type),
`tag_prose_pdf_page` and `tag_prose_text` (the prose sentence a tag rests on
and its PDF page; both empty when the tags rest on the Source and Comments
cells alone), the two `*_stated` External flags as `true` or `false`, and four
columns that label each EUROMOD figure: `input_basis` (the input-basis sentence
below), `estimate_basis`, `system_year` (the row's tax-benefit system year,
equal to `year`) and `silc_income_year` (the EU-SILC income reference year
`reports.yaml` gives for that system year, for example `2023`, `2022`
(Ireland's 2022 system), `2021` (Lithuania's 2022 system), `2022 or 2023`
(Spain) or `not stated in the report`). `estimate_basis` is
`input_carried` for report rows flagged N (carried from the uprated input, not
simulated), `engine_simulated` for rows flagged Y and for totals whose
components are all Y, and empty for a total whose components are not all Y
(status `excluded_total_flag_unverified`), so a carried row never reads as
simulated from `input_basis` alone.

Every built checkpoint's `presentation` carries `kind` (`published_totals`),
`input_basis` ("EUROMOD totals simulated on uprated EU-SILC survey input, not
administrative statistics."), `system_year`, `input_period`,
`silc_income_year` (one value when every system year has the same, `2022 or
2023` for Spain; otherwise one value per run of system years, for example
`2021 (2022 system); 2023 (2023–2025 systems)` for Lithuania and `not stated
in the report (2022 system); 2023 (2023–2025 systems)` for Belgium, France
and the Netherlands), a `credit` that
names the JRC and the country's EUROMOD national team under CC BY 4.0, says
"Reproduced from the report; we did not run EUROMOD." and lists the changes
made, and an `acknowledgement` of EUROMOD adapted from the JRC's own. The
acknowledgement speaks only of the reproduced figures ("The EUROMOD-on-EU-SILC
figures here are reproduced from the published EUROMOD Country Reports (...);
we did not run EUROMOD to produce them."), because the Belgium page also shows
figures produced by running EUROMOD on Microcosm-BE. The credit cites no DOI:
of the 2026 reports only Luxembourg's has one. The builder checks the
presentation against the adapter's `published_totals` rule before writing it.

### Checkpoint fields

Checkpoints keep the schema `microcosm_be.evaluation_source_checkpoint.v1`.
Four optional fields describe where a standalone source's numbers come from
and how each compared gap may arise. A checkpoint without them loads exactly as
before.

- `presentation` (top level): an object with any of `kind`, `input_basis`,
  `system_year`, `input_period`, `silc_income_year`, `credit` and
  `acknowledgement`, each a non-empty string, for example `{"kind":
  "published_totals", "input_basis": "EUROMOD totals simulated on uprated
  EU-SILC survey input, not administrative statistics.", "system_year":
  "2026", "input_period": "EU-SILC 2023, income reference year 2022",
  "silc_income_year": "2022", "credit": "EUROMOD J2.0+ figures published by
  the JRC and the French EUROMOD national team ... CC BY 4.0 ..."}`. `kind`
  declares what the source's figures are, from a fixed vocabulary:
  `published_totals` (EUROMOD totals reproduced from a published JRC country
  report's Annex 3, not produced by our own run) is its only value so far, and
  any other value is refused. A `published_totals` presentation must carry
  `input_basis` equal to that exact sentence, `system_year`,
  `silc_income_year` and a `credit` that names "the JRC and the <country>
  EUROMOD national team" and "CC BY 4.0"; a presentation without `kind` has
  no required field. `silc_income_year` is one value for every system year:
  a four-digit year, distinct years in order joined by " or " (`2022 or
  2023`), or `not stated in the report`; or one such value per run of system
  years, in order, without gaps, joined by "; " (`2021 (2022 system); 2023
  (2023–2025 systems)`). The value `not stated in the report` means the
  report does not plainly state the income year of the input that system year
  runs on, whether or not it names the input. The adapter matches exactly and
  refuses a trailing space or newline, or a digit that is not ASCII. It also
  refuses a `published_totals` checkpoint when a row's facts cover no calendar
  year, or one that `silc_income_year` does not name. `credit` is the source's
  attribution and licence line, shown with its figures; `acknowledgement` is
  shown once wherever the source appears. Other keys and an empty object are
  refused.
- `benchmark_sources` (top level): a non-empty list of Chronicle source-name
  roots, for example `["eurostat"]`. When present, every resolved benchmark
  fact, including those on unsupported rows, must come from a listed root and
  have `provenance_class` `administrative`; `survey_aggregate`, `model_output`
  and `census` benchmarks are refused.
- `estimate_source` (per row): the report cell behind the estimate, with all
  of these fields and no others:

  | Field | Type |
  | --- | --- |
  | `report_url` | https URL of the report |
  | `report_sha256` | exactly 64 lower-case hex characters |
  | `table` | non-empty string, for example `A3.4` |
  | `table_row` | integer, at least 1 |
  | `variable` | the EUROMOD variable code |
  | `simulated` | `Y`, `N` or `not_printed`, as the report prints it |
  | `pdf_page` | integer, at least 1 |
  | `printed_value` | the value as printed, for example `74,963` |
  | `printed_unit` | `thousand persons` or `million national currency per year` |

  `simulated` is `N` if and only if the row's `estimate_basis` is
  `input_carried`. A `thousand persons` cell needs a count row unit, and a
  currency cell a non-count unit. On a supported row, `printed_value` must be
  exactly a plain printed number (ASCII digits, optional thousands commas,
  optional decimal part and leading minus), and its value without commas times
  1,000
  (`thousand persons`) or 1,000,000 (`million national currency per year`)
  must equal the row's `estimate` exactly.

- `comparison` (per row): the row's gap tags, the report text behind them
  and two flags recording what that text states about the report's External
  figure, with all of these fields and no others:

  | Field | Type |
  | --- | --- |
  | `gap_tags` | list, possibly empty, of distinct tags from `definitional`, `coverage` and `unsourced_external` |
  | `tag_evidence` | object with `pdf_page` (integer, at least 1), `source` and `comments` (strings of at most 600 characters: the report's Source and Comments cells for the row, verbatim), optionally `note` (one line of at most 200 characters: the tagger's reading of those cells, for example "The comment is about payer numbers, not amounts."), and optionally `prose` (an object with exactly `pdf_page`, an integer of at least 1 counted from the PDF's first page, and `text`, the report's sentence as printed on one line with single spaces, at most 600 characters: a statement in the report's prose, not its cells, on which a tag rests) |
  | `external_survey_based_stated` | `true` or `false`: whether the report's Source or Comments cells state that the External figure comes from a survey |
  | `external_scope_beyond_private_households_stated` | `true` or `false`: whether those cells state that the External figure covers more than private households |

  The three tags are the only ones. `definitional` and `coverage` apply only
  when the report itself names an inclusion, exclusion, restriction or other
  scope for the External figure (`definitional` for what it counts,
  `coverage` for whom or where), in its Source or Comments text or in a prose
  sentence recorded as `prose`, so either tag needs report text in `source`,
  `comments` or `prose`. A prose tag is the report's statement, with its
  words and page, not a reading of ours. `unsourced_external`
  appears exactly when the report's Source cell is blank or `-`. An empty list
  means the report's cells, and any prose sentence recorded for the row, state
  no gap type for it, not that the report's whole text was read; no fourth
  value stands for that. The tags describe the report's own comparison; the
  Eurostat fact remains the row's only benchmark.

  A `*_stated` flag is `false` when the report's cells do not say so. It never
  means the External figure was checked and found to be administrative or
  limited to private households: an administrative agency total, such as a
  pension total, may count recipients outside private households even where
  the report says nothing about it.

For a cell the report prints with Simulated = Y, use `estimate_basis`
`engine_simulated`; for Simulated = N, the uprated EU-SILC input value, use
`input_carried`.

### Bundle fields

Each `summary.json` source carries its checkpoint's `presentation` (with
`kind`, `credit` and `acknowledgement` when the checkpoint has them) and, only
alongside `presentation`, its `provenance`. The publisher still checks any
recorded provenance, but leaves it out of a source whose checkpoint has no
`presentation`: run summaries recorded provenance for every checkpoint before
`presentation` existed, and the published Belgium run records the Microcosm-BE
text for its EUROMOD source. For a source that is not a Microcosm build and
whose checkpoint has `presentation`, the publisher refuses provenance that does
not open with `presentation.input_basis` or that mentions Microcosm, so such a
source never borrows a Microcosm build's text. The source's label comes from the checkpoint label
in the run summary unless a label is passed to the publisher; for a checkpoint
without `presentation`, a built-in label wins over the checkpoint's own, so
Belgium bundles keep "Microcosm-BE v0.4 × Axiom rules engine" where the
Belgium checkpoint builder writes "v04".

A reported-totals source, one whose checkpoint `presentation.kind` is
`published_totals` (each of its figures compared one by one, never
summarised), publishes `score.display_score` and `score.loss` as `null` in
`summary.json` and no `performance_buckets` key there; the counts (`covered`,
`scored`, `relative_error_count`) stay. Its cell in every `groups.json` group
has no `display_score`, `loss` or `performance_buckets` key. The publisher
keys this on `kind`, not on the presence of `presentation`: sources whose
checkpoints have no `presentation`, or a `presentation` without `kind` (for
example a Microcosm build that states its system year), keep all three,
including every source of the US bundle and of the published Belgium run (the
API withholds them for that run's EUROMOD source; see
[Read the API](#read-the-api)).

A cell whose estimate comes from a row with an `estimate_source` carries that
object unchanged as `estimate_source` (unsupported rows have no estimate, so
their cells carry only the row note). Every cell with an estimate from a
reported-totals source (`presentation.kind` `published_totals`) also states,
so that one fact read on its own says what its figure is and whose it is:

| Field | Type |
| --- | --- |
| `input_basis` | the source's `presentation.input_basis`, verbatim |
| `credit` | the source's `presentation.credit`, verbatim |
| `silc_income_year` | the value the source's `presentation.silc_income_year` gives for the figure's own system year, for example `2023`, `2021` for a Lithuanian 2022 figure, `2022 or 2023` for Spain, or `not stated in the report`; the publisher refuses a figure whose system year the label does not cover |
| `policy_period` | the row's tax-benefit system year as a canonical period, for example `calendar_year:2023` (a checkpoint row's period is its facts' period, and a checkpoint source states no policy period of its own) |

Such a cell keeps its `estimate_basis`, which marks a figure the report flags
N as `input_carried`.

A cell whose row has a `comparison` carries its four fields directly on the
cell: `gap_tags`, `tag_evidence` (with `note` when the tagger wrote one and
`prose` when a tag rests on the report's prose),
`external_survey_based_stated` and
`external_scope_beyond_private_households_stated`. False flags are kept, and so
is an empty `gap_tags` list: it says the report's cells, and any prose
sentence recorded for the row, state no gap type for it,
where a cell without `gap_tags` has no comparison at all. The publisher reads
them from the run summary's `row_annotations`, refuses an annotation for a fact
that is not in the bundle, and checks each one against the `comparison`
contract above. A bundle with no Microcosm source has no
`populace_calibration_sample` or `geography_populace_calibration_sample`
groups.

Rows and summaries without these optional fields are serialized as before, so
existing US, UK and Belgium runs keep their estimate bytes and run IDs, and the
checkpoint entries in an existing run's summary add nothing to its bundle.
Tests pin the US bundle's hashes and check a Belgium-shaped run (three
checkpoints with provenance, none with `presentation`) against a publisher that
reads no checkpoint entries. A Belgium re-run changes, because its standalone
source is now out of sample and recompiled snapshots classify the Eurostat
rows of all six countries in `EUROSTAT_JURISDICTIONS` by country.

### How the dashboard shows these fields

The dashboard (`frontend/lib/cross-dataset/presentation.ts` and
`fact-presentation.ts`) reads only what the API serves (see
[Read the API](#read-the-api)) and treats a source as reproduced report totals
only when its served `presentation.kind` is `published_totals`; an input basis
or a credit alone does not make one. It shows no summary measure, bucket bar or group
column for such a source, or for any source with 1 to 29 compared facts; the
card shows the count alone ("22 of 726 facts compared"), with no coverage
percentage beside it, and links to the source's facts. On those pages it
numbers no source and words differences as gaps.

Each figure of a reproduced source shows, in its fact-table cell and its
accessible label:

- the input basis, verbatim, from the cell's `input_basis` or the source's;
- for an `input_carried` figure, right after it, "Carried from the uprated
  input, not simulated (report flag N).", and the column header adds a note
  whenever the page holds such a figure;
- its two years on one line, "System year 2023 · SILC income year 2023" (a
  French 2022 figure reads "System year 2022 · SILC income year not stated
  in the report"): the system year from the cell's `policy_period` (or the
  benchmark period of a native cell), and the SILC income year from the
  cell's `silc_income_year`, else the source's
  `presentation.silc_income_year`, or "SILC income year not recorded in this
  bundle" when neither names one; the fact detail lists both
  under its periods;
- the Chronicle fact it is compared with;
- its gap tags, or "The report states no gap type" for an empty list (its
  cells, and any prose sentence recorded for it, state none), and
  nothing when the cell has no `gap_tags` (no comparison); a list holding
  anything but the three tags shows nothing at all, neither tags nor "no gap
  type", nor the report's cells beneath them;
- "The report states its external figure ..." for a `*_stated` flag that is
  `true`; the fact detail lists both flags as "Yes" or "Not stated";
- a short credit cut from the full one: "JRC and the French EUROMOD national
  team, CC BY 4.0".

The column header, the source card and the fact detail show the full credit,
with "CC BY 4.0" linked to <https://creativecommons.org/licenses/by/4.0/> and
the report's title linked to the report when an https address is known (a
figure's `estimate_source.report_url`, or the source's
`presentation.report_url`, which the API serves from its figures). The fact
detail also shows the tagger's `tag_evidence.note` under the report's Source
and Comments cells, and, when a tag rests on the report's prose, that sentence
as the report's own words with its page: "The report states: “…” (PDF page
107)".

The published Belgium run (`evaluation-f28ca06a0b0d2baf13c87f2f`) gives
`euromod_be2025_jrc_silc` no `presentation`, and its bytes stay as published.
The API (`frontend/lib/cross-dataset/presentation.ts` and `resolve.ts`)
supplies that source, keyed on both the run ID and the source ID and only
while its bundle has no `presentation`, with `kind` `published_totals`, the
input-basis sentence above, system year 2023, input period EU-SILC 2022
(BE_2022_c1) with income reference year 2021, a credit naming the JRC and the
Belgian EUROMOD national team for the 2025 report (EUROMOD Country Report –
Belgium 2021–2024) and that report's address. Any other run ID, including
the unpublished fixture run, gets none of it. The system year comes from the
source's checkpoint builder, whose four compared JRC rows are all
`*_euromod_2023`; the input period from the report's Table 3.1 (PDF page 97:
"SILC 2022 - Income Year 2021"); the address from the Chronicle package
manifest of that report. The API also gives each of the four compared figures
the report record a 2026 cell carries: `input_basis`, `credit`,
`silc_income_year` 2021, `policy_period` `calendar_year:2023`, its
`estimate_source` (table A3.4 rows 1 and 4, `tin_s` and `tscee_s`, printed on
PDF page 120; table A3.6 rows 14 and 20, `bch_s` and `bun`, printed on PDF
page 127), and `gap_tags` with `tag_evidence` read by the rules of
`tags.yaml`: each row's Source cell names only its producer (NBB on PDF pages
118 and 124, RVA on PDF page 125) and its Comments cell is blank, so each
reads "The report states no gap type". The report flags `bun` Simulated N, so
the API serves that figure with `estimate_basis` `input_carried`. The
dashboard's own record (`LEGACY_SOURCES` in `presentation.ts`) supplies that
marking, not the published bundle: the bundle's cell says `engine_simulated`
and stays as published, so a reader who takes this fact from the public
dataset instead of the API sees `engine_simulated`.

## Publish frontend partitions

After a full evaluation run, publish the web partitions from the same pinned
Chronicle snapshot and content-addressed evaluation artifact:

```bash
uv run python scripts/publish_cross_dataset_frontend_bundle.py \
  --snapshot /path/to/chronicle-snapshot \
  --run /path/to/evaluation-run \
  --output /path/to/evaluation-run/frontend
```

`scripts/run_full_chronicle_evaluation.py` performs this step automatically for
new runs. The publisher verifies the snapshot and every hash in the evaluation
run before writing. It emits a manifest, summary and group partitions, a fact
index, and bounded fact pages. Every partition carries the immutable run and
snapshot IDs and has a SHA-256 recorded in the manifest.

## Publish a bundle to Hugging Face

Publish the verified bundle to the
[`policyengine/microcosm-evaluation`](https://huggingface.co/datasets/policyengine/microcosm-evaluation)
dataset with one command. It reproduces the layout of the Belgium bundle
referenced below:

```bash
export HF_TOKEN=...   # or HUGGINGFACE_TOKEN; a write token for the dataset
uv run --extra publish python scripts/publish_evaluation_bundle_to_hf.py \
  --bundle /path/to/evaluation-run/frontend \
  --jurisdiction BE
```

Options: `--repo <owner/name>` targets another dataset, `--dry-run` verifies the
bundle and prints the upload plan without any network call (and without the
`publish` extra or a token), and `--no-latest` leaves the country's pointer
alone. The dataset layout is:

```text
<cc>/<run_id>/frontend/{manifest,summary,groups,fact-index}.json
<cc>/<run_id>/frontend/facts/NNNNN.json
<cc>/latest.json
```

`<cc>` is the dashboard country code: the lower-case jurisdiction (`us`, `uk`,
`be`, `es`, `fr`, ...), with `GB`-coded bundles published under `uk`. The
command:

1. verifies the bundle locally: `schema_version` must be
   `cross_dataset.frontend_bundle.v1`, the manifest's `jurisdictions` must
   contain `--jurisdiction`, every listed partition must match its recorded
   SHA-256, and every partition must carry the manifest's run and snapshot IDs;
2. compares the bundle with `<cc>/<run_id>/frontend/` on the Hub. Files that
   already exist with the same size and content are skipped, so a re-run is a
   no-op. A file that differs under an existing run ID aborts the publish
   before anything is uploaded: run directories are immutable;
3. uploads the missing files and, unless `--no-latest`, writes
   `<cc>/latest.json` in one commit:

   ```json
   {
    "schema_version": 1,
    "jurisdiction": "BE",
    "run_id": "evaluation-f28ca06a0b0d2baf13c87f2f",
    "snapshot_id": "chronicle-82b574e3a8526ce0718ad08d",
    "base_path": "be/evaluation-f28ca06a0b0d2baf13c87f2f/frontend/"
   }
   ```

4. re-downloads `manifest.json` and `summary.json` (and `latest.json` when
   written) through the public resolve URL, exactly as the dashboard reads
   them, and checks their hashes against the local bundle;
5. prints the variable to set for the dashboard, for example
   `CROSS_DATASET_ARTIFACT_BASE_URL_BE=https://huggingface.co/datasets/policyengine/microcosm-evaluation/resolve/main/be/<run_id>/frontend/`.

The token is read only from `HF_TOKEN` or `HUGGINGFACE_TOKEN`; the script never
reads a keychain or a cached login. Files in the bundle directory that the
manifest does not list are reported and never uploaded.

## Configure the application

Configure at most one local directory or remote base URL for each country. The
unsuffixed variables remain the US configuration so existing deployments keep
working; every other country uses its upper-case country-code suffix:

| Country | Local bundle | Remote bundle | Optional pinned run |
| --- | --- | --- | --- |
| US | `CROSS_DATASET_ARTIFACT_DIR` | `CROSS_DATASET_ARTIFACT_BASE_URL` | `CROSS_DATASET_EXPECTED_RUN_ID` |
| UK | `CROSS_DATASET_ARTIFACT_DIR_UK` | `CROSS_DATASET_ARTIFACT_BASE_URL_UK` | `CROSS_DATASET_EXPECTED_RUN_ID_UK` |
| Belgium | `CROSS_DATASET_ARTIFACT_DIR_BE` | `CROSS_DATASET_ARTIFACT_BASE_URL_BE` | `CROSS_DATASET_EXPECTED_RUN_ID_BE` |
| Spain | `CROSS_DATASET_ARTIFACT_DIR_ES` | `CROSS_DATASET_ARTIFACT_BASE_URL_ES` | `CROSS_DATASET_EXPECTED_RUN_ID_ES` |
| France | `CROSS_DATASET_ARTIFACT_DIR_FR` | `CROSS_DATASET_ARTIFACT_BASE_URL_FR` | `CROSS_DATASET_EXPECTED_RUN_ID_FR` |
| Ireland | `CROSS_DATASET_ARTIFACT_DIR_IE` | `CROSS_DATASET_ARTIFACT_BASE_URL_IE` | `CROSS_DATASET_EXPECTED_RUN_ID_IE` |
| Lithuania | `CROSS_DATASET_ARTIFACT_DIR_LT` | `CROSS_DATASET_ARTIFACT_BASE_URL_LT` | `CROSS_DATASET_EXPECTED_RUN_ID_LT` |
| Netherlands | `CROSS_DATASET_ARTIFACT_DIR_NL` | `CROSS_DATASET_ARTIFACT_BASE_URL_NL` | `CROSS_DATASET_EXPECTED_RUN_ID_NL` |

The table lists the six EU countries in country-code order. A country's page also
needs the country's dashboard registration with the `cross_dataset`
capability, and the runner evaluates only the six. A standalone bundle's
jurisdiction is the country's Eurostat geo code.

Setting both the directory and URL for the same country is invalid. Configuring
different countries at the same time is valid. If neither location is set for
the selected country, the application process still starts, but that country's
Cross-dataset page is unavailable and its API returns HTTP 503 naming the
applicable variables.

For a bundle on the local filesystem, set `CROSS_DATASET_ARTIFACT_DIR` to the
generated frontend bundle directory. `CROSS_DATASET_EXPECTED_RUN_ID` is
optional and rejects a bundle whose content-addressed run ID does not match:

```bash
export CROSS_DATASET_ARTIFACT_DIR=/path/to/evaluation-run/frontend
export CROSS_DATASET_EXPECTED_RUN_ID=evaluation-...
make dev
```

For a remotely hosted bundle, set `CROSS_DATASET_ARTIFACT_BASE_URL` to the
HTTP(S) directory containing the same files before starting the application:

```bash
export CROSS_DATASET_ARTIFACT_BASE_URL=https://example.org/evaluation-run/frontend/
make dev
```

A bundle published with `scripts/publish_evaluation_bundle_to_hf.py` is
selected with the base URL the command prints; `<cc>/latest.json` on the
dataset names the current run. For the published Belgium bundle:

```bash
export CROSS_DATASET_ARTIFACT_BASE_URL_BE=https://huggingface.co/datasets/policyengine/microcosm-evaluation/resolve/main/be/evaluation-f28ca06a0b0d2baf13c87f2f/frontend/
make dev
```

A missing, stale, partial, malformed, or hash-mismatched bundle returns HTTP
503 rather than serving mixed results. The API also verifies the selected
country against the manifest and fails closed on a mismatch: US requires `US`,
Belgium requires `BE`, UK accepts either `UK` or `GB`, and every other country
requires its upper-case code or a registered alias.

## Read the API

`GET /api/microcosm/cross-dataset` accepts `country=us|uk|be|es|fr|ie|lt|nl`
(default `us` when absent; any other value is the 404 not-configured response
described in
[the request contract](spec-driven-countries.md#requests-for-a-country)) and
these views:

- `view=summary` (default): source-level score, coverage, capability statuses,
  unsupported reasons, period treatments, and target-performance buckets.
- `view=groups`: groups by `ledger_source`, `concept`, observed `period`,
  `geography`, `period_treatment`, or `calibration_exposure`; optional
  `dimension` and `source` filters.
- `view=source&source=...`: one source and its group results.
- `view=facts`: paginated facts, with optional `source`, `status`,
  `ledger_source`, `measure`, `period`, `geography`, `period_treatment`,
  `calibration_exposure`, and `search` filters. Source-specific filters require
  `source`.
- `view=fact&fact_key=...`: one Chronicle observation and its sparse source cells,
  including capability, mapping, estimate, benchmark, error, period treatment,
  calibration exposure, alignment provenance, and dataset uncertainty where
  applicable.

Fact filters use the bundle's page index to fetch only candidate partitions.
The API never sends the entire Chronicle catalog to the browser.

The page's headline error is `score.loss × 100`: the arithmetic mean across
individual comparable facts of `min(abs(estimate / benchmark - 1), 1)`. Thus
each fact contributes at most 100% error, facts are not first averaged into
families, and lower is better. Zero-valued benchmarks remain evaluated but do
not enter this relative-error mean; `relative_error_count` is the exact
denominator shown by the page. The legacy inverse `display_score` remains in
the artifact for compatibility but is not presented as a score out of 100. A
reported-totals source (`presentation.kind` `published_totals`) carries
neither measure (both are `null`) and no performance buckets; see
[Bundle fields](#bundle-fields).

The API serves each bundle resolved, without changing its bytes. It first
resolves each source's presentation: the bundle's own `presentation`, else the
dashboard's record for the published Belgium run (see
[How the dashboard shows these fields](#how-the-dashboard-shows-these-fields)).
For every source whose resolved `kind` is `published_totals`, the summary,
groups and source views serve `display_score` and `loss` as `null` and no
`performance_buckets`, in the summary and in every group cell, even when a
bundle carries them. Such a source's `presentation` gains `report_url` when it
names none and its evaluated figures on the first fact page holding one name a
single https report address. A fact index or fact page that cannot be read
costs such a source that address alone: the API serves its summary without
`report_url` and reads the partition again on the next request. The facts and
fact views add the dashboard's figure records to the published Belgium run's
cells.

The performance bars are computed while publishing the immutable artifact,
not inferred from the aggregate error in the browser. Every fact is assigned
to exactly one display bucket: green for absolute relative error at or below
10%, yellow for error above 10% through 25%, red for error above 25%, and dark
gray when no comparable relative error exists (including unmapped facts). A
reported-totals source publishes no buckets, in `summary.json` or in any
group.

The performance section's Sample selector is defined once from the Microcosm
capability rows. `in_sample` is the union of Chronicle facts marked
`direct_calibration_target` across the run's Microcosm sources;
`out_of_sample` is its complement in that jurisdiction's fact catalog. With the
single US Microcosm source this is byte-for-byte the former rule; Belgium uses
the union of its Axiom and EUROMOD Microcosm source rows. The publisher
materializes both sets, and their geography intersections, for every source.
Selecting a sample therefore scores all models and standalone datasets against
the same facts rather than applying each source's own calibration-exposure
labels. A run with no Microcosm source, such as a standalone EUROMOD country,
has no calibration sample, so its bundle has no sample groups.
