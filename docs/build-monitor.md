# Build progress

The **Build progress** tab of Staging candidates
(`/microcosm/staging?view=progress`) shows a Microcosm build as it runs and
predicts when it will finish. The run selected on either tab carries over to
the other.
The URL always names the run shown, with the country
(`?view=progress&country=uk&run=<run id>`), so the address opens that run:
opening the tab writes the run it opens by default (a running run, else the
newest run that ended), and choosing a run writes that one. A run that
neither the collector nor the Hugging Face history holds for that country
gives way to the default run, in the URL too. Times are shown in the
browser's time zone, each with the zone's short name (such as "GMT+4" or
"EST").

The selected run is asked for again every minute while it runs, or while
asking for it fails (every 10 seconds from a local runs folder), and not on a
timer once it has finished, failed or gone silent. The run list, which is how a
new run appears, is asked for again every five minutes (every 10 seconds for
local run folders); when it gives the selected run another state, such as a
silent run that resumed, the run is asked for again.

## Sources

- **Hosted collector.** Current Microcosm builds automatically start a local
  telemetry emitter service. The build sends events to its private local
  socket; that service samples the build process tree, stores unsent events in
  a bounded SQLite retry queue, authenticates with the ambient Hugging Face
  credential, and delivers events to the hosted collector. The dashboard
  server receives the collector address from the deployment environment, and
  authenticates with either the collector's independent read credential or
  the deployment's own Vercel OIDC token (`MICROCOSM_TELEMETRY_VERCEL_OIDC`,
  see `frontend/HOSTED_RUNTIME.md`). None of these values belongs in
  documentation or browser-visible configuration. The collector's source,
  tests and deployment are in
  [PolicyEngine/microcosm-collector](https://github.com/PolicyEngine/microcosm-collector).

  A missing credential, a user outside the PolicyEngine Hugging Face
  organization, or an unavailable network does not stop a build. Events remain
  in the local retry queue for a later Microcosm run to deliver.

  The collector rebuilds each run's documents from its events. They declare
  `schema_version: 2` so the monitor reads them with the version 2 lifecycle,
  but they are the collector's own shape: they can carry version 3's `blocked`
  status, `block` and failure classes, and they are not validated against the
  staging contract (`staging-contract.ts`). That contract applies only to staged
  run documents, from the Hugging Face staging repository or a local run folder.
- **Historical Hugging Face telemetry.** During migration, the hosted view also
  reads version 1, 2 and 3 run documents from each country's Hugging Face
  staging repository, unless the server-only setting
  `MICROCOSM_BUILD_MONITOR_COLLECTOR_ONLY` is `1`. Then the Build progress tab
  reads only the collector: its run list asks Hugging Face nothing, a run the
  collector has no record of is not found, and without a configured collector
  the hosted runs are unavailable. The Candidate tab still lists runs from the
  Hugging Face staging repository and falls back to their Hugging Face states,
  whatever the setting. Unset, empty or `0` reads both sources; any other value
  is refused. A collector record replaces a historical record with the
  same run id, except that a collector record that stopped before the run
  ended never hides an end the Hugging Face copy recorded after the record's
  latest update. The Candidate tab applies the same rule to the runs it lists.

  Uploads to Hugging Face never pass through the collector, so its record
  always says delivery mode `collector` with no counts. A collector record
  that replaces a copy keeps the copy's upload record (files attempted and
  uploaded, or a failed write check), and a run's uploads show as `unknown`
  only when it has no copy that records them.

  Every Staging route reads the collector's run list (the country's 60 most
  recent runs) through one cache on each server instance. On Vercel the
  Candidate tab's selected-run route (`staging/run`, `maxDuration` 300) runs
  in a different function from the Build progress routes and the Candidate
  run list (120), because Vercel groups routes into one function only when
  their settings match, so it keeps its own cache. An answer is
  reused for 15 seconds, and a failed request is tried again on the next
  call. The Candidate tab waits at most 5 seconds for the list. After that it
  uses the list's latest earlier answer if that answered less than 60 seconds
  ago (two of its 30-second polls), and otherwise shows the Hugging Face
  states with a note; the late answer serves the next poll. A request still
  in flight is shared only for 5 seconds after it was made, and a later call
  makes its own request: once the Candidate tab has stopped waiting for a
  request, nothing keeps it running, and Vercel can suspend the instance
  with it in flight. Unless the collector is read with the deployment's
  Vercel OIDC token (`MICROCOSM_TELEMETRY_VERCEL_OIDC=1`, see
  `frontend/HOSTED_RUNTIME.md`), every collector request needs the collector's
  read credential from Google Secret Manager, and that read follows the same
  rule: a read still in flight is shared for 5 seconds after it began, and a
  read that answered is reused for 60 seconds after it began. A run's own
  record is read again only when its row in the collector's list changes
  (`updated_at`, `status`, `started_at`, `current_stage`, `ended_at` or
  `heartbeat_at`); an unfinished run's record is also read again once the
  copy is 5 minutes old, because events delivered late can change it without
  changing its row. The run detail reads through the same list and copy, and
  reads a run on its own only when it is older than the list's 60 runs or the
  list cannot be read.
