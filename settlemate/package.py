"""Render tool results into copy-paste-ready Korean Markdown documents.

Inputs are the envelopes returned by the other four tools. Each envelope's `digest` is
re-verified so a number altered between calls is flagged instead of silently published.
All output text passes through PII masking in the envelope layer.
"""
from __future__ import annotations

from .envelope import digest_of
from .money import won
from .withholding import vat_forward, withhold


def signed(x: int) -> str:
    return "0원" if x == 0 else f"{x:+,}원"

STATUS_KO = {"outstanding": "미정산 잔액", "overpaid": "과지급", "tax_rate_mismatch": "세율 오적용",
             "no_payment": "지급 없음"}


def _integrity(name: str, env: dict | None) -> dict | None:
    if env is None:
        return None
    if "result" not in env:
        return {"source": name, "status": "invalid", "detail": "result 필드가 없습니다"}
    if not env.get("digest"):
        return {"source": name, "status": "unverified", "detail": "digest 없음 — 원본 도구 출력을 그대로 전달하세요"}
    ok = env["digest"] == digest_of(env["result"])
    return {"source": name, "status": "verified" if ok else "altered",
            "detail": "원본 계산과 일치" if ok else "digest 불일치 — 계산 이후 값이 변경되었습니다. 원본 도구를 다시 호출하세요"}


def _withholding_md(items: list[dict]) -> list[str]:
    out = ["## 원천징수·부가세 계산", "", "| 구분 | 방향 | 지급액(공급가액) | 소득세 | 지방소득세/부가세 | 실수령액(합계) |",
           "|---|---|---:|---:|---:|---:|"]
    for env in items:
        r = env["result"]
        if r["income_type"] == "vat":
            out.append(f"| {r['income_type_label']} | {r['direction']} | {won(r['supply_amount'])} | - | "
                       f"{won(r['vat_amount'])} | {won(r['total_amount'])} |")
        else:
            out.append(f"| {r['income_type_label']} | {r['direction']} | {won(r['gross_amount'])} | {won(r['income_tax'])} | "
                       f"{won(r['local_income_tax'])} | {won(r['net_amount'])} |")
    out.append("")
    for env in items:
        out.append(f"- {env['result']['explanation']}")
    out.append("")
    return out


def _audit_md(env: dict) -> list[str]:
    s = env["result"]["summary"]
    out = ["## 경비 감사 결과", "",
           f"- 총 {s['item_count']}건 / {won(s['total_amount'])} 중 **{s['flagged_item_count']}건 "
           f"{won(s['flagged_amount'])} 지적**, 그중 중요 지적 {s['material_item_count']}건 "
           f"{won(s['material_amount'])}({s['material_amount_share_pct']}%)",
           f"- 감사 위험 점수 **{s['risk_score']}/100 ({s['risk_rating']})** — {s['score_formula']}", "",
           "| ID | 일자 | 가맹점 | 금액 | 점수 | 지적 사항 |", "|---|---|---|---:|---:|---|"]
    for i in env["result"]["items"]:
        if not i["flags"]:
            continue
        labels = ", ".join(f["label"] for f in i["flags"])
        out.append(f"| {i['id']} | {i['date']} {i['time'] or ''} | {i['merchant']} | {won(i['amount'])} | "
                   f"{i['risk_score']} | {labels} |")
    out.append("")
    return out


def _transfers_md(env: dict) -> list[str]:
    r = env["result"]
    s = r["summary"]
    out = ["## 공동 경비 정산", "",
           f"- 총 지출 {won(s['total_spent'])}, 참여자 {s['participant_count']}명 → **이체 {s['transfer_count']}회**"
           f"{' (최소 횟수 보장)' if s['optimal'] else ''} — 지출별로 따로 보내면 {s['naive_per_expense_transfer_count']}회",
           f"- 1원 단수 보정 {s['rounding_won_total']}원 (아래 지출별 명시), 합계 0원 검증 완료", "",
           "| 참여자 | 낸 돈 | 부담할 돈 | 차액 |", "|---|---:|---:|---:|"]
    for p in r["participants"]:
        out.append(f"| {p['name']} | {won(p['paid'])} | {won(p['owed'])} | {signed(p['net'])} |")
    out.append("")
    for e in r["expenses"]:
        if e["rounding_adjustments"]:
            who = ", ".join(a["participant"] for a in e["rounding_adjustments"])
            out.append(f"- 단수 보정: '{e['description']}' {won(e['amount'])} → {who}에게 1원씩 추가 배분")
    out.append("")
    return out


def _reconcile_md(env: dict) -> list[str]:
    r = env["result"]
    s = r["summary"]
    out = ["## 계약 대사(Reconciliation)", "",
           f"- 계약 {s['contract_count']}건 {won(s['contract_amount'])}, 지급 {s['payment_count']}건",
           f"- 미정산 잔액 **{won(s['outstanding_amount'])}**, 과지급 **{won(s['overpaid_amount'])}**, "
           f"세액 차이 합계 **{won(s['tax_difference_amount'])}**", "",
           "| 계약 | 상대방 | 계약금액 | 정산 기준액 | 잔액 | 판정 |", "|---|---|---:|---:|---:|---|"]
    for c in r["contracts"]:
        verdict = "정상" if c["status"] == "settled" else ", ".join(STATUS_KO[k] for k in c["issue_codes"])
        out.append(f"| {c['contract_id']} | {c['counterparty']} | {won(c['contract_amount'])} | "
                   f"{won(c['settled_base_amount'])} | {signed(c['balance'])} | {verdict} |")
    out.append("")
    for c in r["contracts"]:
        for i in c["issues"]:
            out.append(f"- [{c['contract_id']}] {i['detail']}")
    for u in r["unmatched_payments"]:
        out.append(f"- [{u['payment_id']}] {u['issue']} ({u['contract_id']}, {won(u['paid_amount'])})")
    out.append("")
    return out


