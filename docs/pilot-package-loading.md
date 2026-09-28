# Private one-date pilot approval package reader

`load_pilot_approval_package` is source-only preparation for a future trusted
runner. It reads an approved plan and JSONL ledger from a private GCP directory.
It does not reserve a journal, create approval, enable a writer, contact a
provider, or prove that the owner authorized a live pilot.

The caller must supply the exact approved plan hash, exact ledger entry hash,
and approver identity through a separate trusted approval channel. Reading
these values from the same files would be circular and supplies no authority.
The package returns frozen copies; changing the caller's copy cannot alter the
loaded record. A runner must still bind the exact date, property, listing,
PMS, min/max-only request, after-evidence destination, fresh PriceLabs and
Nowistay state, journal, dispatch marker, readback and archive.

The root must be an absolute, existing, private directory owned by the
process user under trusted non-writable ancestors. Symlinks in the path or for
the two files, hardlinked files, group/other access, oversized files, duplicate
JSON keys, invalid numbers, malformed ledger rows, multiple decisions for the
same plan hash, and reference mismatches fail closed. The two files are read
through one directory descriptor, with file identity and metadata checked
before and after each bounded read.

This protects against accidental path/permission drift and an untrusted
different-user file replacement. It does not authenticate a same-user writer,
protect against host compromise, or prove that the external hash reference
actually came from the owner. The private directory and approval channel need
separate operational controls before any live pilot.

All tests use temporary synthetic files; no provider request or runtime
configuration is changed.
