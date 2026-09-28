# Private pilot safety report reader

`load_private_pilot_safety_report` reads one bounded JSON report from a
private directory through no-follow file descriptors. The caller must supply
the expected report hash, exact plan hash, plan ID and reference date through a separate trusted
channel. The reader requires a reviewable, issue-free report using a valid
safety policy and returns a frozen copy.

The loader only checks local file integrity and exact references. It does not
authenticate the caller's approval channel, create a live gate, reserve a
journal, contact a provider, or grant retry or send authority.

The current safety-report schema carries a plan ID but no plan hash. The
caller must independently bind the pinned report to the exact approved plan;
matching IDs alone do not establish that relationship. The reader records
the separately supplied plan hash so the caller can reject a mismatched
package before gate assembly.
