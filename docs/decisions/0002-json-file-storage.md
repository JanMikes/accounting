# 0002 — JSON files as storage

- Status: accepted
- Date: 2026-11-30

## Context
A single user, tens of invoices per year, data synced by iCloud Drive, and an AI agent that
benefits from human-readable, diffable data. SQLite would add query power but is risky under
iCloud sync (database + journal files synced independently) and is opaque to inspection.

## Decision
Three JSON files (`supplier.json`, `clients.json`, `invoices.json`) with an explicit
`schema_version`, read fresh on every access, written read-modify-write under an exclusive
`flock`, atomically (temp file + fsync + `os.replace`), with 30 rolling backups per file.
Repositories sit behind `application/ports.py` Protocols, so a different store can replace
them without touching domain or use cases.

## Consequences
Whole-file rewrites are fine at this scale (thousands of invoices would still be < 10 MB).
POSIX-only locking (macOS/Linux). Hand edits are possible and validated on load.
