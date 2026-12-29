# In-memory pilot gate report assembly

`assemble_pilot_gate_report` combines one exact private approval package,
one min/max-only request, a fresh read-only before packet, a trusted safety
report, and a trusted private evidence bundle. It first applies the
before-admission check, then calls the existing live gate builder with the
packet's normalized Nowistay and PriceLabs states and same-day evidence
freshness. A blocked or mismatched input returns a safe error. The result is a
frozen report with all execution and recovery authority flags false.

The trusted caller must load the package with owner-supplied exact hashes and
approver from a separate channel. It must supply the safety report and evidence
bundle from private storage; this function does not load, authenticate, or
persist those inputs. The collector labels in the report are diagnostic
references to the packet hash, not provider-authentication proof or file paths.

A ready report does not authorize a write. The future runner must create an
exact live write gate from separate owner approval, reserve one private journal
intent, and use the writer's fresh dual-provider preflight plus journal-bound
dispatch. After collection, archive binding, crash reconciliation and any
recovery decision remain separate steps. No CLI, cron, runtime wiring or live
provider call is included in this change.
