# Plan/Diff Envelope

Ratelette can create review-only plan envelopes from trusted current-state comparison reports.

Each change includes:

- listing and stay date;
- before and after price;
- currency;
- reason;
- evidence reference;
- risk flags.

Safety gates:

- plans require `trusted_current_state=true`;
- plans refuse stale current-state evidence;
- plans refuse missing local ranges for proposed dates;
- large deltas are flagged with `large-delta`;
- plan safety policy can mark envelopes as `approval-blocked` when previous-state evidence is missing or deltas exceed configured thresholds;
- envelopes keep `writes_enabled: false`;
- envelopes require human approval and can carry explicit approval records.

Approval records are metadata only in this layer. They do not persist approval workflow state and do not unlock provider writes.
