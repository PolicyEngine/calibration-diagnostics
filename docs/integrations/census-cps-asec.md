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
  implied decimals, so dollars become cents. The estimate is this total over the
  statistic's `point_denominator` (100, or 1,200 for month-weighted counts). The
  total is exact; a quotient by 1,200 that does not terminate is rounded to 28
  digits.
- `rep_0` … `rep_160`: the sums with each replicate weight (`rep_0` uses
  `pwwgt0`, the Census full-sample replicate).

National rows equal the sum of the 51 state rows; the builder asserts integer
equality for `point`. The manifest (`<parquet stem>.manifest.json`, schema
`evaluation_harness.cps_asec_aggregate.v1`) records the inputs, universe,
joins, statistic definitions, replicate method, row count, output hash and the
invariant checks (`HSUP_WGT` equals the reference person's `MARSUPWT` on every
household; 51 `GESTFIPS` codes; nation equals the sum of states).

The runner (`CPSASECRunner`) refuses a manifest that does not describe the
pinned release and the adapter's own statistics: its schema, release, source
ID and dataset version must match the registry; the zip's SHA-256 and each
member's filename, SHA-256 and record count must equal the `RELEASES` record;
its statistic definitions must equal `STATISTICS`; and its output hash and row
count must match the parquet. The parquet must also be exactly the adapter's
statistic grid (`aggregate_grid()`), which comes from `STATISTICS`,
`GEOGRAPHIES` and `AGE_CODES` alone, not from the sidecar: one all-ages row per
statistic and geography, plus one row per geography and `A_AGE` code for each
age-grain statistic. With 19 statistics without an age grain, 2 with one
(`PERSONS`, `SSI_RECIPIENTS`), 52 geographies and 82 age codes, that is 9,620
rows, the count both built sidecars record. The runner refuses a parquet with
another row count, without one of the four key columns, or whose
(entity, statistic, geography, age) keys differ from the grid, so a dropped,
repeated or substituted row fails when the runner is built, before any query
reaches it. Execution takes each statistic's `point_denominator` and age grain
from `STATISTICS`, not from the manifest.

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
| `TANF_PERSON_MONTHS` | person | `PAW_MON` when `PAW_TYP` is 1 or 3 (÷ 12 = average monthly persons 15 and older receiving any cash public assistance, among people whose edited survey records indicate TANF receipt, including allocations) | geography |

Household statistics use `HSUP_WGT` for the point and the reference person's
(`PERRP` 40 or 41) replicate weights for the replicates.

`TANF_PERSON_MONTHS` is not a count of TANF months. `PAW_MON` counts the months
of any public assistance (2026 ASEC public-use data dictionary,
`asec2026_ddl_pub_full.pdf`, PDF p. 60), and `PAW_TYP` 3 means TANF and
another program (same file, PDF p. 58). The file has no TANF-only month count,
so these are cash-assistance months: for a code-3 person, months of only general
assistance, refugee cash or another cash program count as well. Nor is it
limited to people who said they received
TANF: it uses the edited `PAW_TYP` and `PAW_MON`, with Census's allocations. In
the 2026 file 343 persons have `PAW_TYP` 1 or 3. Census allocated the type for
73 of them (`I_PAWTYP` not 0), who are 22.9% of the estimate, and the months but
not the type for 75 more (`I_PAWMO` not 0), who are 22.7%. The income questions
cover
persons 15 and older, not adults only. The statistic's serialized definition in
`STATISTICS` still ends "average monthly adult TANF payees": `to_manifest()`
writes that string into the aggregate sidecar and the runner checks the sidecar
against it, so changing the string would make both built aggregates fail that
check until they are rebuilt or their sidecars are edited. The code comment
above the statistic,
`mappings.yaml` and this page give what it measures.

## Coverage

This source's own scoring rule: a mapping is **exact** and scored when the
Chronicle fact measures the same quantity for the same period, and the only
remaining difference is the
survey universe: the noninstitutional household population, mainly civilian, at
the February-April 2026 interview, with income questions asked of people 15 and
older. People in institutions, people who died or left before the interview,
and that age cut are documented, not adjusted. A concept, construction,
attribution or period difference makes a mapping **approximate**: the cell is
executed and published with its estimate, uncertainty and error, but it is not
scored. A geographic attribution difference (which state, or whether a
territory, gets a dollar) is not a universe difference.

