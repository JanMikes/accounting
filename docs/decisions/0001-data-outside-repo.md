# 0001 — Private data lives outside the public repository

- Status: accepted
- Date: 2026-11-30

## Context
The code is a public GitHub repository and is developed autonomously by Claude Code. Invoices,
clients, bank accounts and the supplier's personal details must never be published — including
through git history, commit metadata, test fixtures or documentation.

## Decision
- All data lives in a separate data directory (the data root; one book per issuer profile,
  ADR 0008) (default `~/Documents/Fakturace`, iCloud-backed).
  Resolution order: `--data-dir` → `ACCOUNTING_DATA_DIR` → `data_dir` in config
  (`ACCOUNTING_CONFIG` → `<repo>/config.toml` → `~/.config/accounting/config.toml`) → default.
  `config.toml` is git-ignored; `config.example.toml` is committed.
- Defence in depth: `.gitignore` (data files, PDFs, config); `tools/leak_guard.py` builds a
  deny-list *at runtime* from the data dir and scans staged changes (pre-commit), the whole tree
  and the full history incl. commit metadata (pre-push); CI runs gitleaks and a structural check.
- Commits use the GitHub noreply e-mail.
- Tests use fictional fixtures only and are isolated from the real data dir by an autouse fixture.
- Client-specific rules are data fields, not code mentioning a client.

## Consequences
The guard can only find values present in the local data dir, so it is strongest on the
maintainer's machine. In CI it degrades to structural checks + gitleaks. Only the repository's git identity name is
treated as public (it is in LICENSE and every commit); every other issuer's name is private
(ADR 0008).
