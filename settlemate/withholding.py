"""Korean withholding / VAT calculator (deterministic, integer won).

Rules implemented (2026 기준, 거주자 기준):
- business (사업소득, 인적용역): 소득세 3% + 지방소득세(소득세의 10%) = 3.3%
- other    (기타소득, 강연료·원고료 등): 필요경비 60%(조정 가능) 공제 → 기타소득금액 × 20% 소득세
            + 지방소득세 10%  ⇒ 지급액의 8.8%.
            과세최저한(소득세법 §84): 건별 기타소득금액 50,000원 이하 → 세액 0원.
- vat      (부가가치세): 공급가액 × 10%. 역산은 합계금액 ÷ 11 (원 미만 절사) = 세액.

끝수 처리: 원천징수 세액은 각 세목별로 10원 미만 절사(국고금관리법 §47, 지방회계법) — 기본값.
`truncation_unit=1`로 원 단위 절사만 적용할 수도 있다. 부가세는 원 미만 절사(기본 1원).
필요경비는 원 미만 절사(지급액 × 60% → floor)하고, 기타소득금액 = 지급액 − 필요경비.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from .money import D, floor_to_unit, pct

IncomeType = Literal["business", "other", "vat"]
Direction = Literal["gross_to_net", "net_to_gross"]

BUSINESS_INCOME_TAX_PCT = Decimal("3")
OTHER_INCOME_TAX_PCT = Decimal("20")
LOCAL_TAX_PCT_OF_INCOME_TAX = Decimal("10")
VAT_PCT = Decimal("10")
OTHER_INCOME_MINIMUM_TAXABLE = 50_000  # 과세최저한: 기타소득금액 건별 5만 원 이하 비과세

LABEL = {"business": "사업소득(3.3%)", "other": "기타소득(8.8%)", "vat": "부가가치세(10%)"}


@dataclass(frozen=True)
class WithholdingBreakdown:
    gross: int
    necessary_expense: int
    taxable_income: int
    income_tax: int
    local_income_tax: int
    minimum_threshold_applied: bool

    @property
    def total_tax(self) -> int:
        return self.income_tax + self.local_income_tax

    @property
    def net(self) -> int:
        return self.gross - self.total_tax


def withhold(gross: int, income_type: Literal["business", "other"], unit: int = 10,
             expense_rate_pct: Decimal = Decimal("60")) -> WithholdingBreakdown:
    if income_type == "business":
        income_tax = floor_to_unit(pct(gross, BUSINESS_INCOME_TAX_PCT), unit)
        local = floor_to_unit(pct(income_tax, LOCAL_TAX_PCT_OF_INCOME_TAX), unit)
        return WithholdingBreakdown(gross, 0, gross, income_tax, local, False)
    expense = floor_to_unit(pct(gross, expense_rate_pct), 1)
    taxable = gross - expense
    if taxable <= OTHER_INCOME_MINIMUM_TAXABLE:
        return WithholdingBreakdown(gross, expense, taxable, 0, 0, True)
    income_tax = floor_to_unit(pct(taxable, OTHER_INCOME_TAX_PCT), unit)
    local = floor_to_unit(pct(income_tax, LOCAL_TAX_PCT_OF_INCOME_TAX), unit)
    return WithholdingBreakdown(gross, expense, taxable, income_tax, local, False)


def _effective_rate(income_type: str, expense_rate_pct: Decimal) -> Decimal:
    if income_type == "business":
        return BUSINESS_INCOME_TAX_PCT * Decimal("1.1") / 100
    return (100 - expense_rate_pct) / 100 * OTHER_INCOME_TAX_PCT / 100 * Decimal("1.1")


def solve_gross_for_net(target_net: int, income_type: Literal["business", "other"], unit: int = 10,
                        expense_rate_pct: Decimal = Decimal("60")) -> tuple[int, bool]:
    """Smallest gross whose net equals target_net exactly.

    Each tax is truncated to `unit` won, so net(gross) is not monotone: it rises by at most 1 won
    per won of gross and drops when a tax crosses a truncation step. Several grosses can therefore
    give the same net; the smallest is returned. Because net never jumps upward, every net is
    reachable in practice; the exact=False branch (smallest gross with net >= target) is a
    defensive fallback so the payee is never short-changed.
    Search is bounded: all solutions lie within ±(unit·3+5) won of target/(1−rate), plus the
    tax-free region (gross == net) for 기타소득 과세최저한.
    """
    candidates: list[int] = []
    # tax-free region (other income below 과세최저한): net == gross
    if income_type == "other":
        b = withhold(target_net, "other", unit, expense_rate_pct)
        if b.minimum_threshold_applied:
            candidates.append(target_net)
    rate = _effective_rate(income_type, expense_rate_pct)
    approx = int((D(target_net) / (1 - rate)).to_integral_value())
    span = unit * 3 + 5
    lo, hi = max(target_net, approx - span), approx + span
    for g in range(lo, hi + 1):
        if withhold(g, income_type, unit, expense_rate_pct).net == target_net:
            candidates.append(g)
            break
    if candidates:
        return min(candidates), True
    for g in range(lo, hi + 1):
        if withhold(g, income_type, unit, expense_rate_pct).net >= target_net:
            return g, False
    raise ArithmeticError("no gross found in search window")  # pragma: no cover


def vat_forward(supply: int, unit: int = 1) -> dict:
    vat = floor_to_unit(pct(supply, VAT_PCT), unit)
    return {"supply_amount": supply, "vat_amount": vat, "total_amount": supply + vat}


def vat_reverse(total: int, unit: int = 1) -> dict:
    vat = floor_to_unit(D(total) / 11, unit)
    supply = total - vat
    forward_vat = floor_to_unit(pct(supply, VAT_PCT), unit)
    return {
        "supply_amount": supply,
        "vat_amount": vat,
        "total_amount": total,
        "forward_check_consistent": forward_vat == vat,
        "method": "세액 = 합계금액 ÷ 11 (원 미만 절사), 공급가액 = 합계금액 − 세액",
    }


def _breakdown_dict(b: WithholdingBreakdown, income_type: str) -> dict:
    d = {
        "gross_amount": b.gross,
        "income_tax": b.income_tax,
        "local_income_tax": b.local_income_tax,
        "total_withholding": b.total_tax,
        "net_amount": b.net,
    }
    if income_type == "other":
        d.update({
            "necessary_expense": b.necessary_expense,
            "taxable_income": b.taxable_income,
            "minimum_taxable_threshold": OTHER_INCOME_MINIMUM_TAXABLE,
            "minimum_threshold_applied": b.minimum_threshold_applied,
        })
    return d


def calculate(income_type: IncomeType, direction: Direction, amount: int,
              truncation_unit: int | None = None, necessary_expense_rate_pct: int = 60) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    unit = truncation_unit if truncation_unit is not None else (1 if income_type == "vat" else 10)
    exp = Decimal(necessary_expense_rate_pct)
    base = {
        "income_type": income_type,
        "income_type_label": LABEL[income_type],
        "direction": direction,
        "input_amount": amount,
        "truncation_unit": unit,
    }
    if income_type == "vat":
        if direction == "gross_to_net":
            body = vat_forward(amount, unit)
            body["explanation"] = f"공급가액 {amount:,}원 × 10% = 부가세 {body['vat_amount']:,}원 → 합계 {body['total_amount']:,}원"
        else:
            body = vat_reverse(amount, unit)
            if not body["forward_check_consistent"]:
                warnings.append("합계금액이 11의 배수 경계에 있어 공급가액×10%와 역산 세액이 1원 다릅니다. 세금계산서 발행 시 공급가액 기준으로 재확인하세요.")
            body["explanation"] = f"합계 {amount:,}원 ÷ 11 = 부가세 {body['vat_amount']:,}원, 공급가액 {body['supply_amount']:,}원"
        return {**base, **body}, warnings

    if income_type == "other" and necessary_expense_rate_pct != 60:
        warnings.append(f"필요경비율 {necessary_expense_rate_pct}% 적용(기본 60%). 실제 필요경비 증빙 요건을 확인하세요.")

    if direction == "gross_to_net":
        b = withhold(amount, income_type, unit, exp)
        body = _breakdown_dict(b, income_type)
        body["exact_match"] = True
    else:
        gross, exact = solve_gross_for_net(amount, income_type, unit, exp)
        b = withhold(gross, income_type, unit, exp)
        body = _breakdown_dict(b, income_type)
        body["target_net_amount"] = amount
        body["exact_match"] = exact
        if not exact:
            warnings.append(
                f"{unit}원 미만 절사 때문에 실수령액이 정확히 {amount:,}원이 되는 계약금액은 없습니다. "
                f"계약금액 {gross:,}원 → 실수령액 {b.net:,}원(+{b.net - amount:,}원)으로 제시합니다.")
    if income_type == "business":
        body["explanation"] = (f"지급액 {b.gross:,}원 × 3% = 소득세 {b.income_tax:,}원, 지방소득세 {b.local_income_tax:,}원 "
                               f"→ 실수령액 {b.net:,}원")
    elif b.minimum_threshold_applied:
        body["explanation"] = (f"지급액 {b.gross:,}원 − 필요경비 {b.necessary_expense:,}원 = 기타소득금액 {b.taxable_income:,}원 "
                               f"≤ 50,000원 → 과세최저한 적용, 원천징수 0원")
    else:
        body["explanation"] = (f"지급액 {b.gross:,}원 − 필요경비 {b.necessary_expense:,}원 = 기타소득금액 {b.taxable_income:,}원 "
                               f"× 20% = 소득세 {b.income_tax:,}원, 지방소득세 {b.local_income_tax:,}원 → 실수령액 {b.net:,}원")
    return {**base, **body}, warnings