Main does not define the label `exact`. It is the default in
`evaluation_harness/mappings.py`, and only exact mappings are scored. Two docs
say when a fact is scored: the
[Microcosm gap review](microcosm-chronicle-gap-review.md) adds a scored mapping
only for a direct match with at least 90% confidence, with accounting basis,
population, period and entity agreeing, and the
[Tax-Calculator gap audit](taxcalc-public-cps-gap-audit.md) scores a fact only
when its concept, period, entity conversion and geography have a reviewed direct
interpretation. Neither states this source's rule. The other four US
integrations mark every mapping exact (Microcosm 129, Tax-Calculator 79, Yale
10 in its mappings file and 382 in its checkpoint file, Raw ACS 5). How strictly
each applies its rule was not audited, but the
labels differ from this source's on some of the same measures: Raw ACS marks
survey wages exact against BEA's regional wages, the wage line this source maps,
which include pay in kind (Raw ACS, Tax-Calculator and Microcosm use BEA's NIPA
total as that line's national benchmark, and residence-adjust the state rows and
scale them to that total). Tax-Calculator, which carries a
2014-base CPS file forward, marks that line and BEA's NIPA Social Security,
unemployment insurance and veterans' benefits lines exact (its veterans' amount
is imputed). Microcosm marks exact those four BEA lines, SNAP benefits and
average monthly persons against fiscal 2024, TANF families, CMS Medicaid and
CHIP enrollment, and SSI recipients by age. These are examples, not a complete
list. Which labels this source should use is an open maintainer
decision.

