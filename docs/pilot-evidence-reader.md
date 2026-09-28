# Private pilot evidence bundle reader

`load_private_pilot_evidence_bundle` reads a bounded manifest and each
listed CSV or JSON file through no-follow descriptors in a private directory.
A separately trusted channel must supply the exact manifest hash, every raw
file hash, listing ID and property ID. Filenames must be unique basenames;
no unlisted, missing, public, linked or changed file is accepted.

The reader parses an in-memory copy into the existing evidence bundle model.
It does not prove provider origin, grant owner approval, create a live gate,
reserve a journal, contact a provider, or authorize retry or send.
