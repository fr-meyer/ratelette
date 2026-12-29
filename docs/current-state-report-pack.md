# Current-State Report Pack

`ratelette pack` regenerates the local review pack from a private evidence manifest.

The command is read-only. It does not call providers, does not apply prices, and does not add a write path.

## Outputs

For a reviewable bundle, the pack writes these files to the requested output directory:

- `trust.json` and `trust.txt`
- `price-comparison.json` and `price-comparison.txt`
- `plan.json` and `plan.txt`
- `review.json` and `review.txt`
- `manifest.json`

If the evidence is stale or otherwise not reviewable, the command still writes the trust, comparison, and manifest files, but it skips plan and review outputs. If the evidence manifest cannot be loaded, it writes a failure manifest.

## CLI

```bash
ratelette pack \
  --evidence-manifest private/example-lodge/manifest.json \
  --output-dir reports-private/example-lodge/current-state-pack \
  --reference-date 2030-02-01 \
  --max-evidence-age-days 7
```

Use JSON output when another local tool needs to read the pack manifest:

```bash
ratelette pack \
  --evidence-manifest private/example-lodge/manifest.json \
  --output-dir reports-private/example-lodge/current-state-pack \
  --format json
```

The command returns `0` only when the full pack is complete. It returns `2` when evidence is not reviewable or when pack generation fails, while still writing a manifest whenever possible.

Keep real provider exports, screenshots, report packs, listing identifiers, and operational evidence under ignored private storage such as `private/` or `reports-private/`.
