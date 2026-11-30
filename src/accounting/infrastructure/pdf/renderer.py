"""Invoice → HTML (Jinja2) → PDF (WeasyPrint), with an embedded QR Platba code."""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from pathlib import Path

import qrcode
from jinja2 import ChoiceLoader, Environment, FileSystemLoader, PackageLoader, select_autoescape

from accounting.domain.invoicing.invoice import Invoice
from accounting.domain.payments.spayd import build_spayd
from accounting.domain.shared.bank import BankAccount
from accounting.localization.cs import currency_symbol, format_date, format_number

TEMPLATE_NAME = "invoice.html"


@dataclass(frozen=True, slots=True)
class ItemView:
    description: str
    quantity: str
    unit_price: str
    total: str


@dataclass(frozen=True, slots=True)
class InvoiceView:
    """Everything the template prints, pre-formatted. Templates never format or compute."""

    number: str
    variable_symbol: str
    constant_symbol: str | None
    payment_method: str
    bank_account: BankAccount
    issue_date_cz: str
    due_date_cz: str
    items: tuple[ItemView, ...]
    total: str
    currency_symbol: str

    @classmethod
    def of(cls, invoice: Invoice) -> InvoiceView:
        return cls(
            number=str(invoice.number),
            variable_symbol=invoice.variable_symbol,
            constant_symbol=invoice.constant_symbol,
            payment_method=invoice.payment_method,
            bank_account=invoice.bank_account,
            issue_date_cz=format_date(invoice.issue_date),
            due_date_cz=format_date(invoice.due_date),
            items=tuple(
                ItemView(
                    description=i.description,
                    quantity=format_number(i.quantity),
                    unit_price=format_number(i.unit_price),
                    total=format_number(i.total),
                )
                for i in invoice.items
            ),
            total=format_number(invoice.total),
            currency_symbol=currency_symbol(invoice.currency),
        )


def qr_png_data_uri(text: str) -> str:
    qr = qrcode.QRCode(
        version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2
    )
    qr.add_data(text)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


class WeasyPrintInvoiceRenderer:
    """Renders with the packaged template; a file at ``<data_dir>/templates/invoice.html`` overrides it."""

    def __init__(self, override_dir: Path | None = None) -> None:
        loaders: list[FileSystemLoader | PackageLoader] = []
        if override_dir is not None and override_dir.is_dir():
            loaders.append(FileSystemLoader(str(override_dir)))
        loaders.append(PackageLoader("accounting.infrastructure.pdf", "templates"))
        self._env = Environment(
            loader=ChoiceLoader(loaders), autoescape=select_autoescape(["html", "xml"])
        )

    def render_html(self, invoice: Invoice) -> str:
        payment = invoice.payment_request()
        return self._env.get_template(TEMPLATE_NAME).render(
            invoice=InvoiceView.of(invoice),
            supplier=invoice.supplier,
            client=invoice.client,
            qr_data_uri=qr_png_data_uri(build_spayd(payment)) if payment else None,
        )

    def render_pdf(self, invoice: Invoice) -> bytes:
        from weasyprint import HTML  # heavy import (pango); load only when actually rendering

        pdf = HTML(string=self.render_html(invoice)).write_pdf()
        assert isinstance(pdf, bytes)
        return pdf
