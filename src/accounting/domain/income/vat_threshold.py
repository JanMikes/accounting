"""Czech VAT registration thresholds (zákon o DPH, § 6), as amended from 1 January 2025.

- 2 000 000 Kč turnover in a calendar year → registration (payer from 1 January of the next
  year);
- 2 536 500 Kč within the year → payer from the day after exceeding it.
Turnover (obrat) is not identical to invoiced/gross amounts (exempt supplies, place of supply
abroad, …). The app shows the figures; the tax adviser decides. Before 2025 the test was any
12 consecutive months, which is why the rolling-12-months figure is shown as well.
"""

from __future__ import annotations

from decimal import Decimal

REGISTRATION_THRESHOLD = Decimal(2_000_000)
IMMEDIATE_THRESHOLD = Decimal(2_536_500)
