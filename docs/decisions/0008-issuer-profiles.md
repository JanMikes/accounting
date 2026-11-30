# 0008 — Issuer profiles: one independent book per issuer

- Status: accepted
- Date: 2026-11-30

## Context
The app started as one data directory = one book = one supplier. The user also issues invoices
on behalf of another person, who must be kept fully separate: own supplier details, clients,
invoices, numbering, PDFs, statistics and, later, expenses. Switching must be easy, and
issuing under the wrong issuer must be hard to do by accident.

Options considered:
1. **A `supplier_id` on every record in shared files.** One store, but every query, the
   numbering, the stats and every future module would need a filter. Forgetting a filter
   anywhere leaks data between issuers or forks a number series. Rejected.
2. **Separate data roots selected by `--data-dir`.** Full isolation, but no overview of which
   books exist, no switcher, and the leak guard would only see the one in config. Rejected.
3. **One folder per profile under a single data root (chosen).** Each profile is a complete
   book with the existing layout (`DataLayout`). Isolation comes from the file system, not from
   filters.

## Decision
- **Layout:** `<data_root>/profiles/<slug>/{data/, vystavene-faktury/, templates/, archive/}`.
  A profile is exactly one `DataLayout` and one `bootstrap.Container`. Profiles share no data:
  there are no global clients and no shared series. The JSON schema inside a book is
  unchanged (still v1), so there is no `SCHEMA_VERSION` bump. The config key `data_dir` and
  `--data-dir` now name the data root.
- **Slugs:** 1–32 characters `[a-z0-9-]`, no leading or trailing dash. Profiles are discovered
  from folder names; dot-folders and invalid names are ignored. Interfaces only *look a slug up*
  among discovered profiles and never join user input into a path.
- **Old root:** a data root that still has `data/supplier.json` at its top level is the
  reserved profile `root` (works next to `profiles/*`).
  `accounting profiles migrate-root <slug>` moves it as follows:
  - dry run by default;
  - takes the lock;
  - writes a verified tar.gz backup into `<data_root>/backups/`;
  - copies to a staging folder and checks SHA-256 per file;
  - does an atomic rename and verifies again;
  - deletes the originals, `supplier.json` first, so the root stops being a book before
    anything else goes.

  It refuses an existing target and any change since the dry run.
- **Resolution, first hit wins:** `--profile` → env `ACCOUNTING_PROFILE` → `default_profile` in
  config → the only profile → an error listing the profiles. An unknown name (including a stale
  `default_profile`) is an error, never a fallback.
- **No hidden state for writes:** if several profiles exist, commands that write
  (`invoices new|amend|regenerate|external add`, `clients add`, `init`, `migrate-legacy`) refuse
  a profile that came only from `default_profile`. They need `--profile` or the env var for that
  invocation. Read-only commands may use the default.
- **Issuer visible everywhere:** every recap and overview starts with the issuer's name and the
  profile (`Issuer  <name>  profile <slug> · <source>`). `--json` output carries a `profile`
  object.
- **Web:** each profile lives under `/p/<slug>/`, with `/p/<slug>/api/…` and
  `/p/<slug>/pdf/<number>`, so a tab can never silently switch issuer.
  - `GET /api/profiles` feeds the header switcher.
  - `/` redirects only when the profile is unambiguous; otherwise it shows a picker.
  - Old un-prefixed routes return 404.
  - Issuing also checks that the form's `profile` equals the URL's.
  - The Host/Origin checks are unchanged (ADR 0006).
- **New issuers:** `profiles create <slug>`, then `--profile <slug> init` (ARES prefill, record
  shown before saving). To continue an existing series, register the last number issued
  elsewhere with `invoices external add` (ADR 0004).
- **Future modules (expenses, bookkeeping) live inside a profile**, as new files in the same
  `DataLayout` and new repositories in the same `Container`. Reports never cross profiles; an
  "all issuers" view would be a separate, explicit read-only feature.
- **Leak guard:** builds its deny-list from every profile (and an old root book). Supplier names
  are private unless they equal the repository's git identity name. Profile folder names are
  deny-listed too.

## Consequences
- Isolation is structural. A bug in one query cannot mix issuers, because a container only ever
  sees one folder.
- A VAT-payer issuer cannot be served yet: issuing for a supplier with `vat_payer: true` is
  refused, and `init --vat-payer` is refused. Supporting it is a separate feature (VAT rates,
  tax base, VAT recap on the PDF).
- Each profile has its own `.lock` and backups. There are no cross-profile writes, so no global
  lock is needed.
- Statistics across all issuers do not exist; that is intended.
