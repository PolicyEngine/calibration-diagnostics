import {
  countryRegistration,
  selectableCountries,
  type MicrocosmCountry,
} from "@policyengine/calibration-tree/countries";

// A country registered for the Cross-dataset page alone (`cross_dataset_only`
// in the calibration tree package's registry, from 0.1.7): no Microcosm build,
// and a `repo` that holds cross-dataset bundles, not releases. Read
// structurally so the dashboard also builds against a package version whose
// registrations have no such field; package 0.1.7 exports the same test as
// `isCrossDatasetOnly`.
export function isCrossDatasetOnlyCountry(country: MicrocosmCountry): boolean {
  const registration = countryRegistration(country);
  return "cross_dataset_only" in registration && registration.cross_dataset_only === true;
}

// Selectable countries whose registered `repo` is a Microcosm release
// repository: all but the cross-dataset-only ones, in registry order. A
// Microcosm country registered before its first release (no `calibration`
// capability yet) is one: its repository is watched for that release.
export function releaseRepositoryCountries(): MicrocosmCountry[] {
  return selectableCountries().filter((country) => !isCrossDatasetOnlyCountry(country));
}
