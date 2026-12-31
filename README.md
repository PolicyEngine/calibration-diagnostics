# Microcosm calibration diagnostics

Interactive dashboard for PolicyEngine's calibrated **Microcosm** synthetic
populations for the US, UK, and Belgium. Each country is published as its own
Hugging Face dataset; the US repository is public, and the UK and Belgium
repositories are private. The dashboard reads the telemetry collector's copies of
their files, so it reads no Hugging Face token.

> Deprecated upstream identifiers: Microcosm's current Hugging Face slugs,
> release/file names, deployment variables, and Chronicle wire contracts still
> retain their published spellings; see
> [upstream identifier compatibility](docs/upstream-identifier-compatibility.md).

Release metadata and diagnostics are the collector's copies of files at exact
Hugging Face commits. The
calibration explorer instead downloads a precomputed tree bundle from private
Vercel Blob storage through a public, same-origin Next.js API route. It renders
the roots first and then loads deeper hierarchy levels in increasing depth
order. Each release's current build is the one the collector's copy of the
country's `releases.json` names, read on every request. There is no committed
data snapshot; the Next.js route handlers are the dashboard API layer.

## What it shows

- **Release summary** (`/microcosm`) — calibration fit KPIs, target coverage,
  per-family fit, and worst-fit / biggest-improvement targets, for the current
  release (or any published release via `?release=`). Staging candidates appear
  only on the Staging candidates page. An identifier that publishers label
  differently (HMRC "Hartlepool UA", ONS "Hartlepool") is reported, not
  refused: the first spelling is shown and the count surfaces on the page.
- **Target diagnostics** (`/microcosm/targets`) — browse the calibration target
  surface by the quantity each constraint measures (e.g. *adjusted gross income*),
  then drill its breakdown dimensions (income band x return type x filing status,
  geography, ...). Every axis a variable varies on becomes a filterable, sortable
  facet, and any target opens a canonical detail card (structured registry
  fields, source citation, initial -> final -> target).
- **Compare versions** (`/microcosm/compare`) — diff two releases: targets matched
  by name, common targets get a fit change, and added/removed targets are
  surfaced.
- **Staging runs** (`/microcosm/staging`) — monitor pre-release Microcosm build
  runs from a country's staging Hub repo: current stage, calibration loss
  progress, final candidate diagnostics once they exist (uploaded with the
  telemetry, or read from the dataset bundle the run staged under
  `staged/<run_id>/` in the release or staging repository, flagged as an unreleased staged
  dataset on this page), candidate-vs-current-release
  fit, and a hierarchical map of weighted target-error increases and
  reductions. Countries without a staging repository show an explicit
  unavailable state. A run's status, stage and times come from the hosted
  telemetry collector when it has a record of the run, because a build's
  Hugging Face copy can stop updating partway through; the page then names the
  source and says what the Hugging Face copy last recorded. On both tabs, a
  collector record that stopped before the run ended gives way to a Hugging
  Face copy that recorded the end later. Runs only the
  collector knows have no candidate files and appear on Build progress only.
- **Build progress** (the second tab of Staging candidates,
  `/microcosm/staging?view=progress`, with `&run=<run id>` for one run) — follow a build run while it runs,
  from the staging repository or from the `runs/<run_id>/` telemetry folders a
  Microcosm build writes on the machine it runs on: a stage timeline and an
  expected finish time with a 90% range. See
  [the build progress notes](docs/build-monitor.md).
- **Calibration target investigations** (`docs/ai/`) — tool-independent procedures,
  specialist review responsibilities, and a reusable checklist for identifying
  the cause of a discrepant target from release artifacts and relevant source
  repositories.

## API

The Next.js route handlers are the API layer. Mutable staging data reads from
Hugging Face; immutable calibration trees and comparisons read through private
Vercel Blob storage.

