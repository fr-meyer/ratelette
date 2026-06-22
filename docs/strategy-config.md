# Strategy Config

Ratelette strategy config adjusts generated ranges for review. It is a private JSON input; it does not write provider settings or apply prices.

## Schema

```json
{
  "schema_version": "ratelette.strategy/v1",
  "event_windows": [
    {
      "name": "christmas-market",
      "start_date": "2026-11-20",
      "end_date": "2026-12-31",
      "local_min_multiplier": "1.20",
      "target_multiplier": "1.30",
      "local_max_multiplier": "1.40"
    }
  ],
  "weekday_rules": [
    {
      "name": "weak-weekdays",
      "weekdays": ["monday", "tuesday", "wednesday", "thursday"],
      "target_multiplier": "0.95"
    }
  ],
  "cost_constraints": {
    "minimum_price_by_currency": {
      "EUR": "140"
    }
  },
  "owner_constraints": {
    "minimum_price_by_currency": {
      "EUR": "150"
    },
    "maximum_price_by_currency": {
      "EUR": "500"
    }
  }
}
```

Rules may define:

- `name`
- `start_date` / `end_date`
- `weekdays`, either names or numbers where Monday is `0`
- `local_min_multiplier`
- `target_multiplier`
- `local_max_multiplier`
- `multiplier` as a shorthand for all three multipliers

Cost and owner constraints are currency-keyed floors/caps. If a minimum exceeds a maximum for the same currency, Ratelette warns and keeps the original range for that date.

## CLI

```bash
ratelette analyze \
  --evidence-manifest private/example-lodge/manifest.json \
  --report strategy-ranges \
  --strategy-config private/example-lodge/strategy.json
```

This first generates ranges from private evidence, then applies the strategy config. Output remains review-only with `writes_enabled: false`.
