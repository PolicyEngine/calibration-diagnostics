# Chronicle update workflow

The Cross-dataset page never reads a mutable Chronicle checkout. It reads a
content-addressed evaluation run built from an immutable Chronicle snapshot. A new
Chronicle release must pass this review before an integration changes its pinned
`chronicle_snapshot_id`.

## 1. Compile the candidate snapshot

```bash
uv run evaluation-harness chronicle snapshot \
  --bundle /path/to/chronicle-consumer-bundle \
  --out .artifacts/chronicle/<candidate-snapshot>
```

Compilation validates the Chronicle consumer schema, manifest hash, row count,
duplicate keys, and normalized fact contracts. It refuses to overwrite an
existing snapshot.

## 2. Review it against the approved snapshot

```bash
uv run evaluation-harness chronicle review \
  --from .artifacts/chronicle/<approved-snapshot> \
  --to .artifacts/chronicle/<candidate-snapshot> \
  --microcosm-calibration-diagnostics /path/to/pinned-calibration-diagnostics.json \
  --integration integrations/microcosm_policyengine_us \
  --integration integrations/taxcalc_cps \
  --integration integrations/census_acs_pums \
  --integration integrations/yale_reconstruction \
  --integration integrations/census_cps_asec_2026 \
  --out .artifacts/chronicle-reviews/<review-id>
```

The Raw CPS ASEC gate passes only on a candidate that carries the FNS monthly
SNAP facts for 2025: its ten reviewed facts are January 2025 benefit facts, and
the review builds that source's plan with the same period alignments as the
full run. It also applies the full run's completeness check to the candidate:
every month of 2025, for both SNAP benefits and persons, for the nation and
each of the 51 states. The currently pinned snapshot is not held to that check.
Building the plan, for both snapshots, also refuses any executable query whose
age bound splits a top-coded `A_AGE` code (80-84 or 85+), as the full run
does. A candidate the full run would refuse for either reason fails the review.
The ten Raw CPS
ASEC facts are approximately mapped, so they must execute but are not scored
(see [the integration overview](integrations/census-cps-asec.md#coverage)).

The immutable review contains:

- added, removed, value-changed, definition-changed, and key-churned facts;
- each source's old and new executable counts;
- retained facts that lost a reviewed mapping;
- facts that became executable or changed execution query;
- source-version, query-execution, precomputed-materialization, and scoring-only
  changes as separate categories;
- value changes that require rescoring but not another model run;
- source lists for classification, model execution, precomputed
  materialization, rescoring, and publishing;
- one gate per active integration proving that all ten reviewed facts still
  exist, are executable and are score-eligible (for Raw CPS ASEC, whose
  verification facts are approximately mapped, executable is enough).

A fact counts as testable when it can produce a result (it has an execution
method) and is score-eligible. The one exception is the Raw CPS ASEC source
(the integration whose alignment compiler is `cps_asec_period_alignments`):
there an approximately mapped fact also counts, because it is executed and
shown with its error but never scored. Any other integration whose
verification fact drifts to an approximate mapping fails the gate, and an
exactly mapped fact that loses score eligibility fails everywhere. A gate with
ten unsupported or `N/A` cells fails: `testable_count` must be exactly ten.
Mapping regressions also make `ready_for_evaluation` false.

The review starts from the snapshot currently pinned by each integration. This
prevents a candidate from silently skipping an unreviewed intermediate
snapshot.

## 3. Approve mappings, then recompute

Review any mapping regression or changed fact definition. Update mappings only
after checking the underlying Chronicle fact semantics. Re-run the review until
`ready_for_evaluation` is true, then update each approved integration's
`chronicle_snapshot_id`.

The review's `affected_sources` section determines the work:

- `classify`: rebuild the complete capability matrix;
- `execute`: run the dataset/model only for new or changed executable queries;
- `materialize`: reload reviewed release diagnostics or aggregate checkpoints;
- `rescore`: recompute scores when a benchmark value changed;
- `publish`: produce a new immutable run and frontend bundle.

The current full-run entry point is:

```bash
uv run --extra microcosm --extra taxcalc-cps \
  python scripts/run_full_chronicle_evaluation.py \
  --snapshot .artifacts/chronicle/<candidate-snapshot> \
  --microcosm-dataset /path/to/pinned-microcosm.h5 \
  --microcosm-calibration-diagnostics /path/to/pinned-calibration-diagnostics.json \
  --acs-pums-aggregates /path/to/pinned-acs-pums-person-age.parquet \
  --cps-asec-aggregates /path/to/pinned-cps-asec-2026.parquet \
  --output .artifacts/evaluations/<new-run>
```

The command refuses to use an integration reviewed against another snapshot.
It classifies every fact for every registered source, runs Microcosm +
PolicyEngine-US, Public CPS + Tax-Calculator, and Raw ACS PUMS, incorporates the
reviewed Yale reconstruction checkpoint, scores the results, and publishes the
frontend partitions. `--cps-asec-aggregates` is optional: it adds Raw CPS ASEC
2026 (2025 income) as a fifth source. It fails closed unless the snapshot
carries every 2025 month of FNS SNAP benefits and persons for the nation and
all 51 states, which gives each group its January anchor. It also refuses a
snapshot with an executable age bound that splits a top-coded `A_AGE` code,
and an aggregate whose rows are not the adapter's statistic grid. No Raw CPS
ASEC cell is scored: every mapping is approximate, so the cells are executed
and published with their error. Without the flag the run classifies four
sources. Upload the resulting bundle to the Hugging Face dataset
with `scripts/publish_evaluation_bundle_to_hf.py`, described in
[the Cross-dataset artifact API](cross-dataset-api.md#publish-a-bundle-to-hugging-face).

## 4. Manual harness verification

The Python evaluation harness and adapter gates are intentionally not run on
every commit or pull request. Run the maintenance script periodically, after a
Chronicle or dependency update, and before publishing a new evaluation:

```bash
uv run python scripts/verify_evaluation_harness.py
```

The script installs the locked dependencies, runs the complete Python harness
suite, and executes Public CPS + Tax-Calculator against its ten real Chronicle
facts. All ten must remain executable and produce finite numerical results.
It does not regenerate the full evaluation artifact described in step 3.

The numerical Microcosm, Raw ACS and Raw CPS ASEC gates require local pinned
inputs and can be included in the same maintenance run:

```bash
uv run python scripts/verify_evaluation_harness.py \
  --microcosm-dataset /path/to/pinned-microcosm.h5 \
  --acs-pums-aggregates /path/to/pinned-acs-pums-person-age.parquet \
  --cps-asec-aggregates /path/to/pinned-cps-asec-2026.parquet
```

Raw ACS includes uncertainty from all 80 replicate weights, and Raw CPS ASEC
from all 160. The Microcosm gate
uses the pinned H5. Each optional gate must return ten numerical estimates;
unsupported results do not count as completion. The Raw CPS ASEC gate runs
`scripts/verify_cps_asec_adapter.py` in its default mode, which also refuses an
aggregate whose rows are not the adapter's statistic grid and an FNS facts file
without a `manifest.json` beside it.

Frontend tests, type checking, and the production build remain in CI because
they are lightweight and do not execute the evaluation models.

## Immutable history

Snapshot, review, evaluation-run, and frontend-bundle identities are derived
from their content and source hashes. Publishers refuse existing output
directories. A deployment can change which run it points to, but must not
replace the contents of a published identity.