- **Local run folders.** The dashboard can still inspect legacy or diagnostic
  run folders on the same machine. Point it at the directory that holds them:

  ```bash
  MICROCOSM_LOCAL_RUNS_DIR=/path/to/build/output make dev
  ```

  The server searches up to six levels below each directory (separate several
  with `:`) for folders that hold `progress.json` and `events.ndjson`, skipping
  checkpoint trees and hidden folders. Local runs are off unless the variable
  is set, so a hosted deployment never reads its own filesystem.

## Reading the collector

The dashboard server sends the collector's read credential in the
`X-Telemetry-Read-Token` header of each query
(`frontend/lib/server/microcosm/telemetry-collector-client.ts`). The credential
is not a deployment setting. The server fetches it from a Google Secret Manager
secret version (`frontend/lib/server/secret-manager.ts`), keeps the value in
memory for up to one minute, and after a failed fetch tries again on the next
request. It never reaches the browser and never passes through GitHub Actions.

The server reads three server-only, non-secret settings, each with a separate
value for production and preview:

| Setting | Value | Where production and preview get it |
|---|---|---|
| `MICROCOSM_TELEMETRY_COLLECTOR_URL` | The matching environment's collector address. It must use HTTPS, except on `localhost` or `127.0.0.1`. | Production: the GitHub `Production` environment variable of the same name, which `.github/workflows/deploy.yml` passes to `vercel deploy --env`. Preview: the Vercel project's settings. |
| `MICROCOSM_TELEMETRY_READ_SECRET_VERSION` | The full Secret Manager version resource of that collector's read credential: `projects/<project>/secrets/<secret>/versions/<number or latest>`. | The Vercel project's settings. |
| `MICROCOSM_TELEMETRY_GOOGLE_IDENTITY_PROVIDER` | The full Google Workload Identity provider resource that trusts this Vercel project: `projects/<project number>/locations/global/workloadIdentityPools/<pool>/providers/<provider>`. Read only on Vercel. | The Vercel project's settings. |

Without the first two, the dashboard doesn't query the collector and shows only
the historical Hugging Face runs. If a collector request fails, the tab still
shows the Hugging Face runs, and lists `collector` with the error under "Runs
that could not be read".

**On Vercel** (`VERCEL=1`), the server exchanges the deployment's Vercel OIDC
token for a Google access token through that provider, then reads the secret
version with it. This needs, once per environment and outside this repo:

- a provider that trusts the Vercel project's OIDC issuer and audience;
- access for the production identity to only the production read secret, and
  for the preview identity to only the staging read secret. Grant the access
  permission (`secretmanager.versions.access`) on each secret, not on the
  project.

**Local development** uses Google Application Default Credentials (for example,
after `gcloud auth application-default login`), with the same
`MICROCOSM_TELEMETRY_COLLECTOR_URL` and
`MICROCOSM_TELEMETRY_READ_SECRET_VERSION`. Your Google account needs access to
the chosen secret. No copied collector token or service-account key is needed,
and `MICROCOSM_TELEMETRY_GOOGLE_IDENTITY_PROVIDER` is not read.

**The production dashboard deploy** (`.github/workflows/deploy.yml`) checks only
that the read secret exists. `deploy-dashboard.sh check-read-secret-exists`
runs `gcloud secrets describe` for `TELEMETRY_READ_SECRET_NAME` in
`TELEMETRY_GCP_PROJECT_ID`, both variables of the GitHub `Production`
environment. That reads metadata, never the value, so it needs only
`secretmanager.secrets.get` on that secret. It doesn't show that the credential
works or that the Vercel identities can read it.

## Testing without a build

