# Prioritized Review Reports

Ratelette can render a prioritized review report from a review-only plan envelope.

Use it after generating a private evidence manifest:

```bash
ratelette plan --evidence-manifest private/example-lodge/manifest.json --report review
ratelette plan --evidence-manifest private/example-lodge/manifest.json --report review --format json
```

The report groups changes by:

- urgency window;
- month and ISO week;
- recommendation reason;
- risk flags;
- review tags such as `event-or-holiday`, `weak-weekday`, and `weekend`.

It also includes:

- `top_actions`: the highest-priority changes by urgency, risk, date context, and price movement;
- `needs_human_review`: changes that deserve manual attention before approval, especially large deltas, near-term dates, and seasonal or event dates.
- `action_buckets`: focused groups for near-term dates, large deltas, seasonal and event dates, weak weekdays, below-floor changes, and Airbnb-tip large-delta cases.

The `christmas-market` tag is a seasonal heuristic. It applies to every
listing from November 20 through December 31 and can also come from
Christmas-related text in the evidence. It affects review priority. Check
the actual event calendar before making a pricing decision.

Use `--bucket-limit` to control how many changes appear inside each action bucket:

```bash
ratelette plan --evidence-manifest private/example-lodge/manifest.json --report review --bucket-limit 5
```

Reports built from real evidence should be written under ignored private folders such as `private/` or `reports-private/`. They are decision-support artifacts only; they do not enable writes.
