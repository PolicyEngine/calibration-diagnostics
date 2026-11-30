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

The 2025 release has no integration yet. Its SNAP comparison needs the twelve
FNS monthly facts for calendar 2024. Chronicle carries no fiscal-2024 monthly
package, so January-September 2024 are missing; October-December 2024 come from
the fiscal-2025 package (Chronicle pull request #452). Its verifier therefore
checks the survey side only and cites the FNS calendar-2024 total computed
outside Chronicle. A later release adds a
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

The runner (`CPSASECRunner`) refuses a manifest that does not describe the
pinned release and the adapter's own statistics: its schema, release, source
ID and dataset version must match the registry; the zip's SHA-256 and each
member's filename, SHA-256 and record count must equal the `RELEASES` record;
its statistic definitions must equal `STATISTICS`; and its output hash and row
count must match the parquet. Execution takes each statistic's
`point_denominator` and age grain from `STATISTICS`, not from the manifest.

| Statistic | Entity | Value per record | Grain |
|---|---|---|---|
| `HOUSEHOLDS` | household | 1 | geography |
| `SNAP_HOUSEHOLDS` | household | `HFOODSP == 1` | geography |
| `HFDVAL` | household | `HFDVAL` when `HFOODSP == 1` | geography |
| `HFDVAL_NOT_ALLOCATED` | household | `HFDVAL` with no allocation flag | geography |
| `SNAP_PERSON_MONTHS` | household | `HFOODNO × HFOODMO` (÷ 12 = average monthly persons, assuming each covered person was covered in every month of receipt) | geography |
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
and that age cut are documented, not adjusted. A concept, construction or
period difference makes a mapping **approximate**: the cell is executed and
published with its estimate, uncertainty and error, but it is not scored. SNAP
persons is the construction case (see [SNAP persons](#snap-persons)).

The mappings are in `integrations/census_cps_asec_2026/mappings.yaml`
(`census-cps-asec-2026-chronicle-v1`).

| Mapping | Chronicle facts | Statistic | Quality | Why |
|---|---|---|---|---|
| `census-cps-asec-snap-benefits` | FNS monthly SNAP benefits, 2025, nation and 51 states | `HFDVAL` | Exact; January scored | Calendar-2025 benefits on both sides |
| `census-cps-asec-snap-persons` | FNS monthly SNAP persons, 2025, nation and 51 states | `SNAP_PERSON_MONTHS` | Approximate; executed, never scored | Average monthly participants in calendar 2025 on both sides, but the survey side assumes each covered person was covered in every month of receipt; see [SNAP persons](#snap-persons) |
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

### SNAP persons

The survey records how many household members were covered by SNAP
(`HFOODNO`) and in how many months of 2025 the household received it
(`HFOODMO`). The aggregate takes `HFOODNO × HFOODMO / 12` as the household's
average monthly participants. That assumes each covered person was covered in
every month of receipt, so a member covered for fewer months than the
household, for example after joining or leaving it during the year, is
credited with all of them. Both sides measure average monthly participants for
calendar 2025, but this is a construction difference within the survey
universe, not a universe difference, so the mapping is approximate.

Its cells are aligned like the benefit cells (twelve months required, January
anchor) and executed, and the fact table shows them with their estimate,
uncertainty and error, but none is scored. A full run still requires every
persons group to be complete (see [Period alignments](#period-alignments)).
The verifier's mapping note and the mapping's comment in `mappings.yaml` say
the same.

### Executed and scored counts

The executed and scored counts come from the verifier's all-facts mode
(`integrations/census_cps_asec_2026/coverage_report.json`, summarized in
`coverage_report.md`). It ran on 13,401 US facts assembled for this work, not
on a compiled snapshot, and they cover part of Chronicle: 57 of the 116 US
source packages on Chronicle main 13294b93. The inputs are the 62 package
builds saved from main (55 packages, some built for two years), the two FNS
monthly SNAP packages from Chronicle pull request #452 (fiscal 2025 and 2026,
which replace main's older fiscal-2025 build), and the Vintage 2025 national
population estimates by age.

The run omits 51 packages from sources no mapping selects. They would change
only the uncovered counts: ACS 1-year tables (12), ACS 5-year county tables
(7), the ACS S0101 district table and the 2023 ACS female 15-44 table; IRS SOI
county (2), congressional district (2), filing-season (5) and historic Table 2
(6) packages; CMS Medicare trustees reports (2) and National Health Expenditure
tables (2); ED Federal Student Aid tables (6); JCT (3); ICI; and KFF. It also
omits eight packages from sources a mapping selects:

- Census population estimates. The Vintage 2024 state ages, the 2024 county
  estimates and the Vintage 2025 state age bands hold calendar-2024 facts, so
  they would add only uncovered facts. The Vintage 2025 state age-sex package
  would add up to 918 executable, approximate, unscored state-by-age population
  cells. The two Vintage 2025 state packages each peak at about 1.1 GB to
  build and were not built for this run.
- CMS marketplace. Effectuated enrollment for 2022 and the three open-enrollment
  state-level packages would add only uncovered facts: another year, or plan
  selections and APTC consumers, which no mapping selects.

After the run drops 154 Guam and US Virgin Islands facts, 1,636 of the 13,247
classified facts execute and 56 are score-eligible: the 52 January benefit
anchors and the national Social Security, unemployment insurance, veterans'
benefits and wages cells. The 52 January persons anchors execute but are not
scored, because the persons mapping is approximate. The 1,636
executable cells include 1,144 repeat months, the eleven non-January months of
each of the 104 FNS benefit and persons groups, which carry their anchor's
estimate and benchmark, so the 1,636 cells make 492 distinct comparisons. The
dashboard's evaluated-facts rate counts
the repeat months as covered. No executable cell raises, and none of the 20
age-bounded cells splits a top code. Four cells estimate zero because no sample
record matches: CHIP enrollment in Ohio and TANF families in Indiana, Montana
and Wyoming.

| Mapping | Executed | Score-eligible | Estimate / benchmark |
|---|---:|---:|---:|
| `census-cps-asec-snap-benefits` | 624 | 52 | 0.449 |
| `census-cps-asec-snap-persons` | 624 | 0 | 0.507 |
| `census-cps-asec-bea-nipa-social-security` | 1 | 1 | 0.850 |
| `census-cps-asec-bea-nipa-unemployment` | 1 | 1 | 0.639 |
| `census-cps-asec-bea-nipa-veterans` | 1 | 1 | 0.572 |
| `census-cps-asec-bea-regional-wages-national` | 1 | 1 | 0.973 |
| `census-cps-asec-bea-regional-wages-states` | 51 | 0 | 0.973 (51 states summed) |
| `census-cps-asec-bea-nipa-interest` | 1 | 0 | 0.391 |
| `census-cps-asec-bea-nipa-dividends` | 1 | 0 | 0.133 |
| `census-cps-asec-bea-nipa-nonfarm-proprietors` | 1 | 0 | 0.309 |
| `census-cps-asec-bea-nipa-farm-proprietors` | 1 | 0 | 0.740 |
| `census-cps-asec-bea-regional-proprietors` | 52 | 0 | 0.322 |
| `census-cps-asec-pep-population` | 19 | 0 | 0.991 |
| `census-cps-asec-medicaid-total` | 51 | 0 | 0.779 (51 states summed) |
| `census-cps-asec-medicaid-chip-total` | 51 | 0 | 0.737 (51 states summed) |
| `census-cps-asec-chip-total` | 51 | 0 | 0.241 (51 states summed) |
| `census-cps-asec-aca-marketplace` | 51 | 0 | 0.645 (51 states summed) |
| `census-cps-asec-ssi-recipients` | 2 | 0 | 0.737 (65+); 1.012 (18-64) |
| `census-cps-asec-tanf-families` | 52 | 0 | 0.818 |

The ratio is for the nation, all ages, unless noted; for SNAP it is the
January anchor against the calendar-2025 benchmark.

The SSI mapping excludes two facts by key: the under-18 row and the all-ages
row, because the survey asks income questions of people 15 and older. Age
bounds must not split a public-use top code (`A_AGE` 80 = ages 80-84,
85 = 85+). The executor takes a code whole or not at all: the bounds must be
true for every age the code covers, and then the code is selected, or false
for every one. For code 80 that means each age 80-84, and for code 85 every
whole age 85 and over, so `age >= 90`, `age <= 130` and `age != 131` all
split 85+. For the open code it tests age 85 and the whole ages at and next
to each number the bounds compare against, the only places a bound's answer
can change. The executor refuses a bound that splits a code, or that is not a
finite number, and a fact that needs one is excluded in its mapping so it is
refused at plan time instead. The calendar-2025 population bands end at 80-84
and 85+.

Chronicle families the source does not cover, and why:

| Family | Reason |
|---|---|
| FNS monthly SNAP households | A Census household is not a SNAP case; no mapping |
| FNS fiscal-year SNAP totals and averages | The monthly facts supply the calendar year; fiscal years are not native |
| FNS SNAP months outside 2025 | Outside the income year |
| SSA calendar-2024 facts (payments, Table 7.B1/7.B7 recipients, December 2024 counts) | Outside the income year |
| ACS 2024 tables: S0101 age and sex, S1501 educational attainment, B01001 female 15-44 | Outside the income year |
| BEA NIPA and regional lines for 2018, 2023 and 2024 | Outside the income year |
| CMS Medicaid and CHIP enrollment, December 2024 | Outside the income year |
| ACF TANF caseloads, fiscal 2024 | Outside the income year |
| ACF TANF cash assistance expenditures, fiscal 2024 | No ASEC counterpart (program spending); also outside the income year |
| IRS SOI tax years 2022 and 2023 | Outside the income year; tax-unit entity |
| IRS SOI filing-season tax years 2024 and 2025 | Not in this run; partial-year processing counts with a tax-unit entity would leave them uncovered |
| BEA lines with no survey income item: Medicaid and Medicare benefits, rental income including imputed rent, transfer and personal income totals, taxes, outlays and saving, social insurance contributions, supplements, residence adjustment, pension contributions, employer health insurance | No ASEC counterpart |
| CMS marketplace APTC and CSR measures, premiums, plan selections | No ASEC counterpart |
| ACF TANF adult, child and total recipients; one-, two- and no-parent families | Not mapped; only total families is |
| CMS Medicaid child and adult splits | Not mapped |
| Census population estimates for 2024 (the Vintage 2024 national rows in this run) | Calendar 2024 |
| ACS 2025 female population 15-44 by state | Sex dimension; the aggregate has no sex grain |
| Census 2023-vintage population projections for 2025 | Not mapped; the 2025 population estimates cover the same population |
| Census state tax collections, CBO projections, Federal Reserve household net worth, LIHEAP | No ASEC counterpart |
| Congressional districts, counties | The survey identifies states only |
| Puerto Rico and other territories | Refused by the overview's explicit state IDs; the run also excludes Guam and the US Virgin Islands |

The table names families. `coverage_report.json` counts every uncovered fact
by source, status and reason (`uncovered_by_source_and_reason`) and by source,
measure, status and reason (`uncovered_by_measure_and_reason`). Both tables
hold counts, not fact keys, and one source and measure can fall under more
than one reason, so the report does not give the reason for an individual
fact.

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
  January fact is the group's anchor, scored for benefits but not for persons,
  whose mapping is approximate; the other eleven months carry the same
  benchmark unscored. These alignments are validated and not semantic (the
  periods differ).
- Unadjusted period comparisons, approximate and never scored: CMS December
  2025 enrollment is compared with coverage at the interview (target
  `month:2026-03`), SSA December 2025 SSI recipients with receipt at any time in
  2025, and ACF fiscal-2025 caseloads with calendar 2025. The benchmark is the
  observed value; the metadata names the gap. The fact page says so, for
  example: "The comparison sets the December 2025 value, unadjusted, against
  the survey period March 2026." In `coverage_report.md` the comparison column
  for these rows names the survey period compared.

A run on a snapshot without the twelve FNS monthly months fails closed. Before
it executes anything, the run requires a January anchor for both SNAP benefits
and SNAP persons, for the nation and each of the 51 states: each must be
executable, be its group's declared anchor and carry its calendar-year
benchmark, and a benefits anchor must also be score-eligible. A state missing
any 2025 month of either measure has no such anchor, and neither has the
nation, which needs its own twelve months and all 51 complete state groups.
The verifier's `--all-facts` mode and `chronicle review`, for the candidate
snapshot, apply the same check through the same function
(`require_cps_asec_snap_anchors` in `evaluation_harness/cps_asec_alignments.py`),
so a review fails on a candidate the run would refuse. The review does not
apply it to the baseline snapshot, which may predate the monthly facts.

## Execution and uncertainty

Every query is a weighted sum. The estimate is the sum of the matching rows'
`point` divided by the statistic's denominator, exact to the cent. Point
estimates use `HSUP_WGT` for households and `MARSUPWT` for persons.

The standard error uses the Census successive difference replicate method with
all 160 replicate weights, about the full-sample replicate estimate `X_0`.
`X_0` is built from `pwwgt0`, which equals the full weight (`MARSUPWT` or
`HSUP_WGT`) / 100 up to cent rounding of each weight, so `X_0` is close to but
not identical with the point estimate:

```text
SE = sqrt((4 / 160) * sum((X_r - X_0) ** 2 for r in 1..160))
MOE90 = 1.645 * SE
```

Scores compare the point estimate with the Chronicle benchmark. The standard
error and margin of error are diagnostics shown beside the estimate; they do
not change a score.

The population cells for ages 0-4 and 5-9 report a standard error of 0.00
(zero to the two decimals reported). The likely reason is inferred, not
tested: the survey weights are controlled to population totals by age, so
every replicate reproduces nearly the same count.

## Interpretation boundary

The comparison measures how closely survey reports reproduce administrative
and national-accounts totals. For SNAP it measures how much of the FNS benefit
total the survey captures; it does not test a model. Only the population estimates relate to
the survey's own weighting (`used_in_imputation_or_reweighting`); every other
mapping is `external_validation`.

In the Cross-dataset page, the source's mean error and performance bar count
only score-eligible cells. Executed cells that are not scored (approximate
mappings, SNAP persons among them, unadjusted comparisons and the eleven
repeat months of each FNS group) land in the bar's "Not scored or no mapping"
segment. They still appear in the fact table with their estimate and error,
and count toward the coverage rate. An approximate mapping with a period
alignment keeps the planner's projected status; its pill reads "Approximate
mapping · projected", and the Approximate mapping filter includes it.

## Verification

The ten reviewed facts are the January 2025 FNS benefit facts for the nation
and nine state-level geographies, eight states and DC
(`integrations/census_cps_asec_2026/chronicle_snapshot_fixture`). They are not
in the pinned snapshot `chronicle-7917ea815df710fb20db076b`. The fixture
manifest's `facts_origin` block names the Chronicle pull request (#452), the
head commit the packages were built at (`chronicle_head_built`, b1bc1f34), the
later head at which both packages rebuilt byte-identical
(`facts_verified_identical_at`, fb1769f7), the source package builds and the
normalizer they came from. The fixture's snapshot check and the verifier's
manifest check (below) prove only that the facts match the fixture's own
manifest, not that they are rows of the pinned snapshot.

`scripts/verify_cps_asec_adapter.py --aggregates <parquet>` first checks the
ten-fact fixture against its `snapshot_manifest.json`: the manifest must
record the SHA-256 of `facts.jsonl` and a fact count equal to the ten
verification facts, and the file must hold exactly the overview's verification
facts. It then checks the 624-fact FNS fixture's SHA-256 and fact count
against its manifest, compiles the monthly alignments from it, classifies the
ten facts (all executable and score-eligible), executes every anchor, and
checks:

| Check | Value |
|---|---:|
| National SNAP estimate, calendar 2025 | $42,007,171,436.06 |
| National FNS benchmark, 51 states, calendar 2025 | $93,520,727,617 |
| Estimate as a share of the benchmark | 44.9% |
| National standard error, to the dollar | $994,081,123.58 (MOE90 $1,635,263,448) |
| Survey SNAP dollars reported without allocation, to the cent | $30,112,042,983.44 |
| The same dollars as a share of the FNS benchmark | 32.2% |
| State estimates sum to the national estimate (integer cents) | Yes: 4,200,717,143,606 cents |
| The nine fixture states' estimates, to the cent | Yes, against an independent recompute |
| FNS US Summary less the 51-state benchmark | $202,402,626, the Guam and US Virgin Islands total |
| Each of the 52 January anchors has SE > 0 and MOE90 = 1.645 × SE | Yes |

FNS's US Summary row for calendar 2025 is $93,723,130,243. In this mode the
territory difference is checked against a pinned value, because the 624-fact
fixture has no Guam or US Virgin Islands facts. `--all-facts` reads it from
those facts: it requires exactly one FNS monthly benefit fact in the national
benchmark's slice (no dimensions, the same universe) for each of Guam and the
US Virgin Islands in each month of 2025, 24 in all, and fails on a missing,
duplicated or extra territory month before it compares dollars. The nine state
estimates come from a recompute that reads the parquet without the adapter;
`verification_results.json` records that source under
`release_2026.expected_state_estimates`. The expected not-allocated dollars
are that recompute's national `HFDVAL_NOT_ALLOCATED` value.

`integrations/census_cps_asec_2026/verification_results.json` keeps the exact
diagnostics. It names the integration's pin `integration_chronicle_snapshot_id`
and, from the fixture manifest it has just checked, copies the `facts_origin`
block (`in_pinned_snapshot: false`) into `release_2026`. `--release 2025`
checks the survey side of the 2025 aggregate only: $44,350,988,242.84
nationally (SE $879,223,717.66, to the dollar), with the 51 states summing to
it in integer cents. Against the FNS
calendar-2024 total of $94,845,465,736, computed outside Chronicle and cited,
that is 46.8%. `--all-facts <dir>` classifies every fact in a directory of
normalized FactContract JSONL files, applies the SNAP anchor check above,
checks the territory difference against the Guam and US Virgin Islands
benefit facts, executes every executable cell, fails if any cell raises, and
builds `integrations/census_cps_asec_2026/coverage_report.json` and
`coverage_report.md`.

The verifier prints its results and writes nothing by default. `--write`
writes the committed files (`verification_results.json`, or the coverage
report with `--all-facts`); `--results`, `--coverage-json` and `--coverage-md`
write to a path you name.

Rebuild and verify with:

```bash
uv run python scripts/build_cps_asec_aggregates.py \
  --release 2026 \
  --zip /path/to/asecpub26csv.zip \
  --out .artifacts/cps-asec-2026/cps_asec_2026.parquet

uv run python scripts/verify_cps_asec_adapter.py \
  --aggregates .artifacts/cps-asec-2026/cps_asec_2026.parquet --write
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
  --cps-asec-aggregates .artifacts/cps-asec-2026/cps_asec_2026.parquet \
  --output .artifacts/evaluations/<new-run>
```

With the flag the run checks the integration's snapshot pin, compiles the
alignments, requires the 104 January anchors (52 for benefits, which are
scored, and 52 for persons, which are shown unscored), classifies every fact
for five sources, executes the CPS ASEC cells with replicate uncertainty, and
adds a `cps_asec_2026_inputs` block (aggregate manifest, interpretation,
uncertainty and alignment counts) to the run summary. The alignment counts
give the declared anchors (`declared_anchor_count`, one per FNS group,
households included) apart from the cells that score after mapping
(`score_eligible_cell_count`); `fns_snap_anchor_fact_keys` lists the 52 scored
benefit anchors. Without the flag the run is unchanged.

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
   For this source the review applies the run's SNAP anchor check to the new
   snapshot, so it fails on a snapshot that lacks any 2025 FNS benefits or
   persons month for the nation or a state.
