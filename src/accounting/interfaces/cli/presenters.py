"""Terminal rendering (rich tables, the pre-issue recap)."""

from __future__ import annotations

from rich.table import Table

from accounting.domain.invoicing.invoice import Invoice
from accounting.localization.cs import format_date, format_money


def invoices_table(invoices: list[Invoice]) -> Table:
    table = Table(show_edge=False, header_style="bold")
    table.add_column("Číslo")
    table.add_column("Odběratel")
    table.add_column("Vystaveno")
    table.add_column("Splatnost")
    table.add_column("Částka", justify="right")
    table.add_column("Položky", overflow="ellipsis", max_width=48)
    for inv in invoices:
        table.add_row(
            str(inv.number),
            inv.client.name,
            format_date(inv.issue_date),
            format_date(inv.due_date),
            format_money(inv.total, inv.currency),
            "; ".join(i.description for i in inv.items),
        )
    return table


def recap_lines(invoice: Invoice, warnings: tuple[str, ...] = ()) -> list[str]:
    """The confirmation recap required before issuing (business rule)."""
    lines = [
        f"Invoice      {invoice.number}  "
        f"(VS {invoice.variable_symbol}, KS {invoice.constant_symbol or '-'})",
        f"Client       {invoice.client.name}  [{invoice.client_id}]"
        + (f"  IČ {invoice.client.company_id}" if invoice.client.company_id else ""),
        f"Issued       {format_date(invoice.issue_date)}",
        f"Due          {format_date(invoice.due_date)}  "
        f"({(invoice.due_date - invoice.issue_date).days} days)",
        f"Account      {invoice.bank_account.number}"
        + (f"  ({invoice.bank_account.bank_name})" if invoice.bank_account.bank_name else ""),
        "Items:",
    ]
    for item in invoice.items:
        qty = "" if item.quantity == 1 else f"{item.quantity} × "
        lines.append(
            f"  - {item.description}: {qty}{format_money(item.unit_price, invoice.currency)}"
        )
    lines.append(f"TOTAL        {format_money(invoice.total, invoice.currency)}")
    if invoice.note:
        lines.append(f"Note         {invoice.note}")
    lines.extend(f"! {w}" for w in warnings)
    return lines
