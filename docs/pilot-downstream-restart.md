# Downstream pilot restart assessment

`assess_pilot_downstream_restart` classifies the local later-read
attempt and two-packet archive for the **same accepted one-date execution**.
It makes no provider request and never changes the journal. All returned
states require manual review and keep write, retry, rollback, completion and
automation authority false.

| State | Evidence and operator action |
| --- | --- |
| `no-local-downstream-attempt` | The verified immediate archive exists, but no downstream marker or pair was found here. This does not prove that no read occurred elsewhere or permit collection. Investigate the intended schedule and private evidence. |
| `attempt-unresolved` | A valid one-use marker exists without a complete pair. A read or storage step may have failed or been interrupted. Preserve the marker and do not repeat the provider reads automatically. |
| `archived-downstream-evidence` | The pair is present and reverified against its marker, journal, immediate archive, packet hashes and assessment. Its matching or blocked assessment remains a manual review result, not proof of propagation or pilot completion. |
| Assessment error | A source, marker, pair or storage identity is invalid, partial or inconsistent. Keep the original files and investigate; do not repair by overwriting or recollecting. |

Use the same execution handle throughout; a new execution ID cannot recover
an uncertain read. An orphan pair without its attempt marker and a partial pair both block
classification. The classifier exposes only a safe handle, status and
blocking categories. Provider snapshots remain in private storage.

This is source-only restart reconciliation. A trusted GCP runner still needs
an approved bounded collection schedule, authenticated owner and provider
inputs, and a separate exact live-pilot approval before production use.
