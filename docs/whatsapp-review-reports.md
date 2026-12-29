# WhatsApp review reports

The six-month read-only review writes a dedicated
`six-month-review-whatsapp.txt` artifact alongside the JSON and Markdown
reports. Generating this file does not send a WhatsApp message. A separately
approved OpenClaw automation may select the artifact for operator delivery;
this feature does not install, enable, or modify that automation.

The message is intentionally designed for quick human scanning:

- a short title and read-only subtitle;
- timestamp with its time zone, review window, and number of dates reviewed;
- a `Needs approval` section with exact fixed Airbnb-tip dates/prices;
- a compact min/max-only summary, using a date range when there are many dates;
- a `Review outcome` section with already-set, held, and no-action counts;
- grouped human-readable hold reasons;
- an explicit safety line confirming that provider writes were disabled;
- the local approval-package path for follow-up.

Rendering fails closed unless both review write flags are exactly `false` and
the generation timestamp includes a timezone. Every artifact is rendered and
validated before package files are written, so a validation failure leaves any
existing JSON, Markdown, and WhatsApp artifacts unchanged. Fixed-price details
and hold reason categories are bounded, with omitted details redirected to the
full approval package. All hold-style actions, including future `*-hold`
classifications, contribute to the displayed held-date total.

The output uses plain bullets and short sections rather than Markdown tables or
raw provider JSON. This keeps the report readable in WhatsApp while leaving
machine-readable details in `six-month-review.json` and `approval-package.json`.