Published-release endpoints accept `country=us|uk|be` (default `us` when the
parameter is absent). Any other value, including another spelling such as `US`,
returns HTTP 404 with `{"error": "country_not_configured", "requested_country",
"reason", "detail"}`; it is never answered with another country's release. See
[the request contract](docs/spec-driven-countries.md#requests-for-a-country).

| Endpoint | Purpose |
|---|---|
| `GET /api/microcosm/releases` | List published releases (newest first) and each release's current build (`current_builds`, the default release's first) |
| `GET /api/microcosm?release=<id>` | Published-release summary, with the build's verification result (`verification`) and how it last became current (`promotion`); a stored report or promotion record that can't be read is named in `verification_problem` or `promotion_problem` instead. `release` is a release name (that release's current build), a build ID, or empty (the default release's current build) |
| `GET /api/microcosm/tree?country=<code>&release=<id>&part=<part>` | Redirect to an exact build artifact ID and stream one immutable tree-bundle part |
| `GET /api/microcosm/tree-manifest?country=<code>` | List the country's stored release and finalized-staging builds |
| `GET /api/microcosm/parent-build?country=<code>&release=<id>` | For one release build (`release_id`; a missing release or `latest` is refused with 400): the build whose calibration it inherits (`parent_build_id`) and that build's staging run (`staging_run_id`), from the `parent_build_manifest.json` in its folder at its pinned commit; both null when the folder has none. A release name is its current build, whose answer is not cached |
| `GET /api/microcosm/comparison-tree?country=<code>&a=<build>&b=<build>&mode=reported\|shared&part=<part>` | Build an ordered pair once when absent, then stream its immutable comparison-tree parts |
| `GET /api/microcosm/target-diagnostics?release=<id>&...` | Faceted per-target diagnostics for a published release |
| `GET /api/microcosm/target-investigation?target=<id>&release=<id>` | Copyable investigation packet for one published target: fit evidence, chronicle metadata, artifact paths, repo searches, and next checks |
| `GET /api/microcosm/compare?a=<id>&b=<id>` | Version-over-version diff |
| `GET /api/microcosm/builds?country=<code>&source=local\|staging` | Every build run from one source as a stage timeline |
| `GET /api/microcosm/builds/run?id=<run_id>&country=<code>&source=local\|staging` | One run's timeline and completion forecast, with stage-time and gate-failure statistics for its pipeline |
| `GET /api/microcosm/staging/runs` | List staging build runs, each with the collector's state when it has a record of the run (`state_source`, Hugging Face values in `hugging_face_*`, and `collector_note` when the collector is unavailable), and the staged builds in `staged_bundles` (see below) |
| `GET /api/microcosm/staging/run?id=<run_id>` | One staging run's progress, its state as in the run list (`state`), and its candidate diagnostics: an uploaded `calibration_diagnostics` telemetry artifact, or the `calibration_diagnostics.json` of the dataset bundle the run staged under `staged/<run_id>/` in the country's release or staging repository (read at the commit the run recorded, digest-verified); and `staged_bundle`, the staged build of that ID (see below) |
| `GET /api/microcosm/staging/target-diagnostics?id=<run_id>&...` | Faceted diagnostics for a staging candidate once diagnostics exist |
| `GET /api/microcosm/staging/compare?run=<run_id>&release=<id>` | Diff a staging candidate against a release build: without `release`, a current build (see below) |
| `GET /api/microcosm/staging/target-change-tree?run=<run_id>&release=<resolved_id>&mode=reported\|shared&...` | One hierarchy level of weighted target-error changes for a staging candidate and an explicit current release |

A staged build is a finished build's files under `staged/<run_id>/` in the
country's staging repository, with the staged manifest and the verification
report the build wrote. The run list's `staged_bundles` holds each staged build
that the collector's staging index records and has not marked removed, newest
first:

| Field | Meaning |
|---|---|
| `run_id` | The staged folder's ID; a run of the same ID in `runs` is the run that staged it |
| `staged_at` | The date of the folder's last commit |
| `expires_at` | When the folder may be deleted, from its staged manifest; null when it records none, or a value that isn't a UTC time (then `problem` says so) |
| `verdict` | `passed` or `failed`, from its verification report; null without a usable report |
| `release_candidate` | Whether the report marks the build as a release candidate |
| `release`, `build` | The release and the build the report names |
| `has_run` | `runs` lists a run of the same ID: one the collector's staging index holds and has neither marked removed nor refused. When false, the run answer holds no run documents for this ID |
| `problem` | Why the collector couldn't read the folder's files; null when it could |

