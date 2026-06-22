# Price Ranges

Ratelette models local pricing guardrails as date-level ranges:

- `local_min`: the floor below which a price should not be proposed.
- `target`: the preferred local target price.
- `local_max`: the upper bound above which a price needs review.

Every range must attach to a listing, stay date, source, evidence reference, and evidence observation timestamp. The validator enforces:

- `local_min <= target <= local_max`;
- positive numeric values;
- uppercase three-letter currency codes;
- non-empty source and evidence references;
- freshness checks when a maximum evidence age is supplied;
- no overlapping validity windows for the same listing/date/source.

Range evidence can come from manual review, provider exports, Airbnb price-tip review, or local worksheets. The repository should contain only schemas, code, docs, and synthetic tests. Real provider exports, screenshots, reservations, and operational price tables belong in private operational storage outside git.
