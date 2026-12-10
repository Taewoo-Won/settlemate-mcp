"""Pydantic input models → JSON Schema exposed through MCP tools/list."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .money import WON_MAX

Won = Field(ge=0, le=WON_MAX, description="금액(원, 정수). Amount in KRW, integer won.")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExpenseItem(_Strict):
    id: str = Field(min_length=1, max_length=64, description="경비 건 고유 ID / unique item id")
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="결제일 YYYY-MM-DD")
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="결제 시각 HH:MM (24h)")
    merchant: str = Field(min_length=1, max_length=120, description="가맹점명 / merchant")
    amount: int = Won
    proof_type: Literal["tax_invoice", "card_receipt", "cash_receipt", "simple_receipt", "none"] = Field(
        default="none", description="증빙 종류: tax_invoice=세금계산서, card_receipt=카드영수증, cash_receipt=현금영수증, simple_receipt=간이영수증, none=없음")
    merchant_category: str | None = Field(default=None, max_length=60, description="업종(선택) e.g. 일반음식점, 유흥주점")
    payer: str | None = Field(default=None, max_length=60, description="사용자/결제자(선택)")
    memo: str | None = Field(default=None, max_length=300, description="메모(선택). 개인정보는 출력 시 마스킹")

    @field_validator("date")
    @classmethod
    def _valid_date(cls, v: str) -> str:
        date.fromisoformat(v)
        return v


class SharedExpense(_Strict):
    payer: str = Field(min_length=1, max_length=60, description="결제한 사람 (participants 중 1명)")
    amount: int = Field(ge=1, le=WON_MAX, description="지출 금액(원, 정수)")
    description: str | None = Field(default=None, max_length=120, description="지출 내용")
    shared_by: list[str] | None = Field(default=None, description="이 지출을 나눌 사람들(미지정 시 전원 균등)")
    weights: dict[str, int] | None = Field(default=None, description="분담 비율(정수 가중치) e.g. {'민지':2,'준호':1}")
    fixed_shares: dict[str, int] | None = Field(default=None, description="사람별 확정 금액(합계 = amount)")


class Contract(_Strict):
    contract_id: str = Field(min_length=1, max_length=64)
    counterparty: str = Field(min_length=1, max_length=120, description="거래 상대방")
    contract_amount: int = Field(ge=0, le=WON_MAX, description="계약금액: 사업·기타소득은 세전 지급액, 부가세는 공급가액")
    income_type: Literal["business", "other", "vat", "none"] = Field(
        default="none", description="business=사업소득3.3%, other=기타소득8.8%, vat=부가세10%, none=세금 없음")


class Payment(_Strict):
    payment_id: str = Field(min_length=1, max_length=64)
    contract_id: str = Field(min_length=1, max_length=64)
    paid_amount: int = Field(ge=0, le=WON_MAX, description="실제 이체·입금액")
    tax_amount: int = Field(default=0, ge=0, le=WON_MAX, description="원천징수액 합계(사업·기타소득) 또는 부가세액(vat)")
    date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class PayeeAccount(_Strict):
    name: str = Field(min_length=1, max_length=60)
    account: str = Field(min_length=1, max_length=80, description="은행명+계좌번호. 출력 시 자동 마스킹")
