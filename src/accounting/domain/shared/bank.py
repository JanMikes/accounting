"""Bank accounts: Czech account numbers (mod-11) and IBAN (ISO 13616, mod-97).

Czech account format: ``[prefix-]number/bank_code`` — prefix up to 6 digits, number up to 10,
bank code 4 digits. Both prefix and number carry a mod-11 weighted checksum (ČNB vyhláška 169/2011).
Czech IBAN: ``CZ`` + 2 check digits + bank code (4) + prefix (6, zero-padded) + number (10, zero-padded).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from accounting.domain.errors import ValidationError

_CZ_ACCOUNT_RE = re.compile(r"^(?:(?P<prefix>\d{1,6})-)?(?P<number>\d{1,10})/(?P<bank>\d{4})$")
_PREFIX_WEIGHTS = (10, 5, 8, 4, 2, 1)
_NUMBER_WEIGHTS = (6, 3, 7, 9, 10, 5, 8, 4, 2, 1)


def _mod11_ok(digits: str, weights: tuple[int, ...]) -> bool:
    padded = digits.zfill(len(weights))
    return sum(int(d) * w for d, w in zip(padded, weights, strict=True)) % 11 == 0


def parse_czech_account(account: str) -> tuple[str, str, str]:
    """Split '19-2000145399/0800' → ('19', '2000145399', '0800'). Validates the mod-11 checksums."""
    match = _CZ_ACCOUNT_RE.match(account.strip())
    if not match:
        raise ValidationError(
            f"Not a Czech account number (expected [prefix-]number/bank): {account}"
        )
    prefix = match.group("prefix") or "0"
    number = match.group("number")
    bank = match.group("bank")
    if not _mod11_ok(prefix, _PREFIX_WEIGHTS) or not _mod11_ok(number, _NUMBER_WEIGHTS):
        raise ValidationError(f"Czech account number fails the mod-11 checksum: {account}")
    return prefix, number, bank


def _iban_remainder(iban: str) -> int:
    rearranged = iban[4:] + iban[:4]
    numeric = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(numeric) % 97


def normalize_iban(iban: str) -> str:
    return re.sub(r"\s+", "", iban).upper()


def is_valid_iban(iban: str) -> bool:
    candidate = normalize_iban(iban)
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", candidate):
        return False
    return _iban_remainder(candidate) == 1


def czech_iban(account: str) -> str:
    """Compute the IBAN for a Czech account number ('19-2000145399/0800' → 'CZ6508000000192000145399')."""
    prefix, number, bank = parse_czech_account(account)
    bban = bank + prefix.zfill(6) + number.zfill(10)
    check = 98 - _iban_remainder("CZ00" + bban)
    return f"CZ{check:02d}{bban}"


def format_iban(iban: str) -> str:
    """Group in blocks of four for humans: 'CZ65 0800 0000 1920 0014 5399'."""
    compact = normalize_iban(iban)
    return " ".join(compact[i : i + 4] for i in range(0, len(compact), 4))


@dataclass(frozen=True, slots=True)
class BankAccount:
    """Where the client should pay. `number` is the human/domestic form shown on the invoice."""

    number: str
    iban: str | None = None
    swift: str | None = None
    bank_name: str | None = None

    def __post_init__(self) -> None:
        if not self.number.strip():
            raise ValidationError("Bank account number must not be empty")
        if self.iban is not None:
            if not is_valid_iban(self.iban):
                raise ValidationError(f"Invalid IBAN for account {self.number}")
            object.__setattr__(self, "iban", normalize_iban(self.iban))

    @classmethod
    def from_czech(
        cls, number: str, swift: str | None = None, bank_name: str | None = None
    ) -> BankAccount:
        """Build from a Czech account number, computing the IBAN."""
        return cls(number=number, iban=czech_iban(number), swift=swift, bank_name=bank_name)

    @property
    def iban_formatted(self) -> str | None:
        return format_iban(self.iban) if self.iban else None
