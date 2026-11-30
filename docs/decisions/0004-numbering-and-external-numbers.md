# 0004 — Numbering derived from records; external numbers

- Status: accepted
- Date: 2026-11-30

## Context
The prototype kept a separate `last_invoice_number` counter that had to be updated by hand
alongside the records — two sources of truth that can drift. One number of the series was used
outside the system and has no details.

## Decision
The next number is derived from the stored records: highest used number in the issue date's year
+ 1. Numbers used elsewhere are stored as `external_numbers` (number + note): they block reuse
but are not invoices and are excluded from statistics. Chronology guards: no issuing into an older
year, and no issue date before the latest invoice of the same year.

## Consequences
No counter to keep in sync. When details of an external number turn up, it can be converted
into a full invoice record (origin `idoklad`/`prototype`) and removed from `external_numbers`.