- **Replay a recorded run.** Any run folder (a build's local
  `staging/runs/<run_id>/`, or one downloaded from the staging repository)
  can be played back as a live run, compressed in time:

  ```bash
  cd frontend
  bun run replay:build-run --from <run folder> --to /tmp/replays --speed 4
  MICROCOSM_LOCAL_RUNS_DIR=/tmp/replays make -C .. dev
  ```

  At `--speed` above 1 the run outpaces the history its forecast compares
  against, so the expected finish runs long; use `--speed 1` to check the
  forecast itself.
- **Run a real UK smoke build.** The UK spine build runs end to end on
  Microcosm's synthetic fixture, with no licensed data or token, and writes
  real version 2 telemetry locally (the same command Microcosm's
  `integration-uk` CI job runs):

  ```bash
  cd <microcosm checkout>
  uv sync --all-packages --locked --extra uk
  uv run python tools/build_uk_frs_spine.py \
    --synthetic-fixture-dir packages/microcosm-graph/tests/fixtures/parity/uk_spine/sources \
    --spine-h5 /tmp/smoke/uk-smoke.h5 --sample-fraction 1.0 --sample-seed 42 \
    --smoke --staging-local-only --staging-dir /tmp/smoke/staging
  ```

  With `MICROCOSM_LOCAL_RUNS_DIR=/tmp/smoke` the run appears on the UK
  Build progress tab as it builds.
- **Unit tests** cover every telemetry schema, the forecast, gate refusals and
  local discovery: `frontend/lib/microcosm/build-monitor.test.ts` and
  `local-build-runs.test.ts`.

## Forecast

The forecast compares the run with finished runs of the same pipeline from
the same source (version 2 and 3 runs by pipeline id; version 1 US runs as one
release pipeline), up to the 12 most recent.

Smoke runs (run kind `smoke`) and dry runs (`dry_run`) form pipelines of
their own, labelled "(smoke)" and "(dry run)", with their own history and
forecasts. A dry run checks its configuration, pins its inputs and stops, so
it would otherwise count as a passed run that ended after its first two
stages. The UK spine build registers its own pipeline id, `uk-frs-spine`, so
it is never compared with the calibration runs that read its output.

Runs of one pipeline can still differ in what they do: UK local candidates kept
the pipeline id `uk-local-candidate` 0.1.0 when cloning and surface resolution
moved into target compilation (September against October 2026). So a past run
counts only when it went through the same stages as this run over the stretch
both reached; more than one stage, and more than a fifth of the stages, found in
only one of them mark a different stage sequence. Those runs are left out of the
forecast and of the stage and gate statistics the run detail returns. A stage
added to a long pipeline
(the FRS spine gains one every few weeks) does not split its history. Until a
run reaches the stage where the sequences part, older runs still count; a new
pipeline version from the producer is the reliable fix.

- The rest of the current stage comes from past durations of that stage that
  ran longer than this one has so far. When a stage reports progress (the
  calibration epoch counter, or `done`/`total`, `batch`/`batches` and similar
  detail pairs on its events), the measured rate sets a floor.
- Everything after the current stage comes from the time between that stage's
  end and the run's end in each past run, so gaps between stages count.
- Both scale by the run's pace: how long its finished stages took against
  their typical durations. Typical durations come only from runs that finished
  the stage; a stage that failed, or the last stage of a stalled run, stopped
  early and does not count.
- During calibration, the solver passes come from the epoch counter: it
  restarts at each pass, and each row names its phase (`size_search`,
  `size_refit`). The remaining solve is the rest of the current pass at its
  epoch rate, plus the size-search passes past runs needed beyond this run's
  count, each as long as this run's own search passes. Pass counts come from
  runs with the same stage sequence; when none has finished the solve, runs of
  the pipeline with another sequence stand in and the note says so.
- The 90% bound adds the two parts' spreads and stays at least 30% above the
  median, because a handful of runs understates the spread.

Replaying the 18 staging runs recorded by 2026-10-01 at 20%, 40%, 60% and 80%
of each finished run gave a median error of 21% of run time for UK national
calibration (20 checkpoints, 80% inside the 90% bound) and 17% for UK FRS
spine builds (12 checkpoints, 67% inside). UK local candidates vary in how many solver passes they run, so
their forecasts are poor until a pipeline has more runs.

