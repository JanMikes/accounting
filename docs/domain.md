# Domain rules

The business rules the code implements. Update this file whenever a rule changes.
All examples are fictional.

## Glossary

| Czech | English (code) | Notes |
|---|---|---|
| faktura (vydaná) | `Invoice` | issued invoice, immutable record |
| položka | `LineItem` | description, quantity, unit (`ks`), unit price |
| vystavovatel / profil | profile | one issuer's complete, independent book (ADR 0008) |
| dodavatel | `Supplier` | the issuer of a profile's invoices — exactly one per profile |
| odběratel / kontakt / subjekt | `Client` | who we invoice |
| IČ / IČO | `company_id` | company registration number |
| DIČ | `vat_id` | VAT id; only VAT payers print it |
| plátce DPH | `vat_payer` | currently always false ("Nejsem plátce DPH") |
| číselná řada | numbering | `YYYYNNNN` |
| variabilní symbol (VS) | `variable_symbol` | always the invoice number |
| konstantní symbol (KS) | `constant_symbol` | `0308` (services) |
| datum vystavení / splatnosti | `issue_date` / `due_date` | |
| QR Platba / SPAYD | `build_spayd` | Czech payment QR standard |
| preferovaný účet | `preferred_bank_account` | client-specific payee account |
| měsíční paušál | `RecurringItem` | monthly recurring line |
| oprava | `Amendment` | explicit correction, history kept |

## Issuer profiles

- Each issuer has a **profile**: its own supplier, clients, invoices, number series, PDFs and
  statistics (and later expenses). Nothing is shared between profiles; an invoice in one profile
  is invisible in another, and both may use `20260001`.
- The profile is chosen per command: `--profile` → env `ACCOUNTING_PROFILE` → `default_profile`
  in config → the only profile → otherwise an error listing the profiles.
- **Never issue under the wrong issuer:** with several profiles, writing commands require the
  profile named for that invocation (`--profile` or the env var); the config default only
  serves read-only commands. Every recap and overview shows the issuer's name first. In the web
  UI the profile is part of the URL (`/p/<slug>/`) and issuing re-checks it.
- A new issuer: `profiles create <slug>` → `--profile <slug> init --ic …` (prefilled from ARES,
  shown before saving). An existing series is continued by registering the last number issued
  elsewhere as an external number (`invoices external add <number>`).
- VAT payers (plátce DPH) are not supported yet: `init --vat-payer` is refused and issuing for a
  supplier marked `vat_payer` is refused.

## Numbering

- Format `YYYYNNNN`; e.g. `20260007`.
- The year comes from the **issue date**. Next number = highest used number of that year + 1;
  the first invoice of a year is `YYYY0001`.
- The series is **per profile** (each issuer numbers independently).
- Used numbers include **external numbers** (issued outside the app without details on file).
  They block reuse but are not invoices and never appear in statistics. Register one with
  `accounting invoices external add <number> [--note …]` (recap first).
  When the details of an external number turn up later (e.g. the original PDF), the stub is
  replaced by a full invoice record in one atomic write (`replace_external`); the number never
  becomes free in between.
- You cannot issue into a year older than the newest used year.
- Within a year, the issue date may not be earlier than the latest issued invoice's issue date
  (numbers follow dates).
- Variable symbol = invoice number. Constant symbol = supplier default `0308`.

## Issuing

- Defaults: issue date = today; due date = issue + **10 days**; currency **CZK**; payment
  "Převodem"; default item description from supplier settings ("Programování a vývojářské práce").
- Non-default due dates are allowed but flagged in the recap.
- **Always show a recap** (client, items, total, dates, account) and wait for explicit
  confirmation before anything is written. CLI: `--dry-run` then `--yes` (or interactive prompt);
  web: "Náhled" then "Vystavit fakturu" (the server re-checks the previewed number).
- Supplier and client details are **snapshotted** onto the invoice at issue time
  (ADR 0003): later contact changes never alter old invoices.

## Bank account per invoice

1. A client with `preferred_bank_account` is paid to that account (invoice text + QR code).
2. A client with `confirm_bank_account: true` requires an explicit choice on **every** invoice:
   keep the preferred account or use the supplier's default (`--account preferred|default`).
   Interfaces must ask the user; they never pick silently.
3. Otherwise the supplier's default account.
The chosen account is frozen on the invoice record.

## Recurring items

A client may have `recurring: {description, amount}`; `description` uses `{month}` (Czech month
name, capitalised: "Říjen") and `{year}`. With `--recurring` the item is added for the **next
unbilled month** = latest `service_period` billed to that client + 1 (the current month if none).
The billed month is stored as `service_period` (`YYYY-MM`) — it is not the issue month (an
October retainer may be issued on 30 September).

## Corrections (amendments)

History is never rewritten silently. A correction happens only on the user's explicit request via
`accounting invoices amend <n> --reason …`; the invoice keeps an `amendments` log with old and new
values, and the PDF is re-rendered.

## PDF

- Visual design carried over from the original prototype (header "Faktura", parties, payment
  cards, items, QR, total box, footer).
- **The issue date is identical everywhere in the PDF** (DATUM card and footer) and is never
  "today" (test: `test_issue_date_is_identical_everywhere_and_never_today`).
- QR code: SPAYD 1.0 — `ACC` (IBAN+BIC), `AM`, `CC`, `X-VS`, `X-KS`, `MSG: Faktura <number>`.
- File name: `vystavene-faktury/Vydaná faktura - <number>.pdf`.

## Platform income (Stripe)

- Income received through a payment platform (customer → Stripe → the issuer's bank) is stored
  as one **settlement per calendar month** (Europe/Prague), not as invoices (ADR 0009). The
  per-payment documents stay with Stripe, and the raw monthly reports are archived in the
  profile as evidence.
- A profile is linked to exactly one Stripe account (`accounting --profile <p> stripe link`).
  A sync refuses to run when the Stripe CLI is logged into a different account.
- `stripe sync` fetches only closed months that are missing. A month is stored only if all of
  these hold:
  - opening + activity − payouts = closing;
  - the itemized activity adds up to the summary;
  - the payouts add up to the payout reconciliation;
  - its opening balance equals the previous month's closing balance.
- Platform income is shown **next to** invoice statistics and never added into them.
  Headline figure: **gross** (customer payments minus refunds, before fees). Stripe's fees are
  kept separately for the coming expenses module.

## Turnover and VAT registration

- Turnover per month = the profile's invoices (by issue date, CZK) + platform gross.
- Two figures are shown:
  - **calendar year to date**: since 2025 the registration threshold is 2 000 000 Kč per
    calendar year, and above 2 536 500 Kč the issuer becomes a payer from the next day;
  - **rolling 12 months** (the pre-2025 test, still useful as an early warning), plus its peak.
- Turnover in the VAT sense can differ from these amounts (exempt supplies, place of supply
  abroad). The app shows the figures and the tax adviser decides.

## Statistics

- Per profile: statistics never mix issuers; the output names the issuer.
- Accrual view: invoices count by **issue date** (not payment date — payments are not tracked yet).
- One currency at a time (default CZK); others are counted as excluded, never summed in.
- Rolling 12 months: issue date in (today − 1 year, today].
- Breakdowns: per year (never filtered by year), per month (12 months of the selected year, or
  first→last month), per client, per month × client (stacked chart).

## Clients

- Identified by a slug `id`; may have `aliases`. CLI/skill lookups accept id, alias, name or IČ
  (case- and diacritics-insensitive), and refuse ambiguous matches.
- New clients can be prefilled from ARES by IČ (`clients add --ic …`), always confirmed first.
