# Calibration build and comparison artifacts

The calibration explorer reads precomputed schema-6 JSON from private Vercel
Blob storage. The browser does not download calibration diagnostics or rebuild
the hierarchy. Schemas 1 through 5 are unsupported.

## Code

The builder, the schema-6 types, parsers and serializers, the Blob I/O and the
release and staging readers are the npm package
`@policyengine/calibration-tree`. Its source is `packages/calibration-tree` in
[PolicyEngine/microcosm-collector](https://github.com/PolicyEngine/microcosm-collector),
which publishes a new version whenever a merged change raises the package's
version. The dashboard pins one published version in `frontend/package.json` and
imports it through its subpath exports, such as
`@policyengine/calibration-tree/calibration-tree-bundle`. The package ships
TypeScript source, which Next.js compiles through `transpilePackages`. It imports
only its own modules, Node built-ins and `@vercel/blob`, and its boundary test
enforces that.

The package's `src/fixtures/calibration-tree-golden.json` records the exact
bytes the builder writes for representative inputs: US, UK and Belgium
releases, US and UK staging runs, a US and a UK release-to-staging comparison,
and the manifest holding every recorded build. The golden tests require every
change to reproduce it. Regenerate it only for an intended output change, as
the package's `src/test-support/calibration-tree-golden-cases.ts` describes.

To change the builder or the readers, change the package in the
collector and raise its version, then raise the pinned version here. The
dashboard's `bun run lint` typechecks the package modules it imports with the
dashboard's own `tsconfig.json` (`target` ES2017), which can refuse syntax the
collector's typecheck (`target` ES2022) accepts, such as regular-expression
features from ES2018 or later, so run it on the raised version before merging.

## Required Blob folder schema

```text
calibration-trees/
  manifest.json
  <country>/
    <build-artifact-id>/
      index.json.gz
      filter-index.json.gz
      target-summary-0001.json.gz
      target-summary-0002.json.gz
      ...
      target-details-0001.json.gz
      target-details-0002.json.gz
      ...
      tier-1.json.gz
      tier-2.json.gz
      ...
      tier-N.json.gz
```

`<build-artifact-id>` is a 64-character SHA-256 content identity. It is derived
from the schema version, country, build kind, source ID, and source artifact
digests. A Hugging Face commit remains provenance in `index.json.gz`; it is not the
Blob directory key.

Every decompressed JSON document declares `schemaVersion: 6`. Except for the
mutable `manifest.json`, Blob stores the canonical JSON as gzip bytes and the
path ends in `.json.gz`. Publication refuses to replace an existing part with
different decompressed JSON.

- `manifest.json` lists every published release build and finalized staging
  build, and points to the current release build for each country.
- `index.json.gz` contains build provenance, filter options, both root hierarchy
  levels, comparison metadata, and descriptors for all other parts.
- `tier-N.json.gz` contains every hierarchy level exactly `N` selections from a
  root. Tier numbers are contiguous.
- `filter-index.json.gz` contains only filter-value posting lists keyed by target
  ordinal.
- `target-summary-NNNN.json.gz` contains compact target identities, weighted-error
  inputs, comparison keys, and the hierarchy fields needed to compare builds.
- `target-details-NNNN.json.gz` contains complete target records for one
  contiguous ordinal range.

Comparison bundles use the same directory but deliberately omit
`target-details-NNNN.json.gz`. Their build IDs are derived from the ordered
source build IDs and comparison mode. They are not listed as selectable source
builds in `manifest.json`.

## Target ordinals and target shards

Every target receives a zero-based ordinal within one build. The ordinal is not
stable across builds. Numeric ordinals keep hierarchy membership and filter
postings smaller than repeated string IDs and allow the browser to represent
membership with a `Uint8Array`.

For release and staging builds, `index.json.gz` maps ordinal ranges to both
summary and detail files:

```json
{
  "part": "target-details-0003",
  "startTargetOrdinal": 8000,
  "endTargetOrdinalExclusive": 12000
}
```

To locate ordinal 8017, the reader selects the descriptor whose half-open range
contains 8017 and reads offset 17. Summary and detail descriptor ranges each
cover every target exactly once without gaps or overlaps. No per-target shard
pointer is stored.

The builder preserves ordinal order and limits each summary file to 8,000,000
raw UTF-8 bytes and each detail file to 4,000,000 raw UTF-8 bytes. It measures
the complete canonical JSON file, including metadata and punctuation.
Publication fails when one target does not fit or when either file class would
require more than 9,999 shards.

## Comparison-ready target summaries

Each target-summary record publishes one compact comparison record containing:

- normalized base name;
- Chronicle fact key, when present;
- structured source, variable, measure, and dimension identity;
- target representation;
- program, geography, dimension, and display fields;
- benchmark, estimate, weight, weight share, scale, capped error, and final
  loss contribution.

Matching applies the existing priority order: normalized base name, unique
Chronicle fact key, then unique structured identity. Ambiguous keys remain
unmatched. Candidate hierarchy fields categorize shared and added targets;
current-build hierarchy fields categorize removed targets.

An uncached ordered build pair is calculated synchronously by the comparison
API. The server reads `index.json.gz` and all `target-summary-NNNN.json.gz` files from
each source, calculates reported and shared-target rows, builds both hierarchy
bundles without comparison detail shards, validates them, and uploads them.
Later requests address those immutable bundle IDs directly. Filter postings
and full source detail shards are not inputs to this calculation.

Each comparison summary records the current-build and candidate-build target
ordinals. After a user selects one comparison target, the target-detail API
uses those ordinals to read the two source indexes and only the source detail
shard containing each target. It combines those source records with the compact
comparison row and returns one target. This response is immutable and can be
cached by the CDN using the comparison build ID and target ordinal. Added or
removed targets read only the source side that exists.

## Publication flows

The telemetry collector ([PolicyEngine/microcosm-collector](https://github.com/PolicyEngine/microcosm-collector))
builds the calibration trees and writes their files and `manifest.json` to the
Blob store the dashboard reads. The dashboard writes only the comparison bundles
its own API creates. Two things start a build:

- **A build submission.** A submission builds the tree of one
  `releases/<release>/<build>` or `staged/<run_id>` folder.
- **The Hugging Face webhook.** A delivery from a registered repository asks the
  collector to queue one run for that country and kind. The run reads the
  repository at its head and builds what the collector's store lacks.

The webhook's request is the only automatic trigger for what no submission
builds: staging runs whose diagnostics are only in a staging repository's
`runs/<id>/`, and release builds whose submission was never made, failed or was
rejected. Each release run also ends by pointing the country's latest release at
the current build of `releases.json`'s default release. There is no scheduled
run, so a build that a lost request would have covered waits for the next
delivery for that country and kind, or for someone to run the collector's
`reconcile-calibration-trees` command by hand. A release repository without
`releases.json` gets no new tree from a run, which reports `no_releases_record`.

A run treats a build its store holds as finished. It does not check that the
stored tree's files are all present and does not restore missing ones, and
nothing else does so automatically.

The collector's README describes both paths, in "Building trees from
submissions" and "Queuing calibration tree builds".

### Release builds

```text
release repository update
  -> POST <basePath>/api/hf-webhook
  -> one POST /v1/calibration-tree-builds to the telemetry collector, kind
     release (see "Calibration-tree builds in the collector" below)
  -> one collector run, when the request's 10-minute window ends
  -> read releases.json at the head of main and list the builds it names
  -> skip builds the store holds and builds a submission is processing
  -> build and store the others, the current default build first
  -> point the country's latest release at releases.json's current build
```

#### Slack release alerts

The telemetry collector posts the release alerts to each country's Slack
channel (tracker task 6b · 15). For each update of a release repository's
`main`, the webhook asks it to, after the calibration-tree build request:

```text
release repository main update
  -> POST <basePath>/api/hf-webhook
  -> POST /v1/calibration-tree-builds to the telemetry collector (above)
  -> POST /v1/release-alerts to the telemetry collector, with the country,
     the repository and the commits before and after the update
     (see "Release alerts in the collector" below)
  -> the collector compares releases.json at the two commits and posts each
     change to the country's Slack channel
```

- The webhook reads nothing from Hugging Face and posts nothing to Slack. The
  Slack webhook addresses, which countries have a channel and the messages are
  the collector's (see the collector's README). The webhook asks for every
  release repository, Belgium included, and the collector posts only where a
  country has a channel.
- A new tag gets no alert of its own: `releases.json` records every build.
- A staging repository's update asks for no alerts.
- One Hugging Face webhook serves every watched dataset. If a long run of 503
  answers makes Hugging Face suspend it, deliveries stop for every repository,
  release and staging alike. To recover, see "Hugging Face webhook"
  below.

#### Microcosm release lines

Microcosm publishes a release line (microcosm#823) under a constant release id:
its files stay in one folder, `releases/<release id>/`, and each cut is an
immutable tag named `<release id>-<YYYYMMDDTHHMMSSZ>-<attempt>`. The folder on
`main` is a mutable copy of whichever cut was published last; a line published
for inspection only, such as the UK dense local-area line, has no copy on
`main` at all. The collector builds no tree from this layout. The rules below
are how the dashboard reads the manifest entries already published from it.

- A cut tag is a release build of its own. Its manifest entry has the tag as
  `releaseId` (and source ID) and records the folder as `releaseDirectory`.
  Readers fetch `releases/<releaseDirectory>/` at the entry's commit. Entries
  without `releaseDirectory` read `releases/<releaseId>/` as before.
- The release picker adds every published tagged build beside the folders on
  `main` and hides each folder that a tagged build is read from.

These rules apply to entries from a dataset repository with no `releases.json`
(next section).

#### Build folders and `releases.json`

A dataset repository with a root `releases.json` publishes every build in its
own folder, never changed after publishing, and that record names every build
and each release's current build:

```text
releases.json
releases/<release>/<build>/release_manifest.json
releases/<release>/<build>/calibration_diagnostics.json
releases/<release>/<build>/...
```

`releases.json` follows microcosm-emitter's
`microcosm_emitter_interface.releases` (microcosm-emitter#24), whose release
writer is the only program that changes it. `release-record.ts` reads it with
the same rules: at most 4 MiB, exact keys, `schema_version` 1, safe release
and build names, each `current` listed and not withdrawn, and `default`
listed. (JavaScript reads a `schema_version` of `1.0` as 1, which the writer
refuses; the writer itself writes `1`.) For such a repository the dashboard
reads `releases.json` and nothing else: no tags, no `latest*.json` pointer
files and no listing of `releases/`.

Every reader finds the layout the same way, whatever the country: it asks
Hugging Face for `releases.json` (the collector's run at the repository's head,
the release picker and the Staging page at the configured
revision). No country registration names the layout.

- Only Hugging Face's 404 for the file means the repository has no
  `releases.json`. The release picker then lists the repository's folders under
  `releases/` on `main` beside the tagged builds the manifest records, and a collector
  run reports `no_releases_record`. A 404 whose
  error code (`X-Error-Code`) is `RepoNotFound` or `RevisionNotFound`, any
  other failure, and a record the writer's rules refuse are errors: the
  release picker answers 502 for that country, the collector's run stores
  nothing for that repository and leaves the latest release as it was, and a
  local-area Staging candidate has no comparison baseline. No reader falls back
  to the folder listing.

- A build's release id is its folder, `<release>/<build>`. Its manifest entry
  records no separate `releaseDirectory`, and readers fetch
  `releases/<release>/<build>/` at the entry's commit.
- The collector's run reads `releases.json` at the head of `main` and builds
  every listed build the store lacks, whose folder holds
  `calibration_diagnostics.json` and whose `release_manifest.json` names the
  same `release` and `build`. The build is pinned to the newest commit behind
  its folder's files and dated by its `published_at`, so a build copied into
  its folder later keeps its original date.
- The collector records the current build of the record's default release as
  the manifest's latest release. While the record names none, or the store has
  no tree for that build, that entry stays as it was. The dashboard doesn't
  read it: each page reads each release's current build from the collector's
  copy of `releases.json` on every request, and a current build whose tree the
  store doesn't hold yet is shown as "No stored calibration tree yet".
- Entries published from tags or release folders stay in the manifest and
  stay readable by their ids. The collector does not rebuild them, and the
  picker no longer lists them.
- The deployment check, run before and after promotion, requires the default
  release's current build to be listed. While the store holds no tree for that
  build, it requires the release inventory to name the build in
  `current_builds` as the default release's current build without a stored
  tree instead.
- The release picker lists every build `releases.json` names, dated by
  `published_at`, with its release's role (the default release is the
  default dataset; Microcosm's roles are `national` and `local_area`) and its
  `withdrawn` flag. A build is selectable for comparison once its tree is
  published. A withdrawn build stays listed and selectable, labelled
  "Withdrawn".
- The Staging page compares a local-area candidate with the current build of
  the release whose role is `local_area`, and never with the national build
  when that release has no current build or its tree isn't stored yet.
- Every release id the dashboard accepts may be a build folder,
  `<release>/<build>`, including the Staging target-change view's; the
  "View on Hugging Face" link opens the folder at the build's pinned commit,
  since a build folder has no tag.

### Finalized staging builds

```text
staging repository main-branch update
  -> POST <basePath>/api/hf-webhook
  -> one POST /v1/calibration-tree-builds to the telemetry collector, kind
     staging (see "Calibration-tree builds in the collector" below)
  -> one collector run, when the request's 10-minute window ends
  -> list the runs in the staging repository's runs/<id>/ folders at its head
  -> copy each run's changed files to staging-run-files/<country>/
  -> build, or replace, the tree of each run with diagnostics, whatever its
     status, newest first
```

The collector's README describes the job's limits and which runs it covers.
The Candidate tab polls every 30 seconds; an unfinished run's state comes
from the collector's telemetry when the page asks for it.

A staged dataset's diagnostics are the `calibration_diagnostics.json` its
receipt records or, failing that, the one `<dataset>.diagnostics.json` it
records: Microcosm's UK local lane stages its outputs under the dataset's own
stem. A receipt recording several stem files has no target view.

The dashboard's own staging reads make no Hugging Face request. The Candidate
tab lists the collector's copies of the runs' files (`staging-run-files/<country>/`
in the store), and a run's calibration views read the copies of the original
files of the run's stored tree, whether its diagnostics came from the run folder
or its staged bundle. A run with diagnostics shows them once the collector has
built its tree and, when the run's files declare the diagnostics' digest (in
a structured run manifest or a staged bundle's receipt), only while the tree
holds those diagnostics. A version 1 run's reform validation is the copy of
its top-level `reform_validation.json`; a version 2 or 3 run's is the copy of
`artifacts/reform_validation.json`, shown only when its run manifest declares
a `reform_validation` artifact with that copy's digest. While a run's copy records no end and the page's
state for it comes from the collector's record, its Stage timeline and
calibration progress come from that record too. The Stage timeline lists the
record's stage changes, including the stage ends the emitter adds, and its
calibration events, in the record's order. It leaves out heartbeats
(including those whose reading the collector removed) and progress reports,
which no run's events file holds; a progress report is an event other than a
calibration event whose details hold both `done` and `total`, whatever its
status. Within a size limit, the newest stage changes are kept first and the
newest calibration events fill what is left; the calibration progress keeps
its newest events within a limit of its own of the same size. The release
pages read each build's copies of its original files and the copy of
`releases.json` the same way.

## Browser loading

For a release map:

```text
GET /api/microcosm/tree?country=us&release=<release>&part=index
  -> resolve release through calibration-trees/manifest.json
  -> 307 to build=<exact-build-artifact-id>
  -> stream index.json.gz with Content-Encoding: gzip
  -> render the root
  -> start filter-index, every target-summary shard, and every tier request concurrently
  -> fetch one target-details-NNNN part only after target selection
```

For an immutable comparison:

```text
GET /api/microcosm/comparison-tree
    ?country=us&a=<build-a>&b=<build-b>&mode=<reported|shared>&part=index
  -> build and persist both modes if absent
  -> 307 to build=<exact-comparison-build-id>
  -> use the same concurrent tier loading behavior
  -> fetch /comparison-tree/target-detail only after target selection
  -> read only the source detail shard(s) containing that target
```

Query keys include country, ordered source build IDs, comparison mode, exact
output build ID, and part. Switching builds therefore cannot display a cached
part from another build.

## Filtering indices

Hierarchy levels, groups, and nodes store sorted target ordinals.
`filter-index.json.gz` stores postings for geography level, geography, fit band,
comparison fit, and calibration status. Target-summary shards store the compact
metric inputs used to recalculate visible aggregates after filtering.

Geography values are the labels `buildCalibration` produces, so a label that
more than one geography level uses in a build carries its level, such as
"Ashfield (constituency)" and "Ashfield (local authority)" (see
[Geography labels shared by several levels](calibration-map-hierarchy.md#geography-labels-shared-by-several-levels)).
A tree keeps the labels it was published with. Its build ID derives from its
inputs, not from the builder's code, so a tree published before that rule keeps
one merged label for both areas.

Geography nodes group rows by geography ID, and a geography that rows spell
more than one way is listed once (see
[Geographies spelled more than one way](calibration-map-hierarchy.md#geographies-spelled-more-than-one-way)).
Geography postings and the index's geography filter options use the node
labels: one posting per geography node, holding every target of that node, so
the Geography filter offers one option per geography and selects all of its
targets. Bundle validation compares each geography posting with the geography
root node of the same label. It cannot recompute them from the target
summaries alone, whose compact rows carry each row's own spelling and no
geography ID. Because the nodes and the postings come from the same labels,
validation also checks the postings against the target rows: they must be the
postings that `geographyLabeller` gives the target detail rows, which carry
the geography IDs, or the postings by each row's own spelling, as trees built
before geographies were grouped by ID have them. A comparison tree has no
detail rows and its compact rows carry no geography ID, so both rules give
each row's own spelling there. For rows that spell every geography one way,
labels, postings and files are unchanged.

A tree published before geographies were grouped by ID has one node and one
posting per spelling. Its nodes and postings agree with each other and with
each row's own spelling, so it still validates. The collector does not rebuild
a tree its store already holds.

The browser unions selected values within one category, intersects categories,
filters hierarchy memberships, and recalculates visible metrics from compact
per-target inputs. Target detail shards are not required for navigation,
filtering, aggregation, or comparison construction.

## Authentication

The browser never receives a Blob or Hugging Face credential. A browser that
sends `Accept-Encoding: gzip` receives the stored compressed bytes through the
same-origin API with `Content-Encoding: gzip`; the browser decompresses them
before `Response.json()` parses the document. A client that does not accept
gzip receives server-decompressed JSON.

### Vercel reads and lazy comparison writes

1. Connect the private Blob store to Production and Preview deployments.
2. Confirm the deployment has `BLOB_STORE_ID`.
3. Set server-only `BLOB_READ_WRITE_TOKEN`; lazy comparison creation requires
   write access.
4. Redeploy after changing credentials.
5. Confirm direct private Blob access fails while the same-origin dashboard API
   succeeds.

Never use a `NEXT_PUBLIC_` prefix for these values.

### Hugging Face webhook

Use one Hugging Face webhook for every registered production dataset. The
webhook URL is the stable, public production domain:

```text
https://calibration-diagnostics.vercel.app/calibration/dashboard/api/hf-webhook
```

Do not use a generated deployment URL or
`calibration-diagnostics-policy-engine.vercel.app`. Those URLs can require
Vercel authentication and are not stable webhook targets. The production
domain moves to new code only after the staged deployment is qualified and
promoted as described in
[Hosted variable runtime](../frontend/HOSTED_RUNTIME.md#promotion-and-rollback).

Configure the webhook for repository events and watch these datasets:

```text
policyengine/populace-us
policyengine/populace-us-staging
policyengine/populace-uk-private
policyengine/populace-uk-staging
policyengine/populace-be-private
```

Watch Belgium's staging repository too: the private dataset that its registry
entry names (`COUNTRY_REGISTRY.be.staging.repo` in
`@policyengine/calibration-tree/countries`).

Update this watched list whenever a non-fixture release or staging repository
is added to the country registry.

The webhook secret must be the same high-entropy ASCII value stored as the
sensitive Vercel Production variable `HF_WEBHOOK_SECRET`. Hugging Face sends it
in `X-Webhook-Secret`; the browser does not receive it. When
rotating the value, keep the webhook disabled, update Vercel, deploy and promote
the application, then update the Hugging Face setting before re-enabling the
webhook.

After enabling the webhook, send an authenticated release `main`-update
payload with the repository's current commit SHA as both `oldSha` and
`newSha`, so that it announces nothing: the collector compares `releases.json`
at the same commit twice. Require an HTTP 200 answer whose `tree_build.status`
and `release_alerts.status` are each `queued` or `already_queued`. Don't
replay an earlier delivery from the Hugging Face Activity page for this: a
replay of an update that published, promoted or withdrew a build asks the
collector for its alerts again, and the collector may post them again (see
"Release alerts in the collector" below). Then send one authenticated staging
`main`-update payload and require the same `tree_build` statuses. Both requests
are safe to repeat: a run builds only what the collector's store lacks.

Failure meanings and recovery:

- `401` from the application means the Hugging Face and Vercel secrets differ.
- A Vercel authentication response means the webhook targets a protected URL
  instead of the public production domain.
- A `tree_build` with `status: "failed"` in a 200 answer (see "Calibration-tree
  builds in the collector" below) means the collector did not queue the build,
  for a reason a retry cannot change, and the delivery's release-alert request
  was still sent. The function log names the cause. A 401 or 403 from the
  collector means it refused the deployment's Vercel OIDC token or does not list
  the deployment as a tree-build caller; a 404 means its tree-build endpoint is
  not enabled; a 422 `repo_not_registered` means the dashboard's configured
  repository differs from the collector's. Don't replay a delivery answered 200
  to retry its build request: for a release repository's `main` update, a replay
  also asks for its release alerts again. Once the cause is corrected, any of
  these queues a build of everything the collector's store lacks for that
  country and kind, without a repeated alert:
  1. Wait for the next delivery for that country and kind.
  2. For a staging repository, replay one of its `main`-update deliveries. A
     staging delivery asks for no alerts.
  3. For a release repository, send one authenticated release payload whose
     only entry is a `refs/heads/main` update with the repository's current
     head commit as both `oldSha` and `newSha`. It queues a release build, and
     its release-alert request announces nothing, since `releases.json` is the
     same at both commits.
- A `release_alerts` with `status: "failed"` in a 200 answer (see "Release
  alerts in the collector" below) means the collector did not take the
  release-alert request, for a reason a retry cannot change, so that update's
  alerts were not posted. The collector's answers mean what they mean for the
  build request above. Once the cause is corrected, replay that delivery: the
  collector did not queue its alerts, and the repeated build request is safe.
- A `release_alerts` with `status: "not_sent"` means a commit of the `main`
  update is not 40 lower-case hexadecimal characters, which the collector would
  refuse, so the webhook did not ask. To announce such an update, send one
  authenticated release payload with a `main` entry from the last commit before
  it to its new commit.
- `503` from the application means a failure that may pass, and its `detail`
  says which: "Unable to queue the calibration tree build; retry the delivery."
  or "Unable to ask the collector to post the release alerts; retry the
  delivery." (the collector answered 5xx or 429, could not be reached, did not
  answer in time, or its 202 answer's body could not be read). Hugging Face
  retries the delivery, which sends its requests again. Hugging Face documents
  no limit on those retries and no guarantee that the Activity page shows an
  event's last answer, so follow these steps whenever deliveries were answered
  503, whether or not the webhook was suspended. The function logs are the
  record of each answer: every delivery that starts a build logs "Answered 503
  to" or "Answered 200 to", followed by its `Webhook-Id`, repository, ref and
  commit and, when it updates `main`, the range of `main` commits it covered. A
  200 entry ends with the `tree_build` status and, for a release repository's
  `main` update, the `release_alerts` status. A retry or replay keeps the
  delivery's `Webhook-Id`, so the latest entry for an ID is its latest answer.
  The 503 entries are at error level and the 200 entries at info level, so do
  not filter the logs by level. Vercel keeps function logs for a limited time
  that depends on the plan. For older deliveries step 3 has only the Activity
  page's status codes to go on, which may not show an event's last answer, so
  alerts can then be lost or repeated. Say so when reporting the incident.
  1. Correct the cause, and if the webhook is suspended, re-enable it.
  2. Give Hugging Face's own retries time to run, then read the logs again. The
     collector answers a repeated release-alert request `already_queued` only
     while Cloud Tasks still reserves the first request's task name, which it
     does for a while after the task has run, so a replay that comes after that
     can post the delivery's alerts twice. Hugging Face publishes no retry
     schedule and does not say whether a replay cancels a retry, so this cannot
     be ruled out. A repeated alert is the lesser failure: a delivery that is
     never answered 200 may post none.
  3. Find the deliveries whose latest entry is "Answered 503 to". For a release
     repository, replay every one of them, oldest first, from the Activity
     page. Each covers its own
     pair of commits, so replaying only the latest would lose the earlier
     updates' alerts. Don't replay a delivery once it has been answered 200: the
     collector was asked for its alerts. A staging repository has no alerts to
     lose, and one request covers everything the store lacks: if no later
     delivery from that repository was answered 200, replay only its newest
     such delivery. A delivery that failed before reaching this code, such as a
     `401`, a Vercel authentication response or a platform error, leaves no log
     entry. Find those by their status on the Activity page and treat them the
     same way.
  4. Cover the updates no delivery announced: those of failed deliveries that
     step 3 could not recover, and, if the webhook was suspended, those made
     during the suspension. Assume Hugging Face delivered nothing for the
     latter: its documentation does not say. Take the time of the suspension
     from Hugging Face's notification email or the Activity page. For each
     release repository with such updates that moved `main`, send one
     authenticated release payload with the repository as `repo.name` and one
     `main` entry in `updatedRefs`. Its `oldSha` is where the earliest such
     update starts: the `oldSha` of that failed delivery, from its log entry or
     its payload on the Activity page, or else the last `main` commit before the
     suspension. Its `newSha` is the last `main` commit made before you
     re-enabled the webhook, or the current head if the webhook was not
     suspended. The first new delivery after re-enabling logs the commit it
     starts from, which should be this `newSha`. The collector announces the net
     change once, so a build both published and withdrawn in that range is
     announced only as published. New tags need no entry: they get no alert of
     their own, and the `main` entry queues the build.

     For each staging repository with such updates, send one `main`-update
     payload with its current head as both `oldSha` and `newSha` to queue its
     build. Require a 200 whose `tree_build.status` (and, for a release
     repository, `release_alerts.status`) is `queued` or `already_queued`.
     Hugging Face does not retry a payload sent by hand, so send it again after
     a 503. One payload covers one range, so updates already announced inside
     it are announced again. Accept that, and never start `oldSha` later than
     the earliest unannounced update: a repeated alert is the lesser failure.
- A queued build that fails is reported by the collector, not by the webhook:
  see the worker job's logs and the `calibration_tree_build_requests` table, which
  the collector's README describes under "Queuing calibration tree builds".
- Hugging Face retries non-2xx deliveries and can suspend a repeatedly failing
  webhook. To recover, follow the steps for `503` above; see the
  [Hugging Face delivery and retry documentation](https://huggingface.co/docs/hub/webhooks#delivery-and-retries).
  It also limits each webhook to 1,000 triggers per 24 hours and does not say
  whether retries or replays count, or what happens to events over the limit. A
  UK staging build can make about one commit every 50 seconds, which would pass
  that limit if it continued for a day. If the Activity tab shows that the limit
  may have been reached, treat the time from the last event listed before the gap
  to the first event after it as a suspension in step 4.

There is no scheduled run. A later delivery for the same country and kind queues
a run that builds everything the collector's store lacks. The collector's own
settings decide whether it accepts these requests.

#### Calibration-tree builds in the collector

For each delivery that starts a build (a staging repository's last `main`
update; a release repository's newest new tag, else its last `main` update), the
webhook asks the telemetry collector to queue a calibration-tree build of that
country and kind:

```text
POST <MICROCOSM_TELEMETRY_COLLECTOR_URL>/v1/calibration-tree-builds
Authorization: Bearer <the deployment's Vercel OIDC token>
Content-Type: application/json

{"country": "uk", "kind": "staging", "hf_repo": "policyengine/populace-uk-staging",
 "hf_ref": "refs/heads/main", "hf_commit": "<40 lower-case hex>"}
```

- `country` is the dashboard's country code (`us`, `uk` or `be`), and `kind`
  is the repository's registration, `release` or `staging`.
- `hf_repo` is the repository's name as the dashboard is configured with it
  (the registration's name, or its `repo_env` override), not the delivery's
  spelling, whose letter case may differ. The collector accepts only its own
  repository for the country and kind and refuses any other name with 422
  `repo_not_registered`.
- `hf_ref` is the triggering ref (`refs/heads/main` or `refs/tags/<tag>`) and
  `hf_commit` its new commit. The collector only records them, and refuses the
  whole request for a malformed one, so each is left out when it breaks the
  collector's pattern.
- The token is read with `getVercelOidcToken()` (`@vercel/oidc`) for each
  request, never when the server starts. It is sent whatever
  `MICROCOSM_TELEMETRY_VERCEL_OIDC` says: that setting chooses only how the
  build monitor reads the collector.
- The request is the delivery's first, before the release-alert request. One
  15-second deadline covers the token read, the request and its answer.
- The collector queues one build of everything its store lacks for the country
  and kind, and answers 202 with `queued`, or with `already_queued` when the
  build of that country and kind for the current 10-minute window is already
  queued.

The address is `MICROCOSM_TELEMETRY_COLLECTOR_URL`, the build monitor's
setting, read when the server starts, with the build monitor's rules: HTTPS,
except on `localhost` or `127.0.0.1`, no credentials, query or fragment, and
any trailing slash removed. The webhook needs no read credential. Unset, the
webhook sends no request. An invalid value does not stop the webhook: each
delivery reports its requests as failed.

The answer's `tree_build` reports the request:

- `{"status": "queued" | "already_queued", "task_id", "not_before"}`, copied
  from the collector's 202 answer;
- `{"status": "failed", "detail"}` for any other answer, a timeout, a network
  failure, a token that could not be read, or an invalid address. `detail` is
  a fixed sentence naming the collector's HTTP status or the kind of failure;
  it never holds the collector's answer, the address or the token. The cause
  is logged as "Calibration tree build request to the collector failed", with
  the collector's status and at most 200 characters of its answer or, when
  the request or its answer's body failed, the error and its cause (such as
  a failed DNS lookup, connection or TLS handshake), never the request's
  headers;
- `{"status": "not_configured"}` when `MICROCOSM_TELEMETRY_COLLECTOR_URL` is
  unset.

A delivery that starts no build has no `tree_build`. Otherwise the request's
result decides the webhook's status:

- **503, before the release-alert request,** when the failure may pass: the collector
  answered 5xx or 429, could not be reached or did not answer within the
  deadline, or the body of its 202 answer could not be read. The answer is
  `{"detail": "Unable to queue the calibration tree build; retry the delivery.", "tree_build":
  {...}}`, and the log entry says "answering 503". Hugging Face retries the
  delivery, which requests the build again and, for a release repository's
  `main` update, then sends the release-alert request.
- **200** otherwise: the build was queued, no address is configured, or the
  failure is lasting (any other collector status, a 202 that is not a queued
  build, an invalid address or a token that could not be read). A lasting failure
  is logged and does not stop the release-alert request.

Repeating the request is safe. Within one 10-minute window the collector answers
`already_queued`, and a later request queues one more run, which builds only what
its store still lacks.

The collector accepts the request only with a valid Vercel OIDC token of the
team its `TELEMETRY_VERCEL_OIDC_TEAM_SLUG` and `TELEMETRY_VERCEL_OIDC_TEAM_ID`
name, from a project and environment its
`TELEMETRY_VERCEL_OIDC_TREE_BUILD_CALLERS` lists. That list is separate from
the build monitor's readers, `TELEMETRY_VERCEL_OIDC_READERS`. While that list
is unset, or while the collector's artifact intake is off, the collector
answers 404. Those settings belong to the collector's deployment
([PolicyEngine/microcosm-collector](https://github.com/PolicyEngine/microcosm-collector)),
not to this repository.

#### Release alerts in the collector

For each update of a release repository's `main`, after the tree-build request,
the webhook asks the telemetry collector to post the update's Slack release
alerts:

```text
POST <MICROCOSM_TELEMETRY_COLLECTOR_URL>/v1/release-alerts
Authorization: Bearer <the deployment's Vercel OIDC token>
Content-Type: application/json

{"country": "uk", "hf_repo": "policyengine/populace-uk-private",
 "old_commit": "<40 lower-case hex, or null>", "new_commit": "<40 lower-case hex>"}
```

- `country` and `hf_repo` are as in the tree-build request. `old_commit` and
  `new_commit` are the `main` update's `oldSha` and `newSha`; `old_commit` is
  null for a `main` that had no commit before the update. A delivery with
  several `main` updates asks for its last one.
- An update with a commit that is not 40 lower-case hexadecimal characters
  sends no request, since the collector would refuse it. A warning is logged.
- The address, the token and the 15-second deadline are those of the tree-build
  request, with the token read again and a deadline of its own.
- The collector queues one job at once, its Cloud Task named after the country
  and the two commits, that reads `releases.json` at both commits and posts
  each change to the country's channel. It answers 202 with
  `{"status": "queued" | "already_queued", "task_id", "country"}`:
  `already_queued` while Cloud Tasks still reserves the name of a task for the
  same commits, which it does for a while after the task has run.
- The collector must serve this endpoint before a dashboard deployment that
  sends the request. Until then it answers 404, a failure a retry cannot
  change, and each update's alerts are not posted.

The answer's `release_alerts` reports the request with the shapes of
`tree_build` above, except that a queued request is `{"status": "queued" |
"already_queued", "task_id"}`, with no `not_before`, and one more:
`{"status": "not_sent", "detail"}` for an update that sent no request. The log names a failure as "Release alert request
to the collector failed". A release repository's `main` update has
`release_alerts`; any other delivery has none.

The request's result decides the webhook's status as the tree-build request's
does:

- **503** when the failure may pass. The answer is `{"detail": "Unable to ask
  the collector to post the release alerts; retry the delivery.", "tree_build":
  {...}, "release_alerts": {...}}`, and the log entry says "answering 503".
  Hugging Face retries the delivery, which sends both requests again. While
  Cloud Tasks still reserves the first request's task name, the collector
  answers the repeat `already_queued`, so the retry posts no alert twice.
- **200** otherwise. A lasting failure is logged, and that update's alerts are
  not posted (see "Hugging Face webhook" above).

The collector accepts the request from the callers it accepts tree-build
requests from (`TELEMETRY_VERCEL_OIDC_TREE_BUILD_CALLERS`). Its Slack settings,
and what it posts, belong to its deployment and are described in its README.

## Checking what a run would build

The collector's `reconcile-calibration-trees` operations command takes
`--country <cc>`, optionally `--kind release|staging`, and `--dry-run`, which
reports each build's outcome without writing to the store. The collector's README
gives the command and how to run it, under "Queuing calibration tree builds".

## Verification

Run from `frontend/`; `bun run lint` typechecks the dashboard, including the
package modules it imports:

```sh
bun test
bun run lint
bun run build
```

The package's own tests and typecheck run in the collector, from
`packages/calibration-tree/` (`bun test`, `bun run typecheck`).

Then verify that:

1. The manifest and all parts declare schema 6.
2. Every descriptor returns matching decompressed JSON, gzip size, and an ETag.
3. Root rendering does not wait for deeper tiers.
4. Filter, target-summary, and tier requests start concurrently.
5. No detail shard downloads before target selection.
6. Comparison bundles contain no target-detail shards.
7. Selecting a comparison target reads only its source detail shard(s).
8. An uncached comparison persists both modes and a repeated request reuses
   them.
9. Repeated exact-part requests report CDN reuse or a positive cache age.
10. Selecting targets in the first, middle and last detail shards shows each
    target's detail.
11. A target-detail failure stays inside its panel and leaves the map and the
    release selector in place.

Do not use browser automation or screenshots for visual verification. Provide
the local preview URL and ask a person to inspect build selection and map
behavior.
