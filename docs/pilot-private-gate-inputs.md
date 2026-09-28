# Assemble a one-date pilot gate from private inputs

`assemble_pilot_gate_from_private_inputs` accepts the separately pinned
private safety report and evidence bundle readers, checks the report's hash,
and requires the externally bound safety plan hash to match the loaded
approval package. It then calls the existing in-memory one-date gate
assembly. The result remains evidence only with all send, retry and rollback
authority flags false.

The reader hashes and plan/report pairing must come from a trusted owner
channel. This adapter cannot authenticate that channel, prove provider origin,
reserve a journal, contact a provider, or authorize a live pilot.