The Timeline opens with the Whole run bar and the stage types. The caret
beside Whole run opens one row per stage, and splits a calibration stage into
its solver passes, each with its epochs and seconds per epoch, with time with
no epochs logged (before the first epoch, between passes, after the last) as
faint bars. The stage types are listed in the order the build first reached
them. Hovering a type shows its total time in the run and dims the other
types. Clicking one or more types leaves only their stages, in the bar
(renamed "Whole run (filtered)") and in the breakdown, laid end to end in the
order they ran so together they fill the bar (the other stages shrink to no
width, over 0.2 seconds unless the viewer asks for less motion); its axis then
counts time in those types, and the forecast band and the present are left
off. Hovering a
stage in the breakdown dims every other stage in the bar. Clicking a stage
narrows the Timeline to it in the same way, until it is clicked again; a
nested stage or solver pass narrows it to its top-level stage, and picking a
stage type or closing the breakdown shows every stage again. Each stage type has its own colour
(`--phase-*` in `app/globals.css`), and red marks a failed stage. In the UK candidate
run of 2026-10-05, that showed a 41-minute setup, a 2-hour stretch with no
epochs after the first pass, and passes at 4.1–5.1 s per epoch against 1.8 in
September.

From microcosm-emitter 0.14.0 the Timeline also shows the build machine, all
on the stages' axis (narrowed with them):

- the breakdown nests each stage under its recorded parent
  (`details.stage_span.parent_stage_id`);
- the Whole run bar shades each stretch the machine slept (`details.sleep` on
  the heartbeat sent on waking); for a run from an older emitter that sent
  heartbeats, a gap of 5 minutes or more between them is shaded as an
  estimated sleep;
- a "Memory and CPU" caret below the stages opens charts of the build's memory
  (in GB) against its limit and its CPU (in percent of its cores), beside the
  whole machine's busy share, each with a value axis; the legend and the time
  axis show only while the charts are open, unless the run has no readings.
  Hovering a chart, focusing it and pressing the arrow keys, or tapping it
  shows a reading's time, open stages, memory and CPU;
- the Whole run hover text of each stage names the machine it ran on, from
  its run start's `details.environment` and, for a Modal container, the
  request in `details.identity.modal_resources` and the task ID.

## Process telemetry

The local telemetry emitter service reports:

- `resources` on each stage event and in the progress document: cores a stage
  kept busy (CPU seconds over wall seconds) and memory at its start and end,
  shown per stage in the Timeline's breakdown;
- `heartbeat_at`: a run that sends heartbeats is marked stalled after five
  minutes without one, instead of six hours;
- `work` in the progress document (batches done of the stage's total, with the
  time they took): the current stage's remaining time comes from this measured
  rate rather than from past runs;
- `failure_class`, `failed_during` and `elapsed_seconds` on a failed run, and
  the run manifest's `identity` (commit, runtime, CPU count, memory).

The run detail also returns statistics for the run's pipeline and stage
sequence that the tab does not show at present: stage times (`stage_stats`),
each run's time by stage type (`phase_totals`), gate failures (`gate_stats`)
and how unfinished runs stopped (`stop_stats`). Stops are grouped by how the
run ended (failed, refused by gates, went silent) and the stage it stopped in,
with the median run time spent by then and what the runs recorded: error types
and codes, failure classes, and messages or gate failure lines. A run that went
silent wrote no final event, so it has nothing about the cause. A version 3 run
records a refusal itself: status `blocked`, with the gate phase (`preflight`,
`terminal`, ...) and the gates that refused, which may be none by name. A
version 2 run closed a refusal as `completed`; the monitor reads it from the
gate battery's blocking failure count, so it is not counted as a recorded
failure class.

The US release reports each engine batch during target compilation and each
batch during post-export scoring. UK graph builds report each completed graph
node through the executor's read-only observer hook. Network delivery is never
performed by the build process.

## Limits

- Work inside a library call that exposes neither batch progress nor graph-node
  completion remains silent between heartbeats.
- If the build process exits without a final event while the local telemetry
  emitter service survives, the service records an unexpected-process-exit
  failure. If the operating system kills both processes, the dashboard marks
  the run stalled after its heartbeat expires.
- Some passing validation checks do not produce individual events. The US
  validation catalog in `frontend/lib/microcosm/build-gate-catalog.ts` lists
  every check the release runs and where it sits, pinned to the Microcosm
  commit it was read from; the run detail returns it as `gate_catalog`, which
  the tab does not show at present.
- The base population build (`build_us_puf_support_base.py`) writes only
  `stage_profile.json`, not run telemetry, so it does not appear here.
- The staging source shows a notice when its newest run is more than 14 days
  old: builds run with `--no-staging`, or whose uploads failed, never reach
  it. The hosted dashboard offers only the staging repository; the local
  source appears where `MICROCOSM_LOCAL_RUNS_DIR` is set.
