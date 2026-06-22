# Range Import And Export

Ratelette can import local price ranges from CSV or JSON and export normalized snapshots.

CSV columns:

- `listing_id`
- `stay_date`
- `currency`
- `local_min`
- `target`
- `local_max`
- `source`
- `evidence_ref`
- `evidence_observed_at`
- `valid_from`
- `valid_to`
- `note`

JSON input can be either a list of range objects or an object with a `ranges` array. JSON export uses `schema_version: ratelette.price_ranges/v1`.

Import helpers return normalized ranges plus row-level errors. They do not read provider APIs, write provider settings, or store real operational source files in git.
