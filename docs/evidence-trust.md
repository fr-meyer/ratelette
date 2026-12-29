# Evidence Trust

Ratelette separates historical worksheet context from trusted current-state evidence.

Use the trust report before treating a private evidence bundle as reviewable:

```bash
ratelette analyze --evidence-manifest private/example-lodge/manifest.json --report trust
ratelette analyze --evidence-manifest private/example-lodge/manifest.json --report trust --format json
```

The trust report includes:

- listing identity and property identifier;
- counts for ranges, current prices, and Airbnb tips;
- currencies;
- date window;
- source counts;
- observed timestamp windows;
- stale counts.

When a freshness window is supplied, stale evidence is reported explicitly:

```bash
ratelette analyze --evidence-manifest private/example-lodge/manifest.json --report trust --reference-date 2030-02-01 --max-evidence-age-days 7
```

`ratelette plan --evidence-manifest ...` also uses this trust check. If the bundle has stale current-state evidence, listing mismatches, currency mismatches, missing required evidence, or stale source evidence under the supplied freshness window, plan generation refuses before producing recommendations.

This does not add provider writes and does not make old worksheets unusable. Old worksheets can still be retained as historical context, but they should not be promoted to trusted current-state plans without a fresh current-price source.
