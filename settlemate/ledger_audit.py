"""Expense-ledger audit: rule-based, explainable, deterministic.

Flags (weight = contribution to an item's 0-100 risk score):
  duplicate_payment   30  same merchant + same amount within `duplicate_window_minutes`
  missing_qualified_proof 25  amount > 30,000원 without 세금계산서/카드영수증/현금영수증
  non_deductible_merchant 25  유흥·주점 등 접대비/업무무관 의심 업종
  over_item_limit     15  amount > per-item limit
  late_night          10  23:00–05:59
  weekend_or_holiday   5  Sat/Sun or a supplied holiday date

Ledger risk score = round_half_up(0.5 × max item score + 0.5 × material-amount share %), capped at 100,
where "material" items are those scoring >= 15 (a weekend- or night-only flag alone is not material).
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

ProofType = Literal["tax_invoice", "card_receipt", "cash_receipt", "simple_receipt", "none"]
QUALIFIED_PROOFS = {"tax_invoice", "card_receipt", "cash_receipt"}
PROOF_LABEL = {
    "tax_invoice": "세금계산서", "card_receipt": "카드영수증", "cash_receipt": "현금영수증",
    "simple_receipt": "간이영수증", "none": "증빙 없음",
}
MATERIAL_ITEM_SCORE = 15
QUALIFIED_PROOF_THRESHOLD = 30_000  # 3만 원 초과 시 적격증빙 필요 (법인세법 §116, 소득세법 §160의2)

NON_DEDUCTIBLE_KEYWORDS = (
    "유흥", "단란", "주점", "룸살롱", "나이트", "클럽", "카지노", "가라오케", "호스트바", "노래연습장", "노래방", "안마", "성인",
)

WEIGHTS = {
    "duplicate_payment": 30,
    "missing_qualified_proof": 25,
    "non_deductible_merchant": 25,
    "over_item_limit": 15,
    "late_night": 10,
    "weekend_or_holiday": 5,
}
FLAG_LABEL = {
    "duplicate_payment": "중복 결제 의심",
    "missing_qualified_proof": "적격증빙 누락(3만 원 초과)",
    "non_deductible_merchant": "불공제·업무무관 의심 업종",
    "over_item_limit": "건당 한도 초과",
    "late_night": "심야 지출(23:00~06:00)",
    "weekend_or_holiday": "주말·공휴일 지출",
}
ACTION = {
    "duplicate_payment": "카드사 매출전표 2건을 대조해 실제 이중 승인인지 확인하고, 중복이면 승인취소(환불) 내역을 첨부하세요.",
    "missing_qualified_proof": "세금계산서·카드영수증·현금영수증 중 하나를 재발급받아 첨부하거나, 지출증빙 미수취 사유서를 작성하세요.",
    "non_deductible_merchant": "업무 관련성(참석자·목적)을 소명하세요. 소명 불가 시 접대비 한도 초과·손금불산입 대상으로 분류됩니다.",
    "over_item_limit": "사전 품의(결재) 문서 또는 한도 초과 승인 기록을 첨부하세요.",
    "late_night": "심야 사용 사유(야근 식대 등)와 참석자를 기재하세요.",
    "weekend_or_holiday": "주말·공휴일 업무 수행 근거(출장·행사 일정)를 첨부하세요.",
}


def _rating(score: int) -> str:
    if score >= 80:
        return "매우 높음"
    if score >= 50:
        return "높음"
    if score >= 20:
        return "주의"
    return "낮음"


def _parse_dt(d: str, t: str | None) -> tuple[date, datetime | None]:
    day = date.fromisoformat(d)
    if t is None:
        return day, None
    hh, mm = t.split(":")
    return day, datetime(day.year, day.month, day.day, int(hh), int(mm))


def _norm(s: str) -> str:
    return "".join(s.split()).lower()


def audit(expenses: list[dict], per_item_limit: int = 500_000, duplicate_window_minutes: int = 60,
          holidays: list[str] | None = None) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    holiday_set = {date.fromisoformat(h) for h in (holidays or [])}
    ids = [e["id"] for e in expenses]
    if len(set(ids)) != len(ids):
        warnings.append("중복된 경비 id가 있습니다. id는 건마다 고유해야 결과를 추적할 수 있습니다.")

    parsed = []
    for e in expenses:
        day, dt = _parse_dt(e["date"], e.get("time"))
        parsed.append((e, day, dt))

    items_out = []
    flagged_amount = 0
    material_amount = 0
    total_amount = 0
    counts = {k: 0 for k in WEIGHTS}
    for idx, (e, day, dt) in enumerate(parsed):
        flags: list[dict] = []
        amount = e["amount"]
        total_amount += amount
        merchant = e["merchant"]
        # duplicate: compare with every earlier item
        for j in range(idx):
            e2, day2, dt2 = parsed[j]
            if _norm(e2["merchant"]) != _norm(merchant) or e2["amount"] != amount:
                continue
            if dt is not None and dt2 is not None:
                gap = abs(int((dt - dt2).total_seconds()) // 60)
                if gap <= duplicate_window_minutes:
                    flags.append({"code": "duplicate_payment", "detail": f"{e2['id']}와 동일 가맹점·동일 금액, {gap}분 간격"})
                    break
            elif day == day2:
                flags.append({"code": "duplicate_payment", "detail": f"{e2['id']}와 동일 가맹점·동일 금액·같은 날(시각 미기재)"})
                break
        proof = e.get("proof_type", "none")
        if amount > QUALIFIED_PROOF_THRESHOLD and proof not in QUALIFIED_PROOFS:
            flags.append({"code": "missing_qualified_proof",
                          "detail": f"{amount:,}원 > 30,000원인데 증빙이 '{PROOF_LABEL[proof]}'"})
        haystack = _norm(merchant + " " + (e.get("merchant_category") or ""))
        hit = next((k for k in NON_DEDUCTIBLE_KEYWORDS if k in haystack), None)
        if hit:
            flags.append({"code": "non_deductible_merchant", "detail": f"업종 키워드 '{hit}' 감지"})
        if amount > per_item_limit:
            flags.append({"code": "over_item_limit", "detail": f"{amount:,}원 > 건당 한도 {per_item_limit:,}원"})
        if dt is not None and (dt.hour >= 23 or dt.hour < 6):
            flags.append({"code": "late_night", "detail": f"{dt:%H:%M} 결제"})
        if day.weekday() >= 5 or day in holiday_set:
            wd = "토일"[day.weekday() - 5] + "요일" if day.weekday() >= 5 else "공휴일"
            flags.append({"code": "weekend_or_holiday", "detail": f"{day.isoformat()} {wd}"})
        score = min(100, sum(WEIGHTS[f["code"]] for f in flags))
        for f in flags:
            f["label"] = FLAG_LABEL[f["code"]]
            counts[f["code"]] += 1
        if flags:
            flagged_amount += amount
        if score >= MATERIAL_ITEM_SCORE:
            material_amount += amount
        items_out.append({
            "id": e["id"], "date": e["date"], "time": e.get("time"), "merchant": merchant, "amount": amount,
            "proof_type": proof, "payer": e.get("payer"), "memo": e.get("memo"),
            "risk_score": score, "flags": flags,
        })

    max_item = max((i["risk_score"] for i in items_out), default=0)
    share = Decimal(0) if total_amount == 0 else Decimal(material_amount) * 100 / Decimal(total_amount)
    ledger_score = int((Decimal(max_item) / 2 + share / 2).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    ledger_score = min(100, ledger_score)

    checklist = []
    for code in WEIGHTS:
        affected = [i["id"] for i in items_out if any(f["code"] == code for f in i["flags"])]
        if affected:
            checklist.append({"code": code, "label": FLAG_LABEL[code], "item_ids": affected, "action": ACTION[code]})

    result = {
        "summary": {
            "item_count": len(items_out),
            "total_amount": total_amount,
            "flagged_item_count": sum(1 for i in items_out if i["flags"]),
            "flagged_amount": flagged_amount,
            "material_item_count": sum(1 for i in items_out if i["risk_score"] >= MATERIAL_ITEM_SCORE),
            "material_amount": material_amount,
            "material_amount_share_pct": str(share.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "risk_score": ledger_score,
            "risk_rating": _rating(ledger_score),
            "flag_counts": counts,
            "score_formula": "round(0.5×최고 건별 점수 + 0.5×중요 지적(건별 15점 이상) 금액 비중%)",
        },
        "rules": {
            "qualified_proof_threshold": QUALIFIED_PROOF_THRESHOLD,
            "per_item_limit": per_item_limit,
            "duplicate_window_minutes": duplicate_window_minutes,
            "late_night": "23:00~05:59",
            "weights": WEIGHTS,
        },
        "items": items_out,
        "checklist": checklist,
    }
    return result, warnings