def _evidence_request(audit: dict | None, reconcile: dict | None, title: str, contact: str | None) -> str:
    lines = [f"# [증빙 보완 요청] {title}", "", "안녕하세요. 정산 검토 중 아래 항목의 보완이 필요하여 요청드립니다.", ""]
    n = 0
    if audit:
        items = {i["id"]: i for i in audit["result"]["items"]}
        for ck in audit["result"]["checklist"]:
            n += 1
            lines.append(f"{n}. **{ck['label']}** — 대상: " + ", ".join(
                f"{i}({items[i]['merchant']}, {won(items[i]['amount'])})" for i in ck["item_ids"]))
            lines.append(f"   - 요청: {ck['action']}")
    if reconcile:
        for c in reconcile["result"]["contracts"]:
            for i in c["issues"]:
                if i["code"] == "tax_rate_mismatch":
                    n += 1
                    lines.append(f"{n}. **세율 오적용** — {c['contract_id']}({c['counterparty']}) {i['detail']}")
                    lines.append("   - 요청: 원천징수 세액을 정정하여 수정 지급명세서를 제출하고, 차액을 추가 징수·환급 처리해 주세요.")
    if n == 0:
        lines.append("보완이 필요한 항목이 없습니다.")
    lines += ["", f"회신 기한 내 자료를 보내주시면 정산을 마감하겠습니다.{(' 문의: ' + contact) if contact else ''}", ""]
    return "\n".join(lines)


def _transfer_notice(transfers: dict | None, reconcile: dict | None, accounts: dict[str, str], title: str) -> str:
    lines = [f"# [송금 안내] {title}", ""]
    n = 0
    if transfers:
        for t in transfers["result"]["transfers"]:
            n += 1
            acct = accounts.get(t["to"])
            lines.append(f"{n}. **{t['from']} → {t['to']}** {won(t['amount'])}" + (f" (입금 계좌: {acct})" if acct else ""))
    if reconcile:
        for c in reconcile["result"]["contracts"]:
            bal, who = c["balance"], c["counterparty"]
            acct = accounts.get(who)
            acct_txt = f" (입금 계좌: {acct})" if acct else ""
            if bal > 0:
                n += 1
                if c["income_type"] in ("business", "other"):
                    b = withhold(bal, c["income_type"])
                    lines.append(f"{n}. **잔금 지급: {who}** 계약 {c['contract_id']} 세전 잔액 {won(bal)} − 원천징수 "
                                 f"{won(b.total_tax)} = **송금액 {won(b.net)}**{acct_txt}")
                elif c["income_type"] == "vat":
                    v = vat_forward(bal)
                    lines.append(f"{n}. **잔금 지급: {who}** 계약 {c['contract_id']} 공급가액 잔액 {won(bal)} + 부가세 "
                                 f"{won(v['vat_amount'])} = **송금액 {won(v['total_amount'])}**{acct_txt}")
                else:
                    lines.append(f"{n}. **잔금 지급: {who}** 계약 {c['contract_id']} **송금액 {won(bal)}**{acct_txt}")
            elif bal < 0:
                n += 1
                lines.append(f"{n}. **과지급 회수: {who}** 계약 {c['contract_id']} 계약 기준액 {won(-bal)} 초과 정산 → 반환 요청")
    if n == 0:
        lines.append("송금할 내역이 없습니다.")
    lines += ["", "※ 계좌번호·주민등록번호 등 개인정보는 자동 마스킹되었습니다. 실제 송금 전 은행 앱에서 예금주를 확인하세요.", ""]
    return "\n".join(lines)


def build(title: str, period: str | None, organization: str | None, prepared_by: str | None,
          withholding: list[dict], audit: dict | None, transfers: dict | None, reconcile: dict | None,
          payee_accounts: dict[str, str], contact: str | None) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    integrity = [x for x in (
        *[_integrity(f"withholding[{i}]", w) for i, w in enumerate(withholding)],
        _integrity("audit", audit), _integrity("transfers", transfers), _integrity("reconcile", reconcile),
    ) if x]
    for x in integrity:
        if x["status"] != "verified":
            warnings.append(f"{x['source']}: {x['detail']}")
    if not integrity:
        raise ValueError("최소 1개 이상의 도구 결과(withholding/audit/transfers/reconcile)가 필요합니다")

    head = [f"# 정산 요약서 — {title}", ""]
    meta = [f"- 기간: {period}" if period else None, f"- 조직: {organization}" if organization else None,
            f"- 작성: {prepared_by}" if prepared_by else None,
            "- 무결성: " + ", ".join(f"{x['source']} {'✅' if x['status'] == 'verified' else '⚠️ ' + x['status']}" for x in integrity)]
    head += [m for m in meta if m] + [""]
    body: list[str] = []
    if withholding:
        body += _withholding_md(withholding)
    if audit:
        body += _audit_md(audit)
    if transfers:
        body += _transfers_md(transfers)
    if reconcile:
        body += _reconcile_md(reconcile)
    body += ["---", "SettleMate MCP · 결정론적 계산(같은 입력 = 같은 결과) · 외부 전송 0건 · 개인정보 자동 마스킹", ""]
    summary_md = "\n".join(head + body)
    evidence_md = _evidence_request(audit, reconcile, title, contact) if (audit or reconcile) else None
    notice_md = _transfer_notice(transfers, reconcile, payee_accounts, title) if (transfers or reconcile) else None
    result = {
        "settlement_summary_md": summary_md,
        "evidence_request_md": evidence_md,
        "transfer_notice_md": notice_md,
        "integrity": integrity,
    }
    return result, warnings
