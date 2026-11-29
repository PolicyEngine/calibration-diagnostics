# Raw CPS ASEC integration overview

Status: **adapter, mappings and run wiring implemented; not yet in a published
run** (see [Blockers to a full run](#blockers-to-a-full-run))

This source is the Census Bureau's public-use Current Population Survey Annual
Social and Economic Supplement. The 2026 survey asks about income, benefits and
coverage in calendar 2025. It is a standalone dataset, not a model/dataset pair,
so the harness declares `aggregate_dataset`, a null model version, and only
direct execution. Source ID `census_cps_asec_2026`; the frontend label is
"Raw CPS ASEC 2026 (2025 income)".

The pinned release is `census-cps-asec-2026-public-use-csv@2026-07-27`. The
adapter reads the members of `asecpub26csv.zip` by streaming them from the zip;
it never extracts the archive. The release registry
(`evaluation_harness/adapters/cps_asec.py`, `RELEASES`) records every input
hash and record count:

| Input | Records | SHA-256 |
|---|---:|---|
| `asecpub26csv.zip` | | `fe819d0d2fc4470c282e76c247b8aa8b6054811619730307e9f2fe6186707d93` |
| `hhpub26.csv` | 88,026 | `e5e1ab435f0b5dbdc2ed3cc6ac672b9352e1d0470c8d2cdad16f0b3e1b1b7631` |
| `pppub26.csv` | 134,729 | `f78920699bf671cc211cb720ff8c6274392524a22138aedaf9e3954f91ba4334` |
| `asec_csv_repwgt_2026.csv` | 134,729 | `e445fab5c9ee5274a0a06c7d3b0b1ad22dd7e9279b5033b3430e305ac4abf0ad` |

The universe is the 53,344 interviewed households (`H_HHTYPE == 1` and
`HSUP_WGT > 0`) and their members. Persons join the replicate file one to one on
(`PH_SEQ`, `PPPOS`) = (`h_seq`, `PPPOS`), and take their state from the household
record (`PH_SEQ` = `H_SEQ`, `GESTFIPS`). `GESTFIPS` carries the 50 states and
DC; there are no territory records.

## Releases and the by-year plan

One source ID covers one survey release, because a frontend source carries one
dataset version.

| Survey year | Income year | Source ID | Status |
|---|---|---|---|
| 2026 | 2025 | `census_cps_asec_2026` | Integration, mappings and run wiring |
| 2025 | 2024 | `census_cps_asec_2025` | Builder and verifier only |

The 2025 release has no integration yet. Its SNAP comparison needs the FNS
monthly facts for fiscal year 2024 and October-December 2024, which Chronicle
does not carry, so its verifier checks the survey side only and cites the FNS
calendar-2024 total computed outside Chronicle. A later release adds a
`RELEASES` entry, an integration directory with its own overview, mappings and
ten-fact fixture, a `DEFAULT_SOURCE_LABELS` entry, and its run wiring.

## Sufficient statistic

The builder (`scripts/build_cps_asec_aggregates.py`) reduces the microdata to a
long zstd parquet table with one row per (entity, statistic, geography, age).
Geography is `0100000US` or `0400000USss`; age is the `A_AGE` code for the
statistics that some fact needs by age and `-1` for the all-ages rows that every
statistic has. Each row holds:

- `point`: the exact integer sum of value × full weight. The weights carry two
  implied decimals, so dollars become cents; each statistic's
  `point_denominator` (100, or 1,200 for month-weighted counts) turns it into an
  exact decimal estimate.
- `rep_0` … `rep_160`: the sums with each replicate weight (`rep_0` uses
  `pwwgt0`, the Census full-sample replicate).

National rows equal the sum of the 51 state rows; the builder asserts integer
equality for `point`. The manifest (`<parquet>.manifest.json`, schema
`evaluation_harness.cps_asec_aggregate.v1`) records the inputs, universe,
joins, statistic definitions, replicate method, row count, output hash and the
invariant checks (`HSUP_WGT` equals the reference person's `MARSUPWT` on every
household; 51 `GESTFIPS` codes; nation equals the sum of states).

| Statistic | Entity | Value per record | Grain |
|---|---|---|---|
| `HOUSEHOLDS` | household | 1 | geography |
| `SNAP_HOUSEHOLDS` | household | `HFOODSP == 1` | geography |
| `HFDVAL` | household | `HFDVAL` when `HFOODSP == 1` | geography |
| `HFDVAL_NOT_ALLOCATED` | household | `HFDVAL` with no allocation flag | geography |
| `SNAP_PERSON_MONTHS` | household | `HFOODNO × HFOODMO` (÷ 12 = average monthly persons) | geography |
| `PERSONS` | person | 1 | geography and age |
| `SS_VAL`, `UC_VAL`, `VET_VAL`, `INT_VAL`, `DIV_VAL`, `WSAL_VAL`, `SEMP_VAL`, `FRSE_VAL` | person | the amount | geography |
| `PROPRIETOR_VAL` | person | `SEMP_VAL + FRSE_VAL` | geography |
| `SSI_RECIPIENTS` | person | `SSI_VAL > 0` | geography and age |
| `NOW_CAID_YES`, `NOW_MCAID_YES`, `NOW_PCHIP_YES` | person | coverage at interview == 1 | geography |
| `MRK_YES` | person | `MRK == 1` (marketplace coverage at any time in 2025) | geography |
| `TANF_PERSON_MONTHS` | person | `PAW_MON` when `PAW_TYP` is 1 or 3 (÷ 12 = average monthly adult payees) | geography |

Household statistics use `HSUP_WGT` for the point and the reference person's
(`PERRP` 40 or 41) replicate weights for the replicates.

## Coverage

Scoring rule: a mapping is **exact** and scored when the Chronicle fact measures
the same quantity for the same period, and the only remaining difference is the
survey universe: the civilian noninstitutional household population at the
February-April 2026 interview, with income questions asked of people 15 and
older. People in institutions, people who died or left before the interview,
and that age cut are documented, not adjusted. A concept or period difference makes a
mapping **approximate**: the cell is executed and published with its estimate,
uncertainty and error, but it is not scored.

The mappings are in `integrations/census_cps_asec_2026/mappings.yaml`
(`census-cps-asec-2026-chronicle-v1`).

| Mapping | Chronicle facts | Statistic | Quality | Why |
|---|---|---|---|---|
| `census-cps-asec-snap-benefits` | FNS monthly SNAP benefits, 2025, nation and 51 states | `HFDVAL` | Exact; January scored | Calendar-2025 benefits on both sides |
| `census-cps-asec-snap-persons` | FNS monthly SNAP persons, 2025, nation and 51 states | `SNAP_PERSON_MONTHS` | Exact; January scored | Average monthly persons on both sides |
| `census-cps-asec-bea-nipa-social-security` | BEA NIPA Social Security benefits, 2025 | `SS_VAL` | Exact | Same benefit and year |
| `census-cps-asec-bea-nipa-unemployment` | BEA NIPA unemployment insurance, 2025 | `UC_VAL` | Exact | Same benefit and year |
| `census-cps-asec-bea-nipa-veterans` | BEA NIPA veterans' benefits, 2025 | `VET_VAL` | Exact | Same benefit and year |
| `census-cps-asec-bea-regional-wages-national` | BEA regional wages and salaries, 2025, United States | `WSAL_VAL` | Exact | The national row involves no state allocation |
| `census-cps-asec-bea-regional-wages-states` | BEA regional wages and salaries, 2025, 51 states | `WSAL_VAL` | Approximate | BEA counts state of work; the survey reports state of residence; no residence adjustment |
| `census-cps-asec-bea-nipa-interest` | BEA NIPA personal interest income, 2025 | `INT_VAL` | Approximate | NIPA includes imputed interest no household reports, and its persons include nonprofit institutions |
| `census-cps-asec-bea-nipa-dividends` | BEA NIPA personal dividend income, 2025 | `DIV_VAL` | Approximate | NIPA persons include nonprofit institutions, which the survey does not interview |
| `census-cps-asec-bea-nipa-nonfarm-proprietors` | BEA NIPA nonfarm proprietors' income, 2025 | `SEMP_VAL` | Approximate | NIPA applies inventory valuation and capital consumption adjustments |
| `census-cps-asec-bea-nipa-farm-proprietors` | BEA NIPA farm proprietors' income, 2025 | `FRSE_VAL` | Approximate | As for nonfarm proprietors |
| `census-cps-asec-bea-regional-proprietors` | BEA regional proprietors' income, 2025, nation and 51 states | `PROPRIETOR_VAL` | Approximate | Adjusted BEA concept; state of work |
| `census-cps-asec-pep-population` | Census population estimates, calendar 2025, nation and states by age | `PERSONS` | Approximate | Mainly civilian noninstitutional at March 2026 vs resident population at July 1, 2025 |
| `census-cps-asec-medicaid-total` | CMS total Medicaid enrollment, December 2025, states | `NOW_CAID_YES` | Approximate | December enrollment vs coverage at the 2026 interview |
| `census-cps-asec-medicaid-chip-total` | CMS total Medicaid and CHIP enrollment, December 2025, states | `NOW_MCAID_YES` | Approximate | As above |
| `census-cps-asec-chip-total` | CMS total CHIP enrollment, December 2025, states | `NOW_PCHIP_YES` | Approximate | As above |
| `census-cps-asec-aca-marketplace` | CMS marketplace effectuated enrollment, 2025, states | `MRK_YES` | Approximate | Average monthly effectuated enrollment vs coverage at any time in 2025 |
| `census-cps-asec-ssi-recipients` | SSA federal SSI recipients, December 2025, ages 18-64 and 65+ | `SSI_RECIPIENTS` | Approximate | December federal payment recipients vs anyone with SSI income in 2025 |
| `census-cps-asec-tanf-families` | ACF average monthly TANF families, fiscal 2025, nation and states | `TANF_PERSON_MONTHS` | Approximate | Families vs adult payees; fiscal vs calendar year |

The executed and scored counts on a full snapshot come from the verifier's
all-facts mode: PLACEHOLDER(unit D: executable cells, score-eligible cells and
per-mapping counts from `integrations/census_cps_asec_2026/coverage_report.json`).

The SSI mapping excludes two facts by key: the under-18 row and the all-ages
row, because the survey asks income questions of people 15 and older. Age
bounds must not split a public-use top code (`A_AGE` 80 = ages 80-84,
85 = 85+); the executor refuses such a bound, and a fact that needs one is
excluded in its mapping so it is refused at plan time instead. The calendar-2025
population bands end at 80-84 and 85+.

Chronicle families the source does not cover, and why:

| Family | Reason |
|---|---|
| FNS monthly SNAP households | A Census household is not a SNAP case; no mapping |
| FNS fiscal-year SNAP totals and averages | The monthly facts supply the calendar year; fiscal years are not native |
| FNS SNAP months outside 2025 | Outside the income year |
| SSA calendar-2024 facts (payments, Table 7.B1/7.B7 recipients, December 2024 counts) | Outside the income year |
| IRS SOI tax years 2022 and 2023 | Outside the income year; tax-unit entity |
| IRS SOI filing-season tax years 2024 and 2025 | Partial-year processing counts; tax-unit entity |
| BEA lines with no survey income item: Medicaid and Medicare benefits, rental income including imputed rent, transfer and personal income totals, taxes, outlays and saving, social insurance contributions, supplements, residence adjustment, pension contributions, employer health insurance | No ASEC counterpart |
| CMS marketplace APTC and CSR measures, premiums, plan selections | No ASEC counterpart |
| ACF TANF adult, child and total recipients; one-, two- and no-parent families | Not mapped; only total families is |
| CMS Medicaid child and adult splits | Not mapped |
| Census population estimates, Vintage 2024 and the Vintage 2025 state age bands (July 2024) | Calendar 2024 |
| ACS 2025 female population 15-44 by state | Sex dimension; the aggregate has no sex grain |
| Census 2023-vintage population projections for 2025 | Not mapped; the 2025 population estimates cover the same population |
| Census state tax collections, CBO projections, Federal Reserve household net worth, LIHEAP | No ASEC counterpart |
| Congressional districts, counties | The survey identifies states only |
| Puerto Rico and other territories | Refused by the overview's explicit state IDs; the run also excludes Guam and the US Virgin Islands |

## Period alignments

`evaluation_harness/cps_asec_alignments.py::cps_asec_source_plan` compiles both
alignment sets; the full run and `chronicle review` call it through the
overview's `alignment_policy` (`compiler: cps_asec_period_alignments`,
`income_year: 2025`), so both see the same alignments.

- FNS monthly SNAP: each state's twelve 2025 monthly benefits are summed and its
  monthly persons and households averaged. The national benchmark is the same
  arithmetic over the 51 state groups, not FNS's US Summary row, which includes
  Guam and the US Virgin Islands; the alignment metadata records the US Summary
  value and the territory difference. A group needs all twelve months. The
  January fact is the scored anchor; the other eleven months carry the same
  benchmark unscored. These alignments are validated and not semantic (the
  periods differ).
- Unadjusted period comparisons, approximate and never scored: CMS December
  2025 enrollment is compared with coverage at the interview (target
  `month:2026-03`), SSA December 2025 SSI recipients with receipt at any time in
  2025, and ACF fiscal-2025 caseloads with calendar 2025. The benchmark is the
  observed value; the metadata names the gap.

A run on a snapshot without the twelve FNS monthly months fails closed: the
run requires a score-eligible January benefit anchor for the nation and each of
the 51 states before it executes anything.

## Execution and uncertainty

Every query is a weighted sum. The estimate is the sum of the matching rows'
`point` divided by the statistic's denominator, exact to the cent. Point
estimates use `HSUP_WGT` for households and `MARSUPWT` for persons.

The standard error uses the Census successive difference replicate method with
all 160 replicate weights, about the full-sample replicate estimate
`X_0` (from `pwwgt0`), which equals the `MARSUPWT` estimate up to cent rounding:

```text
SE = sqrt((4 / 160) * sum((X_r - X_0) ** 2 for r in 1..160))
MOE90 = 1.645 * SE
```

Scores compare the point estimate with the Chronicle benchmark. The standard
error and margin of error are diagnostics shown beside the estimate; they do
not change a score.

## Interpretation boundary

The comparison measures how closely survey reports reproduce administrative
and national-accounts totals. For SNAP it measures how much of the FNS benefit
total the survey captures; it does not test a model. Only the population estimates relate to
the survey's own weighting (`used_in_imputation_or_reweighting`); every other
mapping is `external_validation`.

In the Cross-dataset page, the source's mean error and performance bar count
only score-eligible cells. Approximate and unscored aligned cells still appear
in the fact table with their estimate and error, and count toward the coverage
rate.

## Verification

The ten reviewed facts are the January 2025 FNS benefit facts for the nation
and nine states (`integrations/census_cps_asec_2026/chronicle_snapshot_fixture`).
They are not in the pinned snapshot `chronicle-7917ea815df710fb20db076b`; the
fixture manifest's `facts_origin` block names the Chronicle branch and commit
they were normalized from.

`scripts/verify_cps_asec_adapter.py --aggregates <parquet>` compiles the
monthly alignments from the 624-fact FNS fixture, classifies the ten facts (all
executable and score-eligible), executes every anchor, and checks:

| Check | Value |
|---|---:|
| National SNAP estimate, calendar 2025 | PLACEHOLDER(unit D) |
| National FNS benchmark, 51 states, calendar 2025 | PLACEHOLDER(unit D) |
| Estimate as a share of the benchmark | PLACEHOLDER(unit D) |
| National standard error | PLACEHOLDER(unit D) |
| Share of FNS dollars reported without allocation | PLACEHOLDER(unit D) |
| State estimates sum to the national estimate (integer cents) | PLACEHOLDER(unit D) |
| State benchmarks sum to the national benchmark | PLACEHOLDER(unit D) |
| Every row has a positive SE and MOE90 | PLACEHOLDER(unit D) |

`integrations/census_cps_asec_2026/verification_results.json` keeps the exact
diagnostics. `--release 2025` builds and checks the survey side only.
`--all-facts <dir>` classifies every Chronicle fact in a directory of consumer
rows, executes every executable cell, and writes
`integrations/census_cps_asec_2026/coverage_report.json`.

Rebuild and verify with:

```bash
uv run python scripts/build_cps_asec_aggregates.py \
  --release 2026 \
  --zip /path/to/asecpub26csv.zip \
  --out .artifacts/cps-asec-2026/aggregates.parquet

uv run python scripts/verify_cps_asec_adapter.py \
  --aggregates .artifacts/cps-asec-2026/aggregates.parquet
```

## Full Chronicle run

The source is optional in the US run. `--cps-asec-aggregates` adds it:

```bash
uv run --extra microcosm --extra taxcalc-cps \
  python scripts/run_full_chronicle_evaluation.py \
  --snapshot .artifacts/chronicle/<snapshot-with-fns-monthly-2025> \
  --microcosm-dataset /path/to/pinned-microcosm.h5 \
  --microcosm-calibration-diagnostics /path/to/pinned-calibration-diagnostics.json \
  --acs-pums-aggregates /path/to/pinned-acs-pums-person-age.parquet \
  --cps-asec-aggregates .artifacts/cps-asec-2026/aggregates.parquet \
  --output .artifacts/evaluations/<new-run>
```

With the flag the run checks the integration's snapshot pin, compiles the
alignments, requires the 52 January anchors, classifies every fact for five
sources, executes the CPS ASEC cells with replicate uncertainty, and adds a
`cps_asec_2026_inputs` block (aggregate manifest, interpretation, uncertainty
and alignment counts) to the run summary. Without the flag the run is
unchanged.

## Blockers to a full run

1. The Chronicle pull request that adds the FNS monthly SNAP packages for
   fiscal years 2025 and 2026 (with benefits and the US Summary rows) must
   merge.
2. caldiag's snapshot compiler must read `chronicle.consumer_fact.v5` rows;
   today it accepts only `ledger.consumer_fact.v1`.
3. A full Chronicle consumer bundle must be built from that release and
   compiled into a new snapshot.
4. The update review from `chronicle-7917ea815df710fb20db076b` to that
   snapshot must pass for every integration, after which all five integrations
   are re-pinned to it (see [the update workflow](../chronicle-update-workflow.md)).