**No mapping is exact, so no cell is scored.** A definitional audit on
2026-11-30 checked the five mappings then marked exact (SNAP benefits, Social
Security, unemployment insurance, veterans' benefits and national wages)
against the Census, FNS and BEA documentation. It found a difference other than
the universe in each, so all five are now approximate. Two are weak: for
national SNAP the difference is inferred and at most 0.22% of the benchmark, and
Social Security's is narrow (the audit says that mapping could defensibly stay
exact if the missing back-pay question counts as reporting error). Every mapped cell still
executes and is published with its estimate, uncertainty and error, and the
full run still requires every 2025 FNS month of both SNAP measures for the
nation and the 51 states (see [Period alignments](#period-alignments)).

The mappings are in `integrations/census_cps_asec_2026/mappings.yaml`
(`census-cps-asec-2026-chronicle-v1`); each mapping's comment there gives its
reason.

| Mapping | Chronicle facts | Statistic | Quality | Why |
|---|---|---|---|---|
| `census-cps-asec-snap-benefits` | FNS monthly SNAP benefits, 2025, nation and 51 states | `HFDVAL` | Approximate | Calendar-2025 benefits on both sides, but attributed differently: the survey credits a household's 2025 SNAP to its state at the 2026 interview, while FNS counts it in the state that issued it (inferred); nationally, SNAP that Guam or the US Virgin Islands issued to people living in a state by the interview is on the survey side only (inferred; at most 0.22%); see [SNAP benefits](#snap-benefits) |
| `census-cps-asec-snap-persons` | FNS monthly SNAP persons, 2025, nation and 51 states | `SNAP_PERSON_MONTHS` | Approximate | Average monthly participants in calendar 2025 on both sides, but the survey side assumes each covered person was covered in every month of receipt, `HFOODNO` is top-coded at nine, and the benefits' attribution difference applies here too; see [SNAP persons](#snap-persons) |
| `census-cps-asec-bea-nipa-social-security` | BEA NIPA Social Security benefits, 2025 | `SS_VAL` | Approximate | BEA's line includes lump sums: survivors' lump sums and the 2025 Social Security Fairness Act retroactive payments. The survey asks about back pay only for SSDI, but a respondent can give a yearly total or correct the computed one, so some of that money may be in `SS_VAL`; how much is not known. BEA's line excludes railroad retirement; the questionnaire routes it elsewhere, but Census's 2026 glossary still lists railroad retirement checks under Social Security |
| `census-cps-asec-bea-nipa-unemployment` | BEA NIPA unemployment insurance, 2025 | `UC_VAL` | Approximate | The survey amount also includes employer supplemental unemployment benefits and union strike benefits, in one combined amount; BEA counts government unemployment insurance only |
| `census-cps-asec-bea-nipa-veterans` | BEA NIPA veterans' benefits, 2025 | `VET_VAL` | Approximate | BEA's line includes "Other assistance to veterans" ($42.6B, 16% of the 2025 total): Veterans Choice and VA Community Care payments to private health providers, and state and local payments. BEA's methods paper gives no separate Community Care amount; its national accounts' $42.5B of federal "other" veterans' benefits (FRED TRP5701A027NBEA) suggests that nearly all of the line is provider payments, but that is an inference. BEA also includes life insurance claims, and tuition and vehicle grants. `VET_VAL` is payments a person received from the VA, education assistance included, so how much of the tuition allowance it captures is not known |
| `census-cps-asec-bea-regional-wages-national` | BEA regional wages and salaries, 2025, United States | `WSAL_VAL` | Approximate | BEA wages include pay in kind (employer meals, lodging and transit subsidies, military in-kind allowances), count severance, jury and reserve pay as wages, and add $172.6B (1.3%) that BEA estimates for wages and tips left off employment tax returns; the survey counts money wages, and its other-income question lists those three for cash income not already covered, so that pay may be reported either as earnings or as other income. The national row is also a place-of-work total, with border commuters from Canada and Mexico, a universe difference |
| `census-cps-asec-bea-regional-wages-states` | BEA regional wages and salaries, 2025, 51 states | `WSAL_VAL` | Approximate | As for the national row, and BEA counts state of work while the survey reports state of residence; no residence adjustment |
| `census-cps-asec-bea-nipa-interest` | BEA NIPA personal interest income, 2025 | `INT_VAL` | Approximate | NIPA includes imputed interest ($1,118B of $2,384B in BEA's state accounts, some of it inside employee pension plans) and nonprofit institutions; `INT_VAL` combines interest and dividends earned inside retirement accounts with other interest. The ratio does not measure underreporting in either direction |
| `census-cps-asec-bea-nipa-dividends` | BEA NIPA personal dividend income, 2025 | `DIV_VAL` | Approximate | NIPA includes dividends passed through from pension plans, dividends from S corporations, and nonprofit institutions; `DIV_VAL` asks about stocks and mutual funds, and dividends earned inside retirement accounts are in `INT_VAL` |
| `census-cps-asec-bea-nipa-nonfarm-proprietors` | BEA NIPA nonfarm proprietors' income, 2025 | `SEMP_VAL` | Approximate | NIPA adjusts for inventory valuation, capital consumption and income not reported on tax returns; the last alone was 33% of BEA's 2025 figure. BEA's total also starts from all partnerships' net income on tax returns, including partnerships' net rental income |
| `census-cps-asec-bea-nipa-farm-proprietors` | BEA NIPA farm proprietors' income, 2025 | `FRSE_VAL` | Approximate | BEA builds the total largely from USDA net farm income less corporate farms, and counts food consumed on the farm and inventory change; the survey asks for net money income from farming. BEA's state accounts, which use more current source data for farm income, give $88.9B for 2025 |
| `census-cps-asec-bea-regional-proprietors` | BEA regional proprietors' income, 2025, nation and 51 states | `PROPRIETOR_VAL` | Approximate | Adjusted BEA concept; BEA assigns nonfarm income by tax-filing address and farm income by place of production, and treats both as place of residence |
| `census-cps-asec-pep-population` | Census population estimates, calendar 2025, nation and states by age | `PERSONS` | Approximate | Mainly civilian noninstitutional at March 2026 vs resident population at July 1, 2025 |
| `census-cps-asec-medicaid-total` | CMS total Medicaid enrollment, December 2025 only, states | `NOW_CAID_YES` | Approximate | CMS counts people with comprehensive benefits in December and excludes Medicaid-expansion CHIP from this count; the survey uses the program a respondent names at the 2026 interview, or one Census imputes or assigns; see [CMS enrollment: December 2025 only](#cms-enrollment-december-2025-only) |
| `census-cps-asec-medicaid-chip-total` | CMS total Medicaid and CHIP enrollment, December 2025 only, states | `NOW_MCAID_YES` | Approximate | CMS counts people with comprehensive Medicaid or CHIP benefits in December; `NOW_MCAID` is Medicaid, CHIP or other means-tested coverage at the 2026 interview |
| `census-cps-asec-chip-total` | CMS total CHIP enrollment, December 2025 only, states | `NOW_PCHIP_YES` | Approximate | CMS counts Medicaid-expansion CHIP as CHIP; the survey uses the program a respondent names, or one Census imputes or assigns |
| `census-cps-asec-aca-marketplace` | CMS marketplace effectuated enrollment, 2025, states | `MRK_YES` | Approximate | Average monthly effectuated enrollment vs coverage at any time in 2025 |
| `census-cps-asec-ssi-recipients` | SSA federal SSI recipients, December 2025, ages 18-64 and 65+ | `SSI_RECIPIENTS` | Approximate | December federal payment recipients vs anyone with SSI income in 2025, state supplements included; the survey can record a child's SSI on the parent or guardian, in that adult's age group. SSA's counts leave out 127,467 people of all ages who received only a federally administered state supplement, and its 18-64 count excludes its 1.0 million recipients under 18. So 1.012 does not show complete reporting; how many of those adults and supplement-only recipients are in the survey's counts is not measured here |
| `census-cps-asec-tanf-families` | ACF average monthly TANF families, fiscal 2025, nation and states | `TANF_PERSON_MONTHS` | Approximate | ACF counts families; the survey side is average monthly persons 15 and older receiving any cash public assistance, among people whose edited survey records indicate TANF receipt, including allocations, and for someone who also got another cash program it counts months of only that program; fiscal vs calendar 2025. The same estimate is 1.200 of ACF's adult recipients, so neither ratio is a reporting rate. The national benchmark is ACF's US total, 0.3% above the 51 states' sum because it includes Guam, Puerto Rico and the US Virgin Islands |

### SNAP benefits

The survey asks what SNAP the household's current members received in 2025 and
credits all of it to the state where the household lived at the 2026 interview
(`GESTFIPS`). FNS publishes each month's benefits by state agency. That each
benefit counts in the state that issued it is inferred from its reporting rules
(7 CFR 274.4 and 273.3), which do not say so. A household that got SNAP in one state and moved to another before the
interview counts in different states on the two sides. The movers are inside
the survey universe, so this is an attribution difference, and every state
cell is approximate. Its size is not measured; that needs the microdata.

Nationally, interstate movers net out, but the benchmark is the 50 states and
DC, not FNS's US Summary row, which also includes Guam and the US Virgin
Islands. A person who got SNAP from Guam or the US Virgin Islands in 2025 and
lived in a state by the interview counts in the survey and not in the
benchmark. This is inferred from the two definitions; no source states it.
That is at most the two territories' whole calendar-2025 issuance,
$202,402,626, or 0.22% of the benchmark, but it is an attribution difference
too, so the national cell is approximate as well.

Switching the national benchmark to the US Summary row would remove that
difference. Whether the national cell would then be exact is not settled:

- FNS's notes do not settle whether its monthly cost includes Disaster SNAP:
  companion FNS tables say their data "may include disaster assistance", while
  the workbooks used here are titled "P-EBT/Other Excluded" without defining
  "Other". The survey question does not exclude it.
- The questionnaire takes the annual amount as a monthly amount and a number of
  months, a yearly amount, a range, or a total the respondent corrects (Census
  allocates some amounts), and a respondent can say the SNAP was already
  included with the TANF payment (2026 ASEC
  questionnaire, section 5.11, Q90p to Q904).

The switch would also need the SNAP mapping split by geography, or its state
facts listed as unscored, and compiler, verifier and docs changes.

### SNAP persons

The survey records how many household members were covered by SNAP
(`HFOODNO`) and in how many months of 2025 the household received it
(`HFOODMO`). The aggregate takes `HFOODNO × HFOODMO / 12` as the household's
average monthly participants. That assumes each covered person was covered in
every month of receipt, so a member covered for fewer months than the
household, for example after joining it during the year, is credited with all
of them. Both sides measure average monthly participants for
calendar 2025, but this is a construction difference within the survey
universe, not a universe difference, so the mapping is approximate. Two more
differences apply: the interview-state and territory attribution difference
described for SNAP benefits, and `HFOODNO` is top-coded at nine or more.

Its cells are aligned like the benefit cells (twelve months required, January
anchor) and executed, and the fact table shows them with their estimate,
uncertainty and error, but none is scored. A full run still requires every
persons group to be complete (see [Period alignments](#period-alignments)).
The verifier's mapping note and the mapping's comment in `mappings.yaml` say
the same.

### CMS enrollment: December 2025 only

The overview makes calendar 2025 native for the whole source, so without a
period restriction a calendar-2025 CMS enrollment fact would plan as a native
comparison against coverage at the 2026 interview, and the period gap would not
show. The three CMS Medicaid and CHIP mappings therefore carry
`periods: [month:2025-12]` in their selectors, the one period the reviewed
unadjusted alignment covers. `periods` is an optional selector field
(`ChronicleSelector` in `evaluation_harness/mappings.py`): it takes canonical
typed periods, and a fact matches only if its period is one of them. Left out,
it matches every period, as in every other mapping. A calendar-2025 CMS fact
now matches no mapping: it is not executed and is counted as
`mapping_not_found` ("No reviewed mapping for this measure"), not as
`period_not_supported`. A fact for a period the source has no path to at all,
such as December 2024, is still `period_not_supported`, because the planner
checks the period before the mapping. The facts in this run hold no
calendar-2025 enrollment fact for these three measures, so the counts below do
not change.

The December figures are not all counts at one point in time. CMS's footnotes to
its updated December 2025 rows say that the three mapped measures include anyone
enrolled at any time in the month in Montana, Ohio and West Virginia, and
retroactive enrollments in Hawaii and New Hampshire. They are compared as
published.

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
classified facts execute and none is score-eligible, because no mapping is
exact. The 104 January anchors, 52 for SNAP benefits and 52 for SNAP persons,
execute and carry their calendar-2025 benchmarks, unscored. The 1,636
executable cells include 1,144 repeat months, the eleven non-January months of
each of the 104 FNS benefit and persons groups, which carry their anchor's
estimate and benchmark, so the 1,636 cells make 492 distinct comparisons. The
dashboard's evaluated-facts rate counts
the repeat months as covered. No executable cell raises, and none of the 20
age-bounded cells splits a top code. Four cells estimate zero because no sample
record matches: CHIP enrollment in Ohio and TANF families in Indiana, Montana
and Wyoming.

Every row below has 0 score-eligible cells.

| Mapping | Executed | Estimate / benchmark |
|---|---:|---:|
| `census-cps-asec-snap-benefits` | 624 | 0.449 |
| `census-cps-asec-snap-persons` | 624 | 0.507 |
| `census-cps-asec-bea-nipa-social-security` | 1 | 0.850 |
| `census-cps-asec-bea-nipa-unemployment` | 1 | 0.639 |
| `census-cps-asec-bea-nipa-veterans` | 1 | 0.572 |
| `census-cps-asec-bea-regional-wages-national` | 1 | 0.973 |
| `census-cps-asec-bea-regional-wages-states` | 51 | 0.973 (51 states summed) |
| `census-cps-asec-bea-nipa-interest` | 1 | 0.391 |
| `census-cps-asec-bea-nipa-dividends` | 1 | 0.133 |
| `census-cps-asec-bea-nipa-nonfarm-proprietors` | 1 | 0.309 |
| `census-cps-asec-bea-nipa-farm-proprietors` | 1 | 0.740 |
| `census-cps-asec-bea-regional-proprietors` | 52 | 0.322 |
| `census-cps-asec-pep-population` | 19 | 0.991 |
| `census-cps-asec-medicaid-total` | 51 | 0.779 (51 states summed) |
| `census-cps-asec-medicaid-chip-total` | 51 | 0.737 (51 states summed) |
| `census-cps-asec-chip-total` | 51 | 0.241 (51 states summed) |
| `census-cps-asec-aca-marketplace` | 51 | 0.645 (51 states summed) |
| `census-cps-asec-ssi-recipients` | 2 | 0.737 (65+); 1.012 (18-64) |
| `census-cps-asec-tanf-families` | 52 | 0.818 |

The ratio is for the nation, all ages, unless noted; for SNAP it is the
January anchor against the calendar-2025 benchmark. Where a mapping has state
facts only ("51 states summed"), the ratio sets the national estimate against
the sum of the 51 state benchmarks. Before it reports that ratio, the verifier
requires the 51 state cells' integer point totals, read from the prepared
aggregate, to sum exactly to the national point total. It compares the totals
before division because each estimate is its total over the statistic's
`point_denominator` (100, or 1,200 for month-weighted counts such as TANF),
rounded to 28 digits, and the rounded state quotients can miss the national
quotient by one last digit when the totals agree.

The SSI mapping excludes two facts by key: the under-18 row and the all-ages
row, because the file can record SSI received for a child on the parent or
guardian instead of the child, and the income questions go to people 15 and
older. A minor's SSI can also be on the minor's own record: the 2026 file has 38
persons aged 15 to 17 with SSI income, and for 22 of them the reason is coded
disabled (`RESNSSI1` 1), not on behalf of a child (3 or 4). Age bounds must not
split a public-use top code (`A_AGE` 80 = ages 80-84,
85 = 85+). The executor takes a code whole or not at all: the bounds must be
true for every age the code covers, and then the code is selected, or false
for every one. For code 80 that means each age 80-84, and for code 85 every
whole age 85 and over, so `age >= 90`, `age <= 130` and `age != 131` all
split 85+. For the open code it tests age 85 and the whole ages at and next
to each number the bounds compare against, the only places a bound's answer
can change. The executor refuses bounds that split a code or select no code,
and any bound that is not a finite number.

The plan applies the same check before anything runs. When
`cps_asec_source_plan` builds the plan it classifies every fact and passes the
age constraints of every executable query to the executor's
`select_age_codes` (`require_executable_age_slices`). One refused query makes
the whole plan raise, with the count of refused facts and the first 20 of them
named with the executor's reason, such as "CPS ASEC age constraint splits top-coded A_AGE code 80 (ages 80-84)". The
full run, `chronicle review` (for both the approved and the candidate snapshot) and
the verifier's `--all-facts` mode all build this plan, so all three refuse
such a snapshot at plan time, before any query executes, and a review cannot
approve a snapshot the run would refuse for this reason. To take a fact like
that out of the
comparison, exclude it by key in its mapping (`excluded_fact_keys`); an
unmatched fact has no query and is not checked. The calendar-2025 population
bands end at 80-84 and 85+, so no fact in this run is refused.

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
| ACF TANF cash assistance expenditures, fiscal 2024 | Not mapped (program spending); also outside the income year |
| IRS SOI tax years 2020 (W-2 statistics), 2022 and 2023 | Outside the income year; tax-unit entity. The survey file carries tax units from Census's tax model (`TAX_ID`, `FILESTAT`, `AGI`), but this source maps none of them |
| IRS SOI filing-season tax years 2024 and 2025 | Not in this run; partial-year processing counts with a tax-unit entity would leave them uncovered |
| BEA rental income of persons | Not mapped: the survey asks for net rent received (`RNT_VAL`), but BEA's line is mostly imputed rent ($913B of $1,140B in its state accounts) |
| BEA regional dividends, interest and rent (nation and states), and NIPA total proprietors' income | Not mapped: the survey asks about the components, but no mapping selects these lines |
| BEA lines with no survey income item, or only a total of items: Medicaid and Medicare benefits, transfer and personal income totals, taxes, outlays and saving, social insurance contributions, supplements, residence adjustment, pension contributions, employer health insurance | Not mapped |
| CMS marketplace APTC and CSR measures, premiums, plan selections | Not mapped (the file has `MRKS`, subsidized marketplace coverage at any time) |
| ACF TANF adult, child and total recipients; one-, two- and no-parent families | Not mapped; only total families is |
| CMS Medicaid child and adult splits | Not mapped |
| Census population estimates for 2024 (the Vintage 2024 national rows in this run) | Calendar 2024 |
| ACS 2025 female population 15-44 by state | Sex dimension; the aggregate has no sex grain |
| Census 2023-vintage population projections for 2025 | Not mapped; the 2025 population estimates cover the same population |
| LIHEAP households | Not mapped (the file has `HENGAST` and `HENGVAL`); the facts in this run are for fiscal 2023 to 2025 and none is aligned to the income year |
| Census state tax collections, CBO projections, Federal Reserve household net worth | Not mapped |
| Congressional districts, counties | The aggregate and the mappings carry only the nation and the states. The file identifies no congressional district, and a county only for some households (`GTCO`) |
| Puerto Rico and other territories | Refused by the overview's explicit state IDs; the run also excludes Guam and the US Virgin Islands. The national TANF benchmark is ACF's US total, which still includes Guam, Puerto Rico and the US Virgin Islands |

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
  January fact is the group's anchor and the other eleven months carry the same
  benchmark unscored. An anchor would be scored only if its measure's mapping
  were exact; both SNAP mappings are approximate, so no anchor is scored. These
  alignments are validated and not semantic (the periods differ).
- Unadjusted period comparisons, approximate and never scored: CMS December
  2025 enrollment is compared with coverage at the interview (target
  `month:2026-03`; the CMS mappings select December 2025 only, see
  [CMS enrollment: December 2025 only](#cms-enrollment-december-2025-only)),
  SSA December 2025 SSI recipients with receipt at any time in
  2025, and ACF fiscal-2025 caseloads with calendar 2025. The benchmark is the
  observed value; the metadata names the gap. The fact page says so, for
  example: "The comparison sets the December 2025 value, unadjusted, against
  the survey period March 2026." In `coverage_report.md` the comparison column
  for these rows names the survey period compared.

A run on a snapshot without the twelve FNS monthly months fails closed. Before
it executes anything, the run requires a January anchor for both SNAP benefits
and SNAP persons, for the nation and each of the 51 states: each must be
executable, be its group's declared anchor and carry its calendar-year
benchmark. An anchor must also be score-eligible only where its mapping is
exact; both SNAP mappings are approximate, so the check asks score eligibility
of no anchor and returns no score-eligible anchors. A state missing
any 2025 month of either measure has no such anchor, and neither has the
nation, which needs its own twelve months and all 51 complete state groups.
The verifier's `--all-facts` mode and `chronicle review`, for the candidate
snapshot, apply the same check through the same function
(`require_cps_asec_snap_anchors` in `evaluation_harness/cps_asec_alignments.py`),
so a review fails on a candidate whose anchors the run would refuse. The review
does not
apply it to the baseline snapshot, which may predate the monthly facts. The
plan-time age check (see [Executed and scored counts](#executed-and-scored-counts))
runs before this one, on both snapshots.

## Execution and uncertainty

Every query is a weighted sum. The estimate is the sum of the matching rows'
`point` divided by the statistic's denominator: exact for a denominator of 100,
and rounded to 28 digits when a quotient by 1,200 does not terminate. Point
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

Scores compare the point estimate with the Chronicle benchmark, for a cell
whose mapping is exact; no cell of this source is scored now. The standard
error and margin of error are diagnostics shown beside the estimate; they do
not change a score.

The population cells for ages 0-4 and 5-9 report a standard error of 0.00
(zero to the two decimals reported). The likely reason is inferred, not
tested: the survey weights are controlled to population totals by age, so
every replicate reproduces nearly the same count.

## Interpretation boundary

The comparison measures how closely the public-use file's estimates, Census's
imputations included, reproduce administrative and national-accounts totals. For
SNAP it measures how much of the FNS benefit
total the survey captures; it does not test a model. Only the population estimates relate to
the survey's own weighting (`used_in_imputation_or_reweighting`); every other
mapping is `external_validation`.

In the Cross-dataset page, the source's mean error and performance bar count
only score-eligible cells. Executed cells that are not scored (approximate
mappings, unadjusted comparisons and the eleven repeat months of each FNS
group) land in the bar's "Not scored or no mapping" segment. They still appear
in the fact table with their estimate and error, and count toward the coverage
rate. With no score-eligible cell, the source has no mean error: reading the
code, the scorer returns no loss when no cell is eligible
(`evaluation_harness/scoring.py`), the page then labels the source "Not
scored", and the whole bar is that grey segment. An approximate mapping with a
period alignment, such as SNAP benefits and SNAP persons, keeps the planner's
projected status; its pill reads "Approximate mapping · projected", and the
Approximate mapping filter includes it.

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
facts. The manifest must also name the integration's pin as its `snapshot_id`
and record `facts_origin.in_pinned_snapshot` as exactly `false`; a missing
key, `null`, `0`, the string `"false"` or a missing `facts_origin` block fails.
These pin and origin checks apply to the ten-fact manifest only. A manifest
beside FNS monthly facts may carry the same fields, but the verifier does not
read them.

It then checks the FNS monthly facts against the `manifest.json` beside them,
which must record their `normalized_facts_sha256` and `fact_count`. Every FNS
facts input needs one: the committed 624-fact fixture and any other file passed
with `--fns-facts`, test and scratch files included. The verifier refuses a
file without one, because otherwise offsetting changes to two states' months
would keep every total this mode checks. It then compiles the monthly
alignments from those facts, classifies the ten facts (all must be executable,
each must be a January 2025 SNAP benefit row, and January alone must be each
group's declared anchor, so another month of the group cannot stand in for one
or be declared beside it; none is scored, because the benefits mapping is
approximate), executes every anchor, and checks:

| Check | Value |
|---|---:|
| The ten verification facts are executable | Yes |
| Each verification fact is a January 2025 SNAP benefit row of the FNS fixture | Yes: 10 of 10 |
| Each of the 52 January benefit rows is its group's declared anchor, and no other month is | Yes: 52 of 52, 0 other months |
| Each of the 52 January anchors is executable, and score-eligible exactly when its mapping is exact | Yes: 52 executable, 0 exact, 0 score-eligible |
| National SNAP estimate, calendar 2025 | $42,007,171,436.06 |
| National FNS benchmark, 51 states, calendar 2025 | $93,520,727,617 |
| Estimate as a share of the benchmark | 44.9% |
| National standard error, within $1 | $994,081,123.58 (MOE90, 1.645 × SE, is $1,635,263,448 and is not pinned) |
| Survey SNAP dollars reported without allocation, to the cent | $30,112,042,983.44 |
| The same dollars as a share of the FNS benchmark | 32.2% |
| State estimates sum to the national estimate (integer cents) | Yes: 4,200,717,143,606 cents |
| The nine fixture states' estimates, to the cent | Yes, against a separate reader of the same aggregate; five of the nine were also recomputed from the microdata |
| FNS US Summary less the 51-state benchmark | $202,402,626, the Guam and US Virgin Islands total |
| Each of the 52 January anchors has SE > 0 and MOE90 = 1.645 × SE | Yes |

FNS's US Summary row for calendar 2025 is $93,723,130,243. In this mode the
territory difference is checked against a pinned value, because the 624-fact
fixture has no Guam or US Virgin Islands facts. `--all-facts` reads it from
those facts: it requires exactly one FNS monthly benefit fact in the national
benchmark's slice for each of Guam and the US Virgin Islands in each month of
2025, 24 in all, and fails on a missing, duplicated or extra territory month
before it compares dollars. The slice is the one the 51 state facts the
benchmark sums are in: unit `usd`, entity `government`, geography level
`state`, no dimensions and the SNAP universe. A territory row in another unit,
for another entity or at another level does not count, so a count or a
household row cannot stand in for a dollar total. The run drops these facts
before the compiler, which would check their unit, sees them. The nine state
estimates come from a recompute that reads the parquet without the adapter;
`verification_results.json` records that source under
`release_2026.expected_state_estimates`. The expected not-allocated dollars
are that recompute's national `HFDVAL_NOT_ALLOCATED` value.

`integrations/census_cps_asec_2026/verification_results.json` keeps the exact
diagnostics. It names the integration's pin `integration_chronicle_snapshot_id`.
Its `release_2026.facts_origin` holds only what the verifier checked:
`in_pinned_snapshot: false`, the fixture manifest's repository path and that
manifest's SHA-256. The commits, package builds and normalizer stay in the
manifest, which the verifier does not check, so it does not copy them. The
inputs record the FNS facts file by repository path with its SHA-256 and its
manifest's SHA-256 (`fns_monthly_manifest_sha256`). Its
`alignment_diagnostics.score_eligible_alignments` (52) counts the January
anchor declarations, whose alignments are score-eligible, not scored cells: a
cell scores only if its mapping is exact as well, and every row has
`score_eligible: false`. `--release 2025`
checks the survey side of the 2025 aggregate only: $44,350,988,242.84
nationally (SE $879,223,717.66, checked within $1), with the 51 states summing
to
it in integer cents. Against the FNS
calendar-2024 total of $94,845,465,736, computed outside Chronicle and cited,
that is 46.8%. `--all-facts <dir>` reads a directory of normalized FactContract
JSONL files and classifies every US fact except Guam's and the US Virgin
Islands', fails if the plan refuses an age bound
(see [Executed and scored counts](#executed-and-scored-counts)), applies the
SNAP anchor check above, checks the territory difference against the Guam and
US Virgin Islands benefit facts, executes every executable cell, fails if any
cell raises, and builds `integrations/census_cps_asec_2026/coverage_report.json`
and `coverage_report.md`. The report's `snap_anchor_count` (52) counts the
executed January benefit anchors, scored or not.

The verifier prints its results and writes nothing by default. `--write`
writes the committed files (`verification_results.json`, or the coverage
report with `--all-facts`); `--results`, `--coverage-json` and `--coverage-md`
write to a path you name. Rewrite all three committed files, with `--write` in
both modes, in the same commit as any change to `mappings.yaml`, the period
alignments, the adapter or the verifier. `tests/test_cps_asec_mappings.py` and
`tests/test_cps_asec_verification.py` fail when the 2026 block's check names, or
the files' hashes, mapping qualities, notes or pinned numbers, disagree with the
code; they
do not recompute estimates or compare the rest of `coverage_report.md` with its
renderer. The Python suite runs only in the manual harness verification (see
[the update workflow](../chronicle-update-workflow.md#4-manual-harness-verification)),
not in CI, so nothing else catches a stale file.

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
alignments and builds the plan, which refuses any executable age bound that
splits a top code. It then requires the 104 January anchors (52 for benefits
and 52 for persons) to be executable and benchmarked; none is scored, because
both SNAP mappings are approximate. It classifies every fact for five sources,
loads the aggregate (the runner refuses one that is not the adapter's
statistic grid), executes the CPS ASEC cells with replicate uncertainty, and
adds a `cps_asec_2026_inputs` block (aggregate manifest, interpretation,
uncertainty and alignment counts) to the run summary. The interpretation
states that no mapping is exact and gives the reason for the two SNAP mappings,
Social Security, veterans' benefits, unemployment insurance, wages and TANF;
the other mappings' reasons are in `mappings.yaml` and the coverage report. The
alignment
counts give the declared anchors (`declared_anchor_count`, one per FNS group,
households included) apart from the cells that score after mapping
(`score_eligible_cell_count`, now 0); `fns_snap_anchor_fact_keys` lists the
score-eligible anchors, an empty list now. Without the flag the run is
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
   For this source the review applies the run's SNAP anchor check to the new
   snapshot, so it fails on a snapshot that lacks any 2025 FNS benefits or
   persons month for the nation or a state. It also builds the run's plan for
   both snapshots, so it fails on a snapshot with an executable age bound that
   splits a top code.
