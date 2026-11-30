# 0003 — Invoices snapshot supplier, client and bank account

- Status: accepted
- Date: 2026-11-30

## Context
The prototype stored only `odberatel_id` and resolved the client and bank account at render time.
Regenerating an old PDF after a client moved (or after the preferred account changed) would
silently produce a different document than the one sent — unacceptable for an accounting record.

## Decision
At issue time the invoice stores full copies of the supplier and client details
(`PartySnapshot`) and the bank account used. Rendering uses only the invoice record.

## Consequences
Old invoices are reproducible byte-for-byte in content. Correcting a party's details on an issued
invoice goes through an explicit amendment. Migrated prototype invoices were snapshotted from the
contact data as it was at migration time (the best information available).
