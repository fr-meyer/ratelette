# Read-only lookup after a pilot archive restart

`PilotEvidenceArchive.find_sealed_handle` reconstructs an evidence handle
from a private archive after the process that stored it loses the return
value. The caller supplies the original sealed journal execution handle.
The lookup checks the archive record's integrity, private storage identity
and current journal binding before returning a handle.

An absent archive returns `None`; it does **not** mean that a provider
request was unsent or safe to retry. A partial, copied, or corrupt archive
record blocks with a safe error. The journal's dispatch and receipt state
remains the source of truth for uncertain sends. The lookup performs no
provider call, journal mutation, recovery action, or retry.
