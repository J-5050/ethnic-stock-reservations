"""India-locale helpers: INR (₹) with lakh/crore grouping, IST, DD/MM/YYYY.

Design rule: store money as integer *paise* and instants as UTC epoch seconds;
convert to Indian presentation only at the edge via these functions.
India observes no DST, so a fixed +05:30 offset is exact and needs no tzdata.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
RUPEE = "\u20b9"


def group_indian(digits: str) -> str:
    """'1234567' -> '12,34,567' (last 3 digits, then groups of 2)."""
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def format_number(value: int | float, decimals: int = 0) -> str:
    """Indian digit grouping. 1234567 -> '12,34,567'."""
    negative = value < 0
    text = f"{abs(value):.{decimals}f}"
    whole, _, frac = text.partition(".")
    out = group_indian(whole) + (f".{frac}" if frac else "")
    return f"-{out}" if negative else out


def format_inr(paise: int, *, symbol: bool = True) -> str:
    """Integer paise -> '₹12,34,567.50'. Exact: no float arithmetic on money."""
    if not isinstance(paise, int):
        raise TypeError("money must be integer paise")
    negative = paise < 0
    rupees, p = divmod(abs(paise), 100)
    body = f"{group_indian(str(rupees))}.{p:02d}"
    return ("-" if negative else "") + (RUPEE if symbol else "") + body


def format_inr_words(paise: int) -> str:
    """Compact human form: ₹2.50 Cr, ₹12.35 Lakh, else full amount."""
    rupees = abs(paise) / 100
    sign = "-" if paise < 0 else ""
    if rupees >= 1_00_00_000:
        return f"{sign}{RUPEE}{rupees / 1_00_00_000:.2f} Cr"
    if rupees >= 1_00_000:
        return f"{sign}{RUPEE}{rupees / 1_00_000:.2f} Lakh"
    return format_inr(paise)


def parse_inr(text: str) -> int:
    """'₹12,34,567.50' -> 123456750 paise."""
    cleaned = text.replace(RUPEE, "").replace("Rs.", "").replace(",", "").strip()
    whole, _, frac = cleaned.partition(".")
    frac = (frac + "00")[:2]
    sign = -1 if whole.startswith("-") else 1
    return sign * (abs(int(whole or "0")) * 100 + int(frac))


def to_ist(epoch_seconds: float) -> datetime:
    return datetime.fromtimestamp(epoch_seconds, tz=IST)


def format_date(epoch_seconds: float) -> str:
    """DD/MM/YYYY in IST."""
    return to_ist(epoch_seconds).strftime("%d/%m/%Y")


def format_datetime(epoch_seconds: float) -> str:
    """'14/12/2026 03:45:10 PM IST'."""
    return to_ist(epoch_seconds).strftime("%d/%m/%Y %I:%M:%S %p") + " IST"


def parse_date(text: str) -> datetime:
    """Parse DD/MM/YYYY as midnight IST (the only date format accepted)."""
    return datetime.strptime(text, "%d/%m/%Y").replace(tzinfo=IST)
