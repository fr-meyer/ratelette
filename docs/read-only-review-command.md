# Daily read-only review command

The daily GCP OpenClaw job should run `scripts/le-reubell-six-month-review-cron.py` as a command payload once this code is merged and staged in an immutable runtime. Set `RATELETTE_RUN_ROOT` to the dedicated review-artifact root and `RATELETTE_NOWISTAY_MCP_SERVER=ratelette-nowistay-readonly`. Keep the existing 20:05 Asia/Seoul schedule, WhatsApp destination, and failure alert.

The wrapper runs the existing read-only six-month script. It checks its exit status and verifies that the JSON summary, review, approval package, Markdown report, and WhatsApp summary are present in one run directory. The summary and both JSON artifacts must keep their write flags false. On success, the command prints only the prepared WhatsApp summary. On failure, it prints a short safe error and exits nonzero, so the scheduler records a failed run and triggers its failure alert. It does not print raw provider output or guest data on errors.

Rollout sequence:

1. Run the wrapper's tests and a live read-only canary from the reviewed immutable runtime on GCP.
2. Change only the existing daily Ratelette job from `agentTurn` to a command payload invoking that pinned wrapper; preserve schedule, delivery, timeout, and failure alert.
3. Use a bounded fake script to verify that a nonzero child exit produces scheduler status `error`, then verify a successful read-only run and its delivery. Do not use provider writes for either test.
4. Keep the superseded older job disabled.

This command does not enable any PriceLabs, Nowistay, Airbnb, availability, rate, booking, or guest-message write. A future provider-write workflow still needs its own exact approval package and production pilot.
