# Make Microcosm countries spec-driven

## Contract today

The calibration dashboard resolves a country and release through its
Vercel-backed build manifest, whose entries pin the corresponding Hugging
Face commit, and reads `releases/<folder>/calibration_diagnostics.json`: the
release's own folder, or its line's folder for a Microcosm cut tag (see
[the release lines note](calibration-tree-artifacts.md#microcosm-release-lines)).
The country's current release is the latest release the manifest records for it.
In a dataset repository with a root `releases.json`, each build is in
`releases/<release>/<build>/`, and `releases.json` alone names the builds and the
current one (see
[the build folders note](calibration-tree-artifacts.md#build-folders-and-releasesjson)).
The readers look for that file in every repository; the registration does not
name the layout.
`build_manifest.json`,
`release_manifest.json`, and `demographics.json` are optional enrichments. The
diagnostics artifact owns fit values and target metadata; the build manifest owns
validation results and compilation/loss metadata; the release manifest owns release identity,
role/default status, and the optional provenance `description`; demographics owns
geography coverage. A description may fill the existing provenance note, but an
artifact cannot add sections or choose components.

Target source IDs are derived generically from the first dotted segment of
`metadata.chronicle_record_ids`, with structured source IDs and legacy name
parsing as fallbacks. Artifact publisher labels take precedence over the shared
publisher-label map and humanized unknown prefixes. Filter-coded target facets
may be decoded by a country-agnostic pattern spec when a row does not publish
structured dimensions. Cross-dataset comparisons are not part of this release
contract: they are served only by `/microcosm/datasets` from
`cross_dataset.frontend_bundle.v1`.

## Code-owned metadata that remains

`COUNTRY_REGISTRY` in the calibration tree package's `src/countries.ts` is the only required
registration point: country unions and parsers, selector lists, dataset and
national-geography labels, public/private link behavior, and page gating read
the registration or the artifact `country` block. Overview and target-browser
copy retains marked per-country tables only as fallbacks for releases without
artifact `presentation`. Publisher display names retain a shared TypeScript map
as the fallback for publisher keys absent from artifact `publisher_labels`.
Target decomposition retains a generic filter-pattern table plus legacy US name
grammar (FIPS/state, filing status, return type, income band, and
qualifying-child rules) for rows without structured dimensions.

These tables are presentation or parsing metadata, not calibration logic. They
should not grow another country branch.

## Acceptance test

`frontend/lib/microcosm/third-country-conformance.test.ts` defines a synthetic
fourth country, `zz`, with four targets, filter-coded facets, a release
description, and Chronicle record IDs whose publisher prefix is unknown to the
label map. Registering its repository in `COUNTRY_REGISTRY` must be the only
country specific code change. The same builders used by US/UK/BE must then
produce:

- the normal overview and targets response shapes and section order;
- the artifact description in the existing provenance-note slot;
- publisher/source values derived from Chronicle IDs, including a readable
  unknown-prefix fallback; and
- filter-derived geography and target dimensions with stable labels and values.

The conformance suite includes passing assertions for artifact presentation,
publisher labels, structured dimensions, and structured source and variable
identifiers. It has no remaining todos and requires no `zz` conditionals or
production tables.

## Schema additions that remove the tables

| Current code-owned table or rule | Artifact addition |
| --- | --- |
| Country display name, national geography, repository visibility, and supported pages | A typed `country` block in `release_manifest` with `code`, `label`, national `geography_id`/`geography_label`, `repository_visibility`, and enumerated `capabilities`. Selector options should come from registered repositories; capabilities, not country codes, gate pages. |
| Overview authorities/examples and target-browser prompt | A narrowly typed `presentation` block in `release_manifest` for those existing text slots. It must not define arbitrary sections, component names, or payload renderers. |
| Shared publisher-label map | `release_manifest.publisher_labels`, keyed by the first Chronicle record-ID segment. Artifact labels override the generic humanizer; unknown prefixes remain valid. |
| Filter-pattern decomposition, region/sex/age value maps, and legacy US target-name parsing | A `dimensions` dictionary in `calibration_diagnostics` (label, semantic role, value labels, ordering) plus `targets[].dimensions` values. Geography dimensions also declare their level/id so no country geography fallback is needed. |
| Source/variable guesses from flat target names | Structured `targets[].source` and `targets[].variable` identifiers, with the publisher still traceable to `metadata.chronicle_record_ids`. |

## Contract as implemented

### Country

`release_manifest.country` is read by `releaseCountry` in the calibration tree
package's `src/latest-artifact.ts` and served as `country` on the
overview summary and the target-diagnostics page (client type
`MicrocosmArtifactCountry`). Registration lives in
the package's `src/countries.ts`; adding a country is one entry there.

The package is `@policyengine/calibration-tree`. Its source is
`packages/calibration-tree` in PolicyEngine/microcosm-collector, which publishes it
to npm; the dashboard installs one pinned version (`frontend/package.json`). So a
new registration is a collector pull request that adds the entry and raises the
package's version, then a pull request here that raises the pinned version.

```json
{
  "country": {
    "code": "be",
    "label": "Belgium",
    "geography_id": null,
    "geography_label": "Belgium",
    "repository_visibility": "private",
    "capabilities": ["calibration", "targets", "compare", "cross_dataset"]
  }
}
```

Merge rule: every field defaults to the registration; a well-typed string
field in the block overrides it (`label`, `geography_id`, `geography_label`,
and `repository_visibility` as `"public"` or `"private"`). `code`, when
present, must equal the selected country after lower-casing, otherwise the whole
block is ignored: the dashboard is selected by registry and an artifact cannot
re-route it. `capabilities` is filtered to the enumerated set and intersected
with the registration, so an artifact can narrow what a deployment serves but
never widen it. Unknown keys are ignored. The resolved `geography_label` is the
national geography for rows that carry none.

Capabilities: `calibration`, `targets`, `compare`, `cross_dataset`, `staging`,
`model_coverage`, `pipeline`, `variables`, `external_checks`. Navigation, the
staging loaders and hooks, and the staging page gate on capability membership.

A registration with `fixture: true` (the conformance country `zz`) is a valid
country for parsers and builders but is never listed in selectors or among the
Hugging Face webhook's registered repositories.

The Cross-dataset page compares EUROMOD's published EU-SILC-based totals with
Chronicle facts for six countries, in country-code order: Belgium, Spain,
France, Ireland, Lithuania and the Netherlands (BE, ES, FR, IE, LT and NL,
from package 0.1.7). Belgium also has a Microcosm build. A registration with
`cross_dataset_only: true` is a country with no Microcosm build, listed for
the Cross-dataset page alone; of the six, every country but Belgium carries
this flag. Its only capability is `cross_dataset`,
and its `repo` names `policyengine/microcosm-evaluation`, the public dataset
that holds its bundles, so it has no release, staging or pointer settings. The
dashboard never treats that `repo` as a release repository: the Hugging Face
webhook maps release repositories only for the other selectable countries, and
the tree publisher refuses such a country. The flag, not a missing `calibration`
capability, marks these countries, because a Microcosm country registered
before its first release (step 1 below) has no `calibration` yet but keeps its
release repository.

A country opens on its first page in the navigation: Calibration fit for a
country with `calibration`, Cross-dataset for a cross-dataset-only one. A page
whose capability the selected country lacks is not rendered for it. Switching
country there opens the next country's landing page, the Calibration fit and
targets pages redirect an explicit `?country=` that lacks them, and the shell
replaces any other such page (a remembered country, an old link) with the
landing page. The Dataset selector is a native select that lists every
selectable country in registry order (the United States, the United Kingdom,
then Belgium, Spain, France, Ireland, Lithuania and the Netherlands in
country-code order) with no group headings; the dataset line under it names
whether the selected country has a Microcosm build.

Schema readers remain backward-compatible for declared diagnostics schemas 2
through 7 while published releases migrate. The top-level schema version selects
one reader for the complete file, never by country or individual row shape. See
[Calibration map hierarchy](calibration-map-hierarchy.md).

### Requests for a country

Every API route and page that takes `?country=` resolves it with
`countryParam` in the calibration tree package's `src/countries.ts`:

- absent (or empty): the registry default, `us`;
- a selectable registration key, exactly: that country;
- anything else (an unregistered code such as `nz`, another spelling such as
  `US`, or a conformance fixture such as `zz`): not configured.

A not-configured code never resolves to another country. API routes answer
it before validating other parameters or reading any artifact
(`frontend/lib/api/request-country.ts`) with HTTP 404 and:

```json
{
  "error": "country_not_configured",
  "requested_country": "nz",
  "reason": "unknown_country",
  "detail": "No Microcosm calibration release is configured for country \"nz\"."
}
```

A registered country that the dashboard manifest names no current release for
gets the same response with `reason: "no_published_release"`. That is a newly
registered country before its first publication. Routes addressed by build
artifact (`tree`, `tree-manifest`, `comparison-tree`) also require the
parameter, and a request without it is a 400.

Pages follow the URL's country. A not-configured code renders an empty state
naming the requested code in place of the page, and the selector shows no
dataset. The deployment smoke check asserts that an unregistered code is
refused this way.

A new country's first release takes three steps, in this order, because two
checks depend on it. The deployment smoke check requires every selectable
`calibration` country to serve a release, and the manifest reader refuses a
manifest that names a country the deployed package does not know, which would
break the manifest-backed routes for every country.

1. Register the country in the package without the `calibration` capability,
   raise the pinned version here, and let that deployment reach production. The
   smoke check skips the country, and production can now read a manifest that
   names it. Add the country's repositories to the Hugging Face webhook's watched
   datasets (see [Hugging Face webhook](calibration-tree-artifacts.md#hugging-face-webhook)),
   or it gets no webhook-triggered builds. A private repository must also be
   readable by the dashboard: with `HF_RELEASE_READ_TOKEN`, or, for a repository
   whose registration names `token_env`, with that variable set in Vercel.
2. Add the country to the collector: its repository lists, its dataset list and
   what its Hugging Face read token may read. Then have the collector build the
   release. The release repository needs a `releases.json`: without the file a
   run reports `no_releases_record` and builds nothing. Its default release needs
   a current build, or the country gets no latest release. Microcosm's build-folder
   publisher accepts only the releases it names, so the country's release must be
   added there first. A new build submission, a Hugging Face webhook delivery or the
   collector's `reconcile-calibration-trees` command run by hand can start the
   build.
3. Add the `calibration` capability, release the package, and raise the pinned
   version here. The smoke check now requires the release that step 2 built.

Do not roll production back past step 1 once the collector has written the
country's manifest entry.

### Presentation

`release_manifest.presentation` fills only the two existing overview and
target-browser introduction slots:

```json
{
  "presentation": {
    "overview_intro": "Release-owned overview introduction.",
    "targets_intro": "Release-owned target-browser prompt."
  }
}
```

`releasePresentation` accepts only these keys when their values are non-empty
strings. Values are trimmed and capped at 600 characters; unknown keys and
malformed values are dropped. The reader returns `null` when neither slot is
valid. The typed block is returned as `presentation` on the calibration summary
and target-diagnostics page.

Each view resolves copy in this order: the artifact slot, the marked legacy
US/UK/BE copy, then generic copy. The overview's live-source attribution
sentence remains code-owned. The legacy tables can be deleted after all three
existing producers publish `presentation`.

### Publisher labels

`release_manifest.publisher_labels` maps the first Chronicle record-ID segment
to its display name:

```json
{
  "publisher_labels": {
    "novastat_agency": "Nova Statistics Agency"
  }
}
```

The block must be a plain object. Keys must match
`^[a-z][a-z0-9_]*$` case-insensitively, and values must be non-empty strings;
values are trimmed and invalid entries are dropped. An absent or malformed
block becomes `{}`. Every enriched target row carries `source_label`, and the
field also appears on target responses and variable summaries. Treemap,
calibration-tree, target-browser, and target-detail presentations use the row
label when available. Label precedence is the manifest map, then a structured
row's `source.label`, then the shared authority humanizer.

### Structured dimensions

`calibration_diagnostics.json` may publish a dimension dictionary and a
dimension-value object on each target:

```json
{
  "schema_version": 7,
  "dimensions": {
    "region": {
      "label": "Region",
      "role": "geography",
      "level": "region",
      "values": {
        "north": "North",
        "south": "South"
      },
      "order": ["north", "south"]
    },
    "sex": {
      "label": "Sex",
      "values": {
        "female": "Female",
        "male": "Male"
      }
    },
    "age_band": {
      "label": "Age band"
    }
  },
  "targets": [
    {
      "dimensions": {
        "region": "north",
        "sex": "female",
        "age_band": "0_17"
      }
    }
  ]
}
```

`diagnosticsDimensions` requires a plain-object dictionary and a non-empty
string `label` on each retained entry. It recognizes only `"geography"` as a
semantic `role` today. Optional `level` and string value labels are trimmed;
malformed optional entries are dropped without throwing. An explicit `order`
array overrides `values` key order. Unknown target dimension IDs remain valid:
their IDs and raw values are humanized. When an age-band value lacks an
artifact label, range values such as `0_17` and `65_plus` become `0–17` and
`65+`.

A geography-role dimension sets `row.geography`, `row.geography_id`,
`row.geography_dimension_id`, and `row.geography_rank`, and uses its declared
`level` or `"region"`. A target may contain at most one populated
geography-role dimension. Other dimensions become `target_dimensions` with `key`,
`label`, `value`, `source_key`, `raw_value`, and an optional zero-based `rank`.
The published dimension ID, not its display label, determines `key`. Simple
lowercase IDs retain keys such as `bd_age_band`; IDs containing other
characters receive a lossless query-safe encoding. Consequently, two distinct
dimensions may share a display label without merging into one facet.
Facet values, including geography values, use rank order only when every
displayed value has a rank; otherwise the legacy facet sorter remains in force.
Structured rows are also excluded from whole-population estimate-scope
inference.

### Target representation dispatch

The top-level diagnostics schema selects exactly one target reader. Schemas 2–6
use the legacy reader, schema 7 uses the structured reader described above, and
schemas 8 and 9 use the normalized hierarchy reader (schema 9 after its
hierarchy catalogs are expanded into schema 8 rows; see
[Calibration map hierarchy](calibration-map-hierarchy.md#schema-9-catalogs)). Missing versions, version 1, and
unsupported future versions are rejected explicitly. A row that does not match
its file's declared representation is rejected; the dashboard does not choose a
different reader from that row's shape.

Calibration summary and target-diagnostics responses report the selected
representation:

```json
{
  "target_schema": {
    "diagnostics_schema_version": 7,
    "structured_dimensions": true,
    "target_representation": "structured"
  }
}
```

`structured_dimensions` reports whether the diagnostics published a plain
dimension dictionary. `target_representation` identifies the selected reader.
The existing per-row `dimension_adapter` response field remains for
compatibility and describes whether that row's dimensions came from a structured
object, a normalized hierarchy, a known legacy filter, or legacy name and
metadata parsing.

### Structured source and variable identifiers

Fully structured targets use the following objects together. The `dimensions`
object is required and may be empty:

```json
{
  "targets": [
    {
      "source": {
        "id": "novastat_agency",
        "citation": "ZZ official population table",
        "label": "Nova Statistics Agency",
        "url": "https://stats.example/zz/pop"
      },
      "variable": {
        "id": "population",
        "label": "Resident population",
        "measure": "count"
      },
      "dimensions": {}
    }
  ]
}
```

For a `structured` file, navigation identity comes only from `source`,
`variable`, and `dimensions`. Legacy names, filters, registry families, and
Chronicle metadata cannot change its source, statistic, geography, or
breakdown dimensions. The source and variable IDs remain stable selection
keys; their labels are returned separately for display.

For a `legacy` file, the isolated legacy reader handles the established dotted,
slash, Chronicle metadata, and known filter encodings. It does not interpret an
arbitrary underscore as a structural separator.

### Cross-release target matching

The legacy, structured, and hierarchy readers normalize their rows before
candidate validation and weighted target-error comparison. The collection-level
matcher uses this order:

1. Exact, non-empty `base_name`, which uses `target_name` when supplied and
   otherwise removes the period suffix from `name`.
2. Exact, non-empty Chronicle `fact_key`.
3. For two structured or hierarchy rows, an exact tuple of provider/source ID,
   category/variable ID, measure, and raw dimension ID/value pairs. Schema 8
   preserves producer dimension order.

At each step, a key is used only when it identifies exactly one still-unmatched
row in each release. Duplicate and many-to-one keys remain unmatched unless a
later identity uniquely resolves them. Chronicle semantic keys, source-record
IDs, display labels, benchmark values, and inferred identifiers are not used.
The current artifact contract does not publish an independent producer target
ID beyond `target_name`/`base_name`, so the dashboard does not invent one.

Comparison rows include `comparison_id`, `match_kind`, both original target
names, and both per-row representations. Comparison summaries include collection
representations, counts matched by each method, and ambiguous key-group counts.
The pinned production artifact remains legacy-format; structured cross-release
matching is therefore covered with synthetic fixtures until a production pair
using the structured representation is available.

### Producer follow-up

Microcosm release producers must publish schema 8 hierarchy rows before the
legacy presentation and normalization readers can be retired. Each row must
contain:

- `release_manifest.country`;
- `release_manifest.presentation`;
- `release_manifest.publisher_labels`;
- a provider ID and label;
- a category ID, label, and provider relationship;
- a geography ID, label, and level;
- an ordered `dimensions` array, including `[]` where empty; and
- a target ID and label.
