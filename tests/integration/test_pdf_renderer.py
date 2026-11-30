from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from accounting.infrastructure.pdf.renderer import WeasyPrintInvoiceRenderer
from accounting.localization.cs import format_date
from tests.conftest import PREFERRED_ACCOUNT
from tests.unit.test_invoice import invoice

ISSUE = date(2024, 2, 29)  # deliberately far from "today"


def field(html: str, name: str) -> str:
    match = re.search(rf'data-field="{name}">([^<]+)<', html)
    assert match, f"missing data-field {name}"
    return match.group(1)


def test_issue_date_is_identical_everywhere_and_never_today() -> None:
    """Business rule: the footer shows the ISSUE date, never the rendering date."""
    html = WeasyPrintInvoiceRenderer().render_html(
        invoice("20240001", issue=ISSUE, due=date(2024, 3, 10))
    )
    assert field(html, "issue-date") == "29.02.2024"
    assert field(html, "footer-issue-date") == "29.02.2024"
    assert format_date(date.today()) not in html


def test_html_contains_core_fields_and_qr() -> None:
    html = WeasyPrintInvoiceRenderer().render_html(invoice("20240001", issue=ISSUE))
    for expected in (
        "20240001",
        "Acme s.r.o.",
        "Testovací Dodavatel",
        "1 000,00",
        "Kč",
        "0308",
        "19-2000145399/0800",
    ):
        assert expected in html
    assert "data:image/png;base64," in html
    assert "Nejsem plátce DPH" in html


def test_account_on_invoice_is_the_frozen_one() -> None:
    from dataclasses import replace

    from accounting.domain.shared.bank import BankAccount

    inv = replace(
        invoice("20240001", issue=ISSUE), bank_account=BankAccount.from_czech(PREFERRED_ACCOUNT)
    )
    html = WeasyPrintInvoiceRenderer().render_html(inv)
    assert PREFERRED_ACCOUNT in html


def test_user_template_override(tmp_path: Path) -> None:
    (tmp_path / "invoice.html").write_text("CUSTOM {{ invoice.number }}", encoding="utf-8")
    html = WeasyPrintInvoiceRenderer(override_dir=tmp_path).render_html(
        invoice("20240001", issue=ISSUE)
    )
    assert html == "CUSTOM 20240001"


def test_client_data_is_html_escaped() -> None:
    from dataclasses import replace

    inv = invoice("20240001", issue=ISSUE)
    inv = replace(inv, client=replace(inv.client, name="<script>x</script>"))
    html = WeasyPrintInvoiceRenderer().render_html(inv)
    assert "<script>x</script>" not in html
    assert "&lt;script&gt;" in html


@pytest.mark.pdf
def test_real_pdf_is_produced() -> None:
    pdf = WeasyPrintInvoiceRenderer().render_pdf(invoice("20240001", issue=ISSUE))
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 5_000