The run answer's `staged_bundle` is null when no such staged build exists, and
otherwise holds these fields and the report's `modes` (each check group's
`enforce`, `report` or `skip`), `blocking` (each group's failed checks), `waived` (each
group's waived checks) and `verified_at`, with `report_problem` when the stored
copy of the report can't be read. A staged build without a run has `state`
null, and its candidate diagnostics are the `calibration_diagnostics.json` its
staged manifest lists, read from its stored calibration tree.

Each release's current build is the build the country's `releases.json` names
as that release's `current`, read from the collector's stored copy on every
request. An empty `release` is the default release's current build and a
release name is that release's; `release=latest` is not found (HTTP 404). A
current build whose calibration tree the collector has not stored yet answers
HTTP 409 with `{"error": "current_build_not_stored", "country", "release",
"build", "release_id", "detail"}`, never another build.

Without `release`, `/api/microcosm/staging/compare` compares a staged build
whose report names a release with that release's current build. It compares
any other candidate with a current build:

- **Local-area candidates.** A run is a local-area candidate when the
  `pipeline.id` its `run_manifest.json` records is one of the country's
  `staging.local_area_pipelines` in the country registry. The UK lists
  `uk-local-candidate`; no other country lists any, so their run manifests are
  not read for this. A local-area candidate is compared with the current build
  of the release whose role is `local_area`. Without one, the request is not
  found (HTTP 404); it is never compared with the national build instead.
- **Every other candidate** is compared with the default release's current
  build.

The response's `comparison_release` names the build compared with:

| Field | Meaning |
|---|---|
| `release_id` | The build compared with (`<release>/<build>`), the same as `a.release_id` |
| `release` | Its release |
| `build` | Its build |
| `local_area_candidate` | Whether the run is a local-area candidate; for a staged build whose report names a release, whether that release's role is `local_area` |

An explicit `release=<id>` is compared as requested, and `comparison_release`
is null.

The staging target-change route supports two comparison modes. `reported` uses
each release's actual target weights and complete target surface, including
added and removed targets. `shared` restricts the calculation to shared targets,
normalizes each release's weights over that shared set, averages the two shares
target by target, and applies the resulting pooled weights to both releases.

Version and staging comparisons use the same normalized target matcher. It first
matches an exact period-normalized target name, then a unique Chronicle fact key,
then an exact structured source/statistic/measure/dimensions identity. A key must
identify one remaining target on each side; ambiguous keys are reported and left
unmatched. Comparison responses include the representation of each target, the
matching method, both release identifiers, and counts by matching method.

## Calibration target investigations

The dashboard identifies discrepancies. Determine their cause from a target
investigation packet, release artifacts, and relevant source code by following
[the shared investigation workflow](docs/ai/workflows/investigate-microcosm-target.md).

```bash
node scripts/microcosm-investigation-packet.mjs \
  --release <release-id> <target-id> \
  --out investigations/latest-target-packet.json
```

The workflow separates reviews of Chronicle source semantics, target
materialization, PolicyEngine model mapping, and calibration calculations before
combining their evidence into one report.

## Develop

```bash
make install   # cd frontend && bun install
make dev       # first available loopback port, starting at 3000
make typecheck # tsc --noEmit
make test      # frontend data and development-launcher tests
make build     # next build
```

The development launcher prints the selected dashboard URL and records its port
in `frontend/.next/dev-port`. Set `PORT` to begin the search at a different
port; if that port is occupied on the IPv4 or IPv6 loopback address, the
launcher increments by one until it finds a port that is free on both network
families. Next.js binds to `127.0.0.1`, and the launcher prints that exact URL
to avoid hostname resolution selecting a different local process.

Run the Python Chronicle evaluation harness and its public numerical adapter
validation manually when reviewing Chronicle or dependency updates:

```bash
uv run python scripts/verify_evaluation_harness.py
```

The hosted variable lookup has a separate Python environment in
`backend/requirements.lock`. Its US/Core/SPM pins protect the existing model;
update them together with the certified Microcosm data release. Do not use the
root evaluation lock to install this service. Check the hosted assembly without
loading a population with:

```bash
uv venv --python 3.12 .tmp/hosted-runtime
uv pip install --python .tmp/hosted-runtime/bin/python \
  --require-hashes -r backend/requirements.lock
uv pip install --python .tmp/hosted-runtime/bin/python \
  'pytest>=8.3,<9' httpx==0.28.1 modal==1.5.5
uv pip check --python .tmp/hosted-runtime/bin/python
UV_PROJECT_ENVIRONMENT=.tmp/hosted-runtime uv run --no-sync \
  python frontend/scripts/verify_hosted_runtime.py
UV_PROJECT_ENVIRONMENT=.tmp/hosted-runtime uv run --no-sync \
  python -m pytest frontend/tests -q
```

The hosted lookup accepts only the reviewed 2024 period. It passes a one-year
`USMultiYearDataset` to the pinned country package so that the package does not
create unused later-year copies of the input population.

Production deployment runs automatically after the exact `main` commit passes CI. The
workflow deploys a commit-specific Modal backend first, builds an unaliased Vercel
production candidate against that backend, runs real national and state calculations,
and promotes the frontend only after those checks pass. Vercel Git deployment is disabled
for `main` but remains enabled for pull-request previews. See
[the hosted runtime procedure](frontend/HOSTED_RUNTIME.md#automated-production-deployment)
for required secrets, project identities, verification, and rollback.

`/api/microcosm_variable?metadata=1` reports installed packages and the deployment
commit, when available, without downloading a dataset. The mounted equivalent
is `/calibration/dashboard/api/microcosm_variable?metadata=1`. Its
`data_configuration` describes repository settings, not a verified loaded
release. Calculation responses include observed `runtime` versions. See
[the hosted runtime procedure](frontend/HOSTED_RUNTIME.md) for the separate
canonical model/data migration and deployment verification gates.

See [the Chronicle update workflow](docs/chronicle-update-workflow.md) for the
optional Microcosm and ACS inputs and the separate full-artifact command.
See [calibration tree artifacts](docs/calibration-tree-artifacts.md) for the
breadth-first folder schema, filtering indices, the Hugging Face webhook, Vercel
Blob authentication and cache behavior.

The US variable-calculation service uses its reviewed immutable release. Leave
`POPULACE_HF_REPO` and `POPULACE_HF_REVISION` unset for that service; conflicting
overrides fail validation. Dashboard release discovery is separate: automated
publication resolves Hugging Face sources to exact commits and records every
immutable build in the dashboard's Vercel Blob manifest. The dashboard resolves
both current and historical calibration maps through that manifest and uses a
content-derived build artifact ID as the CDN path. Optional
`POPULACE_UK_HF_REPO`, `POPULACE_UK_HF_REVISION` configure the UK;
and `POPULACE_BE_HF_REPO`, `POPULACE_BE_HF_REVISION` for Belgium. The Belgium
repository defaults in code to `policyengine/populace-be-private`. The release and
staging calibration views read the collector's calibration tree store, which keeps a
copy of each build's original files, each country's `releases.json` and the files of
every staging run, so they need no Hugging Face token. The Hugging Face webhook reads
nothing from Hugging Face either: it asks the collector to queue calibration-tree builds
and to post the Slack release alerts. Each country with the
`staging` capability declares its own staging repository in the country
registry; it never falls back to another country's repository. US staging
defaults to `policyengine/populace-us-staging`; override it with the
backward-compatible `POPULACE_STAGING_HF_REPO` and
`POPULACE_STAGING_HF_REVISION` variables. UK staging defaults to the private dataset
`policyengine/populace-uk-staging`; override the dataset or revision with
`POPULACE_UK_STAGING_HF_REPO` or `POPULACE_UK_STAGING_HF_REVISION`. Belgium staging
uses the private dataset that its registry entry names
(`COUNTRY_REGISTRY.be.staging.repo` in `@policyengine/calibration-tree/countries`), and
has no override variables. The US and UK settings name the repository the pages link to;
the run files are read from the collector's copies. Never use a `NEXT_PUBLIC_` variable
for a private-repository credential.

A staging registration may also list `local_area_pipelines`: the
`pipeline.id` values, as run manifests record them, of pipelines whose
candidates are local-area builds. The Staging page and
`/api/microcosm/staging/compare` compare those candidates with the current
build of the release whose role is `local_area` instead of the default
release's, and the page names that release in its validation table and
calibration map. The UK lists
`uk-local-candidate`, Microcosm's local-area candidate pipeline; its national
attempts run `uk-frs-calibration`. A country that lists none is unaffected.

The staging contract fixtures under
`packages/calibration-tree/src/fixtures/staging-contract/` in
PolicyEngine/microcosm-collector, the calibration tree package's source, are
byte-identical copies of Microcosm's canonical producer fixtures. The package's
consumer tests pin each version's `SHA256SUMS` digest and verify every listed
file. A contract change must update the canonical Microcosm fixture, its digest
manifest, the collector's copy and both repositories' contract tests, then
release a new package version and raise the dashboard's pinned version. The
build monitor's tests read copies of three version 3 runs, in
`frontend/lib/microcosm/fixtures/staging-contract/`; update those too.

## License

PolicyEngine releases its code in this repository under the [MIT
License](LICENSE), and the documentation and other prose it wrote here under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Third-party
reports, data and vendored files keep their own terms.

The hosted backend and the optional `microcosm` extra depend on `policyengine`
with its `us` extra, which brings in `policyengine-us` and
`policyengine-core`; all three carry
[AGPL-3.0](https://www.gnu.org/licenses/agpl-3.0.html). The MIT License covers
PolicyEngine's code in this repository on its own. A combined work that
includes any of those packages, such as a deployed application, falls under
AGPL-3.0 as a whole.
