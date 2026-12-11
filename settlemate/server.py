"""SettleMate MCP — Streamable HTTP MCP server (FastMCP) at /mcp, health at /health.

Stateless, in-memory, deterministic. No outbound network, no file or DB writes.
Run:  PORT=8000 python -m settlemate.server
"""
from __future__ import annotations

import os
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import ledger_audit, package, reconcile, transfers, withholding
from .envelope import ENGINE, clean_message, envelope
from .schemas import Contract, ExpenseItem, PayeeAccount, Payment, SharedExpense

TOOL_NAMES = [
    "calculate_korean_withholding",
    "audit_expense_ledger",
    "compute_min_transfers",
    "reconcile_settlement_batch",
    "format_settlement_package",
]

INSTRUCTIONS = (
    "SettleMate(정산메이트): 한국 프리랜서·팀·소규모 법인의 원천징수(3.3%/8.8%), 부가세, 경비 감사, "
    "N분의1 최소 송금, 계약 대사를 1원 단위로 계산하는 결정론적 MCP 서버. 금액 입력·출력 단위는 정수 원. "
    "각 도구의 응답은 envelope(tool, engine, result, warnings, privacy, content_filter, digest) 형식이며, "
    "format_settlement_package는 다른 도구의 envelope를 입력받아 digest 검증 후 문서를 생성함."
)


class SettleMateMCP(FastMCP):
    """FastMCP whose tool-call errors are sanitized and PII-masked like normal results."""

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        try:
            return await super().call_tool(name, arguments)
        except Exception as e:  # validation / ValueError messages can echo raw input text
            raise ToolError(clean_message(_error_text(name, e))) from None


