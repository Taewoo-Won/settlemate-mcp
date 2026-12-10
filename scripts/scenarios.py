"""The three judge-facing test scenarios. Shared by the HTTP E2E harness and the unit tests.

Each scenario is an ordered list of steps. A step is (tool_name, arguments) or
(tool_name, callable(previous_results) -> arguments) when it consumes earlier outputs.
"""
from __future__ import annotations

SCENARIO_1 = {
    "id": "S1",
    "title": "프리랜서 강사·디자이너 원천징수 & 세금계산서 역산",
    "steps": [
        ("calculate_korean_withholding", {"income_type": "other", "direction": "gross_to_net", "amount": 1_000_000}),
        ("calculate_korean_withholding", {"income_type": "other", "direction": "gross_to_net", "amount": 120_000}),
        ("calculate_korean_withholding", {"income_type": "business", "direction": "net_to_gross", "amount": 2_000_000}),
        ("calculate_korean_withholding", {"income_type": "vat", "direction": "net_to_gross", "amount": 3_300_000}),
    ],
}

S2_EXPENSES = [
    {"id": "E-01", "date": "2026-11-14", "time": "19:20", "merchant": "한우마을 정육식당", "amount": 186_000,
     "proof_type": "card_receipt", "payer": "민지"},
    {"id": "E-02", "date": "2026-11-14", "time": "19:24", "merchant": "한우마을 정육식당", "amount": 186_000,
     "proof_type": "card_receipt", "payer": "민지"},
    {"id": "E-03", "date": "2026-11-14", "time": "23:40", "merchant": "별빛 노래연습장", "amount": 54_000,
     "proof_type": "simple_receipt", "payer": "서연"},
    {"id": "E-04", "date": "2026-11-13", "time": "10:05", "merchant": "다이소 강남점", "amount": 28_500,
     "proof_type": "simple_receipt", "payer": "하은"},
    {"id": "E-05", "date": "2026-11-12", "time": "14:00", "merchant": "스터디카페 작업실", "amount": 45_000,
     "proof_type": "none", "payer": "준호"},
    {"id": "E-06", "date": "2026-11-11", "time": "09:30", "merchant": "클라우드 서버 연간 이용료", "amount": 612_000,
     "proof_type": "card_receipt", "payer": "도윤"},
]

SCENARIO_2 = {
    "id": "S2",
    "title": "공모전 팀 MT 경비 감사 + 5명 N분의1 최소 송금",
    "steps": [
        ("audit_expense_ledger", {"expenses": S2_EXPENSES}),
        ("compute_min_transfers", {
            "participants": ["민지", "준호", "서연", "도윤", "하은"],
            "expenses": [
                {"payer": "민지", "amount": 186_000, "description": "한우 회식"},
                {"payer": "준호", "amount": 250_000, "description": "펜션 숙박"},
                {"payer": "서연", "amount": 54_000, "description": "노래방", "shared_by": ["준호", "서연", "도윤"]},
                {"payer": "도윤", "amount": 100_000, "description": "렌터카", "shared_by": ["민지", "도윤", "하은"]},
                {"payer": "하은", "amount": 28_500, "description": "장보기"},
            ],
        }),
    ],
}

S3_CONTRACTS = [
    {"contract_id": "C-01", "counterparty": "김디자인 스튜디오", "contract_amount": 3_000_000, "income_type": "business"},
    {"contract_id": "C-02", "counterparty": "이강사 900101-1234567", "contract_amount": 1_000_000, "income_type": "other"},
    {"contract_id": "C-03", "counterparty": "(주)픽셀랩", "contract_amount": 5_000_000, "income_type": "vat"},
    {"contract_id": "C-04", "counterparty": "박번역", "contract_amount": 800_000, "income_type": "business"},
]
S3_PAYMENTS = [
    {"payment_id": "P-01", "contract_id": "C-01", "paid_amount": 2_901_000, "tax_amount": 99_000, "date": "2026-11-20"},
    {"payment_id": "P-02", "contract_id": "C-02", "paid_amount": 967_000, "tax_amount": 33_000, "date": "2026-11-21"},
    {"payment_id": "P-03", "contract_id": "C-03", "paid_amount": 3_300_000, "tax_amount": 300_000, "date": "2026-11-25"},
    {"payment_id": "P-04", "contract_id": "C-04", "paid_amount": 773_600, "tax_amount": 26_400, "date": "2026-11-26"},
    {"payment_id": "P-05", "contract_id": "C-04", "paid_amount": 773_600, "tax_amount": 26_400, "date": "2026-11-27"},
    {"payment_id": "P-06", "contract_id": "C-99", "paid_amount": 150_000, "tax_amount": 0, "date": "2026-11-28"},
]

SCENARIO_3 = {
    "id": "S3",
    "title": "외주 계약 대사 + 정산 패키지 문서화(개인정보 자동 마스킹)",
    "steps": [
        ("reconcile_settlement_batch", {"contracts": S3_CONTRACTS, "payments": S3_PAYMENTS}),
        ("format_settlement_package", lambda prev: {
            "title": "2026년 11월 외주 정산",
            "period": "2026-11-01 ~ 2026-11-30",
            "organization": "Selfwinding",
            "reconcile_result": prev[0],
            "payee_accounts": [{"name": "(주)픽셀랩", "account": "기업은행 123-456789-01-012"}],
            "contact": "정산 담당 010-1234-5678",
        }),
    ],
}

SCENARIOS = [SCENARIO_1, SCENARIO_2, SCENARIO_3]


def resolve_args(step_args, prev_results: list) -> dict:
    return step_args(prev_results) if callable(step_args) else step_args
