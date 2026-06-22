# Booking History Import

Ratelette can import private booking-history evidence for ADR and occupancy analysis. This is read-only local evidence handling; it does not call providers, write provider settings, or store guest data in git.

## Supported Rows

CSV and JSON inputs normalize to `ratelette.booking_history/v1` records.

Required fields:

- `listing_id`
- `stay_date` or `date`
- `occupancy_status` or `status`: one of `booked`, `available`, `blocked`
- `currency`
- `source`
- `evidence_ref`
- `observed_at`, `evidence_observed_at`, or `exported_at`

Optional fields:

- `adr`, `nightly_adr`, or `avg_daily_rate`
- `revenue`, `revenue_total`, or `total_revenue`
- `nights`
- `booking_ref` or `reservation_id`
- `channel`
- `note`

Booked rows require either `adr` or `revenue`. If only one is provided, Ratelette derives the other from `nights`. Available and blocked rows must not include ADR or revenue.

## Privacy Guard

Booking history files must not contain guest names, emails, phone numbers, message text, or addresses. The importer fails closed when it sees guest/private columns such as `guest_name`, `guest_email`, `phone`, `message`, or `address`.

Keep real exports under ignored private storage such as `private/`, `data/`, `local-evidence/`, `evidence-private/`, or outside the repository.

## Evidence Workspace

Add booking history to a private evidence manifest:

```json
{
  "schema_version": "ratelette.evidence_workspace/v1",
  "listing_id": "demo-listing",
  "property_id": "demo-property",
  "files": {
    "ranges": ["ranges.csv"],
    "current_prices": ["current-prices.csv"],
    "airbnb_tips": ["airbnb-tips.csv"],
    "booking_history": ["booking-history.csv"]
  }
}
```

Summarize booking history:

```bash
ratelette analyze \
  --evidence-manifest private/example-lodge/manifest.json \
  --report booking-history
```

The report includes booked, available, blocked, and bookable night counts, occupancy rate, revenue by currency, and ADR by currency.
