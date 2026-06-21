# Goal

Build Ratelette as a safe, PR-gated pricing automation CLI for short-term-rental operations.

The first milestone is a safety-first foundation:

1. define the project objective;
2. define the per-date local min/max pricing model;
3. define storage for raw snapshots, canonical history, review tables, and audit reports;
4. define production-write gates before implementing any writer;
5. prepare future read-only PriceLabs and Nowistay snapshot work.

Production pricing writes are not part of the initial Speculoos project setup.
