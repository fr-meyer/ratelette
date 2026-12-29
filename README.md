# Ratelette

Ratelette is a command-line tool for reviewing short-term rental prices. It compares nightly rates with local minimums, targets and maximums, then prepares a plan for human review. It reads local price ranges, Airbnb tip evidence and current prices. Provider access is read-only. There is no `apply` command or live write path.

## Try a comparison offline

Use Python 3.10 or newer. This example uses fictional data for Example Lodge. It needs no provider account, API key or installation.

```sh
PYTHONPATH=src python3 -m ratelette.cli analyze \
  --evidence-manifest examples/example-lodge/manifest.json \
  --report price-comparison --reference-date 2030-04-01
```

The first rate is below the local minimum, the second is within range and the third exceeds the maximum. No prices are sent to a provider.

## Working with your own data

Keep real exports, provider IDs, pricing rules and review results outside the source tree. The [private workspace guide](docs/private-evidence-workspace.md) explains how to reference them. Never replace the example data with a real export.

## CLI commands

Run `PYTHONPATH=src python3 -m ratelette.cli --help` to list the commands. Use
`--help` after a command to see its inputs and outputs.

| Command | Purpose |
| --- | --- |
| `snapshot` | Normalize a local Nowistay calendar export. |
| `analyze` | Check evidence quality and compare prices with local ranges. |
| `plan` | Propose nightly price changes for human review. |
| `diff` | Show the planned read-only scope. This command does not calculate a diff yet. |
| `approval` | Record or list human decisions in a local audit ledger. |
| `pack` | Generate private reports from a local evidence manifest. |
| `export-approval` | Package a plan and safety report for review. |

## Guides

- **Collect evidence** with the [private workspace](docs/private-evidence-workspace.md),
  [Airbnb tips](docs/airbnb-evidence.md), [PriceLabs connector](docs/pricelabs-readonly.md),
  [Nowistay adapter](docs/nowistay-readonly.md) and [Nowistay calendar import](docs/nowistay-readonly-refresh.md).
  The [provider refresh contracts](docs/provider-refresh-contracts.md) define permitted calls.
- **Check prices** using [local ranges](docs/price-ranges.md), [range imports and exports](docs/range-import-export.md),
  [price comparisons](docs/price-comparison.md), [tip reconciliation](docs/airbnb-tip-reconciliation.md)
  and [evidence quality checks](docs/evidence-trust.md).
- **Review changes** using [recommendation plans](docs/recommendation-plans.md),
  [plan and diff formats](docs/plan-diff-envelope.md), [prioritized reports](docs/prioritized-review-reports.md)
  and [report packs](docs/current-state-report-pack.md).
- **Record decisions** using [price history](docs/price-history-store.md), [plan safety checks](docs/plan-safety-policy.md),
  [approval packages](docs/approval-ready-export.md) and the [local audit ledger](docs/approval-audit-ledger.md).
- **Understand the design** in the [project charter](docs/project-charter.md),
  [safety model](docs/safety-model.md) and [storage model](docs/storage-model.md).

## Tests

Run the Python test suite from the source root. The provider tests use synthetic responses.

```sh
PYTHONPATH=src:tests python3 -B -m unittest discover -s tests
```

See [NOTICE.md](NOTICE.md) for the terms of use.

## Safety Rule

No live PriceLabs, Nowistay, or Airbnb pricing update should be made directly from chat or raw LLM output. Future write paths must require a fresh snapshot, policy validation, human approval, before/after evidence, and an audit log.
