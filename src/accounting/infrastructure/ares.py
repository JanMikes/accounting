"""ARES — the public Czech business registry (ares.gov.cz), used to prefill new clients by IČ.

Only called on an explicit `accounting clients add --ic …`; sends nothing but the IČ.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from accounting.application.ports import CompanyRecord
from accounting.domain.errors import ValidationError
from accounting.domain.shared.party import Address

ARES_URL = "https://ares.gov.cz/ekonomicke-subjekty-v-be/rest/ekonomicke-subjekty/{ico}"


def _postal_code(value: object) -> str:
    digits = str(value or "").strip()
    return f"{digits[:3]} {digits[3:]}" if len(digits) == 5 else digits


def parse_ares(payload: dict[str, Any]) -> CompanyRecord:
    seat = payload.get("sidlo") or {}
    number = str(seat.get("cisloDomovni") or "")
    if seat.get("cisloOrientacni"):
        number += f"/{seat['cisloOrientacni']}{seat.get('cisloOrientacniPismeno') or ''}"
    place = seat.get("nazevUlice") or seat.get("nazevCastiObce") or seat.get("nazevObce") or ""
    street = f"{place} {number}".strip()

    city = seat.get("nazevMestskeCastiObvodu") or seat.get("nazevObce") or ""
    part = seat.get("nazevCastiObce")
    if part and part != city and not seat.get("nazevMestskeCastiObvodu"):
        city = f"{city} - {part}"
    return CompanyRecord(
        company_id=str(payload["ico"]),
        name=payload["obchodniJmeno"],
        vat_id=payload.get("dic"),
        address=Address(
            street=street,
            postal_code=_postal_code(seat.get("psc")),
            city=city,
            country=seat.get("nazevStatu") or "Česká republika",
        ),
    )


class AresRegistry:
    def __init__(self, timeout: float = 10.0) -> None:
        self._timeout = timeout

    def lookup(self, company_id: str) -> CompanyRecord | None:
        if not company_id.isdigit() or len(company_id) > 8:
            raise ValidationError(f"IČ must be up to 8 digits: {company_id}")
        request = urllib.request.Request(
            ARES_URL.format(ico=company_id.zfill(8)),
            headers={"Accept": "application/json", "User-Agent": "accounting-cli"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                return parse_ares(json.load(response))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise ValidationError(f"ARES lookup failed: HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ValidationError(f"ARES unreachable: {exc.reason}") from exc
