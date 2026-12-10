"""Contract-vs-payment reconciliation (payer / 원천징수의무자 viewpoint).

For each contract the expected tax is recomputed per payment with the withholding engine:
  business/other: payment gross portion = paid_amount + tax_amount (원천징수액)
                  expected tax = withhold(gross portion)
  vat:            contract_amount is 공급가액; payment = 공급가액 + VAT
                  supply portion = paid_amount − tax_amount, expected VAT = floor(supply × 10%)
  none:           no tax; paid_amount is compared directly.

Detected issues: outstanding (미지급·미수 잔액), overpaid (과지급), tax_rate_mismatch (세율 오적용,
with the rate that was most likely applied), unmatched_payment (계약 없는 입금), no_payment.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Literal

from .money import ratio_pct
from .withholding import vat_forward, withhold

ContractIncome = Literal["business", "other", "vat", "none"]
KNOWN_RATES = [("0%", 0), ("3.3%(사업소득)", 330), ("8.8%(기타소득)", 880), ("10%(부가세)", 1000), ("22%(기타소득 필요경비 미적용)", 2200)]


def _expected_tax(income_type: str, paid: int, tax: int, unit: int) -> int:
    if income_type == "business":
        return withhold(paid + tax, "business", unit).total_tax
    if income_type == "other":
        return withhold(paid + tax, "other", unit, Decimal(60)).total_tax
    if income_type == "vat":
        return vat_forward(paid - tax)["vat_amount"]
    return 0


def _guess_rate(income_type: str, paid: int, tax: int) -> str:
    base = paid - tax if income_type == "vat" else paid + tax
    if base <= 0:
        return "판단 불가"
    bp = tax * 10000 // base  # basis points, floored
    label, _ = min(KNOWN_RATES, key=lambda kr: (abs(kr[1] - bp), kr[1]))
    return f"{label} 추정 (실제 {ratio_pct(tax, base)}%)"


def reconcile(contracts: list[dict], payments: list[dict], truncation_unit: int = 10) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    cids = [c["contract_id"] for c in contracts]
    if len(set(cids)) != len(cids):
        raise ValueError("contract_id must be unique")
    by_contract: dict[str, list[dict]] = {c: [] for c in cids}
    unmatched = []
    for p in payments:
        if p["contract_id"] in by_contract:
            by_contract[p["contract_id"]].append(p)
        else:
            unmatched.append({"payment_id": p["payment_id"], "contract_id": p["contract_id"],
                              "paid_amount": p["paid_amount"], "issue": "계약 내역에 없는 지급/입금"})

    rows = []
    totals = {"contract_amount": 0, "settled_amount": 0, "outstanding_amount": 0, "overpaid_amount": 0,
              "tax_difference_amount": 0}
    counts = {"settled": 0, "outstanding": 0, "overpaid": 0, "tax_rate_mismatch": 0, "no_payment": 0}
    for c in contracts:
        itype = c.get("income_type", "none")
        amount = c["contract_amount"]
        pays = by_contract[c["contract_id"]]
        issues = []
        settled = 0  # amount of the contract base covered (gross for withholding, supply for vat)
        pay_rows = []
        for p in pays:
            paid, tax = p["paid_amount"], p.get("tax_amount", 0)
            exp_tax = _expected_tax(itype, paid, tax, truncation_unit)
            covered = paid - tax if itype == "vat" else paid + tax
            settled += covered
            row = {"payment_id": p["payment_id"], "date": p.get("date"), "paid_amount": paid, "tax_amount": tax,
                   "covered_base_amount": covered, "expected_tax_amount": exp_tax, "tax_difference": tax - exp_tax}
            if tax != exp_tax:
                row["applied_rate_guess"] = _guess_rate(itype, paid, tax)
                issues.append({"code": "tax_rate_mismatch", "payment_id": p["payment_id"],
                               "detail": f"세액 {tax:,}원 ≠ 기대 {exp_tax:,}원 (차이 {tax - exp_tax:+,}원), {row['applied_rate_guess']}"})
                totals["tax_difference_amount"] += abs(tax - exp_tax)
            pay_rows.append(row)
        diff = amount - settled
        if not pays:
            issues.append({"code": "no_payment", "detail": f"지급 내역 없음 — 전액 {amount:,}원 미정산"})
            counts["no_payment"] += 1
        if diff > 0:
            issues.append({"code": "outstanding", "detail": f"계약 {amount:,}원 중 {settled:,}원 정산, 잔액 {diff:,}원"})
            counts["outstanding"] += 1
            totals["outstanding_amount"] += diff
        elif diff < 0:
            issues.append({"code": "overpaid", "detail": f"계약 {amount:,}원 대비 {-diff:,}원 과지급"})
            counts["overpaid"] += 1
            totals["overpaid_amount"] += -diff
        if any(i["code"] == "tax_rate_mismatch" for i in issues):
            counts["tax_rate_mismatch"] += 1
        status = "settled" if not issues else "needs_review"
        if not issues:
            counts["settled"] += 1
        totals["contract_amount"] += amount
        totals["settled_amount"] += min(settled, amount)
        rows.append({
            "contract_id": c["contract_id"], "counterparty": c["counterparty"], "income_type": itype,
            "contract_amount": amount, "settled_base_amount": settled, "balance": diff,
            "status": status, "issue_codes": sorted({i["code"] for i in issues}),
            "issues": issues, "payments": pay_rows,
        })
    if unmatched:
        warnings.append(f"계약과 매칭되지 않는 지급 {len(unmatched)}건이 있습니다.")
    result = {
        "summary": {"contract_count": len(contracts), "payment_count": len(payments), **totals,
                    "status_counts": counts, "unmatched_payment_count": len(unmatched),
                    "clean": not unmatched and counts["settled"] == len(contracts)},
        "contracts": rows,
        "unmatched_payments": unmatched,
        "rules": {"truncation_unit": truncation_unit,
                  "base": "사업·기타소득: 지급액+원천징수액=계약 기준액 / 부가세: 입금액−부가세=공급가액"},
    }
    return result, warnings
