"""Integer-won money helpers. No floats anywhere: rates are Decimal, amounts are int (KRW)."""
from __future__ import annotations

from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

WON_MAX = 10**13  # 10조 원: hard upper bound for any single amount


def D(value: int | str | Decimal) -> Decimal:
    if isinstance(value, float):  # pragma: no cover - guarded by schemas
        raise TypeError("float amounts are not allowed; pass integer won")
    return Decimal(value)


def floor_to_unit(amount: Decimal | int, unit: int = 1) -> int:
    """Truncate toward zero (amounts are non-negative) to a multiple of `unit` won.

    unit=10 implements the 국고금관리법 제47조 / 지방회계법 끝수 처리:
    tax amounts below 10 won are not collected.
    """
    if unit not in (1, 10):
        raise ValueError("unit must be 1 or 10")
    q = (D(amount) / unit).to_integral_value(rounding=ROUND_FLOOR)
    return int(q) * unit


def pct(amount: int, rate_pct: str | Decimal) -> Decimal:
    """amount × rate% as an exact Decimal (no rounding)."""
    return D(amount) * D(rate_pct) / Decimal(100)


def ratio_pct(part: int, whole: int, places: int = 2) -> str:
    """part/whole as a percentage string, half-up, fixed places. '0.00' when whole is 0."""
    if whole == 0:
        return "0." + "0" * places if places else "0"
    q = Decimal(1).scaleb(-places)
    return str((D(part) * 100 / D(whole)).quantize(q, rounding=ROUND_HALF_UP))


def won(amount: int) -> str:
    """Human format: 1234567 -> '1,234,567원'."""
    sign = "-" if amount < 0 else ""
    return f"{sign}{abs(int(amount)):,}원"
