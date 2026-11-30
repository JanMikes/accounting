# 0009 — Income through a payment platform (Stripe): monthly settlements, not invoices

- Status: accepted
- Date: 2026-12-01

## Context
Some issuers are paid by customers through Stripe: the customer pays Stripe, and Stripe pays
the issuer's bank account weekly after deducting fees. That means hundreds to thousands of
payments a month. Stripe issues the per-payment documents itself and keeps them.

The book needs this income for overviews and tax records: per month, what customers paid,
what was refunded, what Stripe kept and what reached the bank. It also needs the evidence
behind those numbers.

Options:
1. **Import every payment as an `Invoice`.** Rejected:
   - it duplicates documents Stripe already holds;
   - it would pollute the issuer's own `YYYYNNNN` series;
   - 10 000+ records a year in whole-file JSON (ADR 0002) would make every command slow.
2. **Monthly settlement records plus the archived raw reports (chosen).**

## Decision
- **Record:** one `PlatformMonth` per closed calendar month (Europe/Prague), per platform
  account, inside the issuer's profile (ADR 0008), stored in `data/platform_income.json`. It
  holds:
  - opening balance, gross activity, fees, net activity, payouts and closing balance;
  - counts of charges and payouts, and refunds;
  - the totals of Stripe's monthly fee tax invoice (amount and VAT);
  - references (sha256, size, path) to the raw report CSVs, archived under
    `archive/stripe/<YYYY-MM>/`.
- **Source:** Stripe's Reporting API, fetched through the official Stripe CLI (`stripe … --live`).
  The app never handles a Stripe key; the CLI's own login does (it expires every 90 days:
  `stripe login`). Everything goes through the `PlatformReports` port, so tests use a fake and
  CI needs no network. Report types per month:
  - `balance.summary.1`
  - `balance_change_from_activity.itemized.7`
  - `payout_reconciliation.itemized.7`
  - `all_fees.vat_invoice_v2.summarized.2`
- **Wrong-account guard:** a profile is linked to exactly one Stripe account id
  (`accounting stripe link`, confirmed by the user). Every sync first asks the CLI which
  account it is logged into and refuses on any mismatch.
- **Nothing is stored unless it reconciles.** Every month must satisfy:
  - opening + activity − payouts = closing (summary);
  - Σ itemized net = summary activity, and Σ itemized gross without `fee` rows = summary gross;
  - Σ payout-reconciliation net = summary payouts;
  - this month's opening balance = the previous month's closing balance;
  - one currency only, and no unknown summary categories.

  Any failure is reported and nothing is written.
- **Closed months are immutable.** A sync only adds months that are missing and fully covered
  by Stripe's available data (`data_available_end`), and it never overwrites a stored month.
- **Downloads are verified.** The downloaded file must have exactly the size Stripe reported;
  the CLI's trailing newline is stripped before checking.
- **Reporting:** platform income is shown next to invoiced totals, never added into the invoice
  statistics. The headline figure is gross activity (customer payments minus refunds, before
  fees). Fees are kept separately, because they become expenses once expenses exist.

## Consequences
- **Routine:** a monthly `accounting -p <profile> stripe sync`, and a dry run shows the table first.
- **Missing detail by design:** no per-customer data is kept in the book beyond the archived
  CSVs.
- **Fee totals differ by design:** the fee tax invoice (fees billed for a month) and the fees in
  the balance report (fees deducted in a month) are both stored and not forced to agree, because
  their timing differs.
- **Undocumented download path:** the CLI downloads report files from files.stripe.com with
  `--api-base https://files.stripe.com/`, which Stripe doesn't document. It is isolated in one
  adapter.