def _error_text(name: str, exc: BaseException) -> str:
    """Error text without raw input values (pydantic truncates them mid-phrase)."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, ValidationError):
            parts = [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in seen.errors()]
            return f"Error executing tool {name}: invalid arguments — " + "; ".join(parts)
        seen = seen.__cause__ or seen.__context__
    return str(exc)


mcp = SettleMateMCP(
    "settlemate-mcp",
    instructions=INSTRUCTIONS,
    host="0.0.0.0",
    port=int(os.getenv("PORT", "8000")),
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    log_level=os.getenv("LOG_LEVEL", "WARNING"),  # never log payloads (PII)
    # Hosted behind the Be My Agent reverse proxy ({slug}.{domain}): Host header is not localhost.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "settlemate-mcp", "engine": ENGINE,
                         "tools": TOOL_NAMES, "transport": "streamable-http", "path": "/mcp"})


@mcp.custom_route("/", methods=["GET"])
async def root(_: Request) -> JSONResponse:
    return JSONResponse({"service": "settlemate-mcp", "mcp_endpoint": "/mcp", "health": "/health"})


@mcp.tool()
def calculate_korean_withholding(
    income_type: Annotated[Literal["business", "other", "vat"], Field(
        description="business=사업소득 3.3%(소득세3%+지방0.3%), other=기타소득 8.8%(필요경비60%·과세최저한), vat=부가세10%")],
    amount: Annotated[int, Field(ge=0, le=10**13, description="금액(원, 정수). gross_to_net이면 지급액/공급가액, net_to_gross이면 실수령액/합계금액")],
    direction: Annotated[Literal["gross_to_net", "net_to_gross"], Field(
        description="gross_to_net=지급액→실수령액(부가세: 공급가액→합계), net_to_gross=실수령액→계약금액 역산(부가세: 합계→공급가액)")] = "gross_to_net",
    truncation_unit: Annotated[Literal[1, 10] | None, Field(
        description="세액 끝수 절사 단위. 기본: 원천징수 10원(국고금관리법), 부가세 1원")] = None,
    necessary_expense_rate_pct: Annotated[int, Field(ge=0, le=100, description="기타소득 필요경비율(%) 기본 60")] = 60,
) -> dict[str, Any]:
    """한국 원천징수·부가세 계산기 / Korean withholding & VAT calculator.

    입력: 소득 구분, 금액(정수 원), 계산 방향, 절사 단위, 필요경비율.
    계산: 사업소득 3.3%, 기타소득 8.8%(필요경비 60% 공제, 기타소득금액 5만 원 이하 과세최저한 판정),
    부가세 10% 정산·역산. net_to_gross는 목표 실수령액이 산출되는 최소 계약금액을 산출하며,
    10원 절사로 정확히 일치하지 않는 경우 차액을 warnings에 기재.
    반환: envelope {tool, engine, result, warnings, privacy, content_filter, digest}.
    """
    result, warnings = withholding.calculate(income_type, direction, amount, truncation_unit, necessary_expense_rate_pct)
    return envelope("calculate_korean_withholding", result, warnings)


@mcp.tool()
def audit_expense_ledger(
    expenses: Annotated[list[ExpenseItem], Field(min_length=1, max_length=2000, description="경비 내역 배열")],
    per_item_limit: Annotated[int, Field(ge=0, le=10**13, description="건당 한도(원) 기본 500,000")] = 500_000,
    duplicate_window_minutes: Annotated[int, Field(ge=0, le=10080, description="중복 결제 판정 시간창(분) 기본 60")] = 60,
    holidays: Annotated[list[str] | None, Field(description="공휴일 YYYY-MM-DD 목록(선택)")] = None,
) -> dict[str, Any]:
    """팀·법인·프로젝트 경비 감사 / Expense-ledger audit.

    입력: 경비 내역 배열, 건당 한도, 중복 판정 시간창, 공휴일 목록.
    탐지 규칙: 중복 결제(동일 가맹점·동일 금액·근접 시각), 3만 원 초과 적격증빙 누락, 심야(23:00~06:00)·주말
    지출, 건당 한도 초과, 유흥·주점 등 불공제 의심 업종.
    반환: 건별 점수, 원장 전체 감사 위험 점수(0~100), 항목별 보완 체크리스트(envelope).
    """
    result, warnings = ledger_audit.audit([e.model_dump() for e in expenses], per_item_limit,
                                          duplicate_window_minutes, holidays)
    return envelope("audit_expense_ledger", result, warnings)


@mcp.tool()
def compute_min_transfers(
    participants: Annotated[list[str], Field(min_length=1, max_length=200, description="참여자 이름 목록(순서가 단수 보정 동점 우선순위)")],
    expenses: Annotated[list[SharedExpense], Field(min_length=1, max_length=2000, description="공동 지출 목록")],
) -> dict[str, Any]:
    """다자간 정산·최소 송금 경로 / Group settlement with minimum transfers.

    입력: 참여자 목록, 공동 지출 목록(균등·부분 균등 shared_by·가중치 weights·확정 금액 fixed_shares).
    계산: 지출별 분담액의 1원 단위 배분(잔여 1원은 최대 잔여 우선, 동점은 참여자 순서)과 단수 보정 내역,
    참여자별 순채권/순채무, 영합(zero-sum) 부분집합 분할 DP 기반 최소 이체 횟수 송금 목록.
    반환: 참여자별 잔액, 지출별 배분, 송금 목록(envelope).
    """
    result, warnings = transfers.settle(participants, [e.model_dump() for e in expenses])
    return envelope("compute_min_transfers", result, warnings)


@mcp.tool()
def reconcile_settlement_batch(
    contracts: Annotated[list[Contract], Field(min_length=1, max_length=2000, description="계약·견적 내역")],
    payments: Annotated[list[Payment], Field(max_length=5000, description="실제 지급·입금 내역")],
    truncation_unit: Annotated[Literal[1, 10], Field(description="원천징수 세액 절사 단위(기본 10원)")] = 10,
) -> dict[str, Any]:
    """계약 vs 지급 대사 / Contract-to-payment reconciliation.

    입력: 계약 목록, 지급 목록, 세액 절사 단위.
    계산: 계약금액과 실제 지급(지급액+원천징수액, 또는 공급가액+부가세)의 대조.
    반환: 계약별 미정산 잔액·과지급·세율 오적용(예: 기타소득에 3.3% 적용) 판정, 계약 없는 지급 목록(envelope).
    """
    result, warnings = reconcile.reconcile([c.model_dump() for c in contracts], [p.model_dump() for p in payments],
                                           truncation_unit)
    return envelope("reconcile_settlement_batch", result, warnings)


@mcp.tool()
def format_settlement_package(
    title: Annotated[str, Field(min_length=1, max_length=120, description="정산 건 제목")],
    withholding_results: Annotated[list[dict[str, Any]] | None, Field(
        description="calculate_korean_withholding 응답 envelope 목록")] = None,
    audit_result: Annotated[dict[str, Any] | None, Field(description="audit_expense_ledger 응답 envelope")] = None,
    transfers_result: Annotated[dict[str, Any] | None, Field(description="compute_min_transfers 응답 envelope")] = None,
    reconcile_result: Annotated[dict[str, Any] | None, Field(description="reconcile_settlement_batch 응답 envelope")] = None,
    period: Annotated[str | None, Field(max_length=60, description="정산 기간")] = None,
    organization: Annotated[str | None, Field(max_length=120, description="조직·팀 이름")] = None,
    prepared_by: Annotated[str | None, Field(max_length=60, description="작성자")] = None,
    payee_accounts: Annotated[list[PayeeAccount] | None, Field(description="받는 사람 계좌(출력 시 마스킹)")] = None,
    contact: Annotated[str | None, Field(max_length=120, description="문의처(이메일·전화는 마스킹)")] = None,
) -> dict[str, Any]:
    """정산 패키지 문서화 / Render a copy-paste settlement package.

    입력: 다른 4개 도구의 envelope(선택), 제목·기간·조직·작성자·계좌·문의처.
    반환: (1) 마크다운 정산 요약서 (2) 증빙 보완 요청 안내문 (3) 송금 안내문, 입력 envelope별 digest 검증 결과.
    digest 불일치 시 warnings에 기재. 주민번호·계좌·전화·이메일은 마스킹 처리.
    """
    accounts = {a.name: a.account for a in (payee_accounts or [])}
    result, warnings = package.build(title, period, organization, prepared_by, withholding_results or [],
                                     audit_result, transfers_result, reconcile_result, accounts, contact)
    return envelope("format_settlement_package", result, warnings)


def main() -> None:
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
