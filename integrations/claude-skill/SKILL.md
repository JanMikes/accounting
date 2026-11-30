---
name: invoicing
description: Issue and look up the user's Czech invoices (faktury) — for any of their issuer profiles — from any directory via the local `accounting` CLI in ~/accounting. Use when the user says things like "vystav fakturu", "vystav fakturu pro X za prosinec", "nová faktura", "kolik mám vyfakturováno", "kolik jsem letos vyfakturoval", "poslední faktura pro X", "pošli mi PDF faktury", "přidej klienta", "issue an invoice", "how much have I invoiced", or asks about invoices, clients (odběratelé) or invoicing statistics.
---

# Invoicing (Fakturace)

All invoicing goes through the CLI — never edit the data files by hand and never compute
numbers, dates or totals yourself. Run every command from anywhere as:

```bash
uv run --project ~/accounting accounting <command>
```

(abbreviated `acc` below). Business rules: `~/accounting/docs/domain.md`.

## Profiles — who is the issuer?

The user may issue invoices for **more than one issuer**; each issuer is a separate profile with
its own clients, invoices, numbering and statistics. Start every session with
`acc profiles list --json`.

- **More than one profile:** ALWAYS ask whom the invoice (or lookup) is for, unless the user
  already said it unambiguously, and pass `--profile <slug>` explicitly on EVERY command,
  e.g. `acc --profile <slug> invoices new …`. Never rely on a default and never guess from the
  client name — the same client may exist in several profiles. Writing commands refuse to run
  without an explicit profile anyway.
- **One profile:** it is used automatically.
- Check the `Issuer` line at the top of every recap and mention the issuer by name when you
  show the recap to the user.
- New issuer: `acc profiles create <slug>`, then `acc --profile <slug> init --ic <IČ> --account
  <účet> --dry-run` (name/address from ARES) → show the record → OK → same with `--yes`. To
  continue a series started elsewhere: `acc --profile <slug> invoices external add <last number>
  --note "…" --dry-run` → OK → `--yes`.

## Issue an invoice — always this sequence

0. **Identify the issuer** (see Profiles) and add `--profile <slug>` to every command below.
1. **Identify the client.** `acc clients list` (or `--json`). Accept the id, an alias, the
   name or the IČ. If ambiguous, show the options and ask. If the client does not exist:
   `acc clients add --ic <IČ>` (prefills from ARES; show the result, ask for OK, then add `--yes`).
2. **Build the command.** Defaults: today, due in 10 days, CZK, one item with the supplier's
   default description.
   - Amount only: `acc invoices new -c <client> -a 25000`
   - Custom description: `-d "…"`. Several items: `-i "Popis=1500" -i "Konzultace=2x750"`
   - Monthly recurring item (clients with a `recurring` rule, shown in `clients list`):
     `--recurring` bills the next unbilled month automatically; `--period YYYY-MM` overrides.
   - Other due date: `--due-days 14` or `--due-date 2026-12-31`. Other issue date: `--issue-date`.
3. **Bank account confirmation.** If `clients list` shows the rule "potvrdit účet" for the client,
   ASK the user every time: keep the client's preferred account, or use the default one? Then pass
   `--account preferred` or `--account default`. Never choose for them.
4. **Recap first:** run the command with `--dry-run`, show the user the recap (issuer, client,
   items, total, dates, account, warnings) and wait for an explicit "yes".
5. **Issue:** repeat the exact same command with `--yes` instead of `--dry-run`. Report the
   invoice number and the PDF path (`computer://` link if the client supports it).

Never issue without the user's explicit confirmation of the recap.

## Look things up

- List: `acc invoices list [-c <client>] [-y 2026] [-m 11] [-s text] [-n 5] [--json]`
- Latest for a client: `acc invoices list -c <client> -n 1`
- Detail / PDF path: `acc invoices show <number>`; open it: `acc invoices open <number>`
- Totals: `acc stats [-y 2026] [-c <client>]` (per year, per month, per client, rolling 12 months)
  — per profile; with several profiles ask which issuer (or run it per profile and label each)
- Web overview with charts and a form: `acc serve` → http://127.0.0.1:8765, each issuer under
  `/p/<slug>/`, switcher in the header

## Stripe income (profiles linked to a Stripe account)

Some issuers are paid through Stripe. Their income is stored as monthly settlements, not
invoices. To bring it up to date (monthly, or when the user asks "backfill/sync Stripe"):

1. `acc --profile <slug> stripe sync --dry-run`: fetches every missing closed month, checks
   that the numbers reconcile and shows a table. If it says the CLI is logged into a different
   account or the login expired, ask the user to run `stripe login` in their own terminal.
   Never work around the account check.
2. Show the table, then `acc --profile <slug> stripe sync --yes`.

Overview: `acc --profile <slug> stripe months`. `acc --profile <slug> stats` also shows the
**turnover for the VAT check** (calendar year and rolling 12 months against 2 000 000 Kč).
Report those figures as they are; whether VAT registration applies is for the tax adviser.

## Corrections

Issued invoices are never changed silently. Only on the user's explicit request:
`acc invoices amend <number> --reason "…" [--due-date …] [-i "Popis=1000" …] [--note …]`
— show the listed changes, get OK, then add `--yes`. The original values stay in the record.
`acc invoices regenerate <number>` re-renders a PDF from the stored record (no data change).

## Privacy

The data directory (`acc config` shows where) is private. Never copy issuer or client names,
profile names, amounts, IČ, accounts or invoice contents into the public `~/accounting`
repository, its docs or commits.
