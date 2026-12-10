import copy

from settlemate.envelope import digest_of, envelope
from settlemate.ledger_audit import audit
from settlemate.package import build
from settlemate.pii import mask_text
from settlemate.reconcile import reconcile
from settlemate.transfers import settle
from settlemate.withholding import calculate
from scenarios import S2_EXPENSES, S3_CONTRACTS, S3_PAYMENTS


def test_masks_rrn_account_card_phone_email():
    src = ("주민 900101-1234567 / 9001012234567, 계좌 신한 110-123-456789, 기업 123-456789-01-012, 1002123456789, "
           "카드 1234-5678-9012-3456, 폰 010-9876-5432, 메일 hong.gd@example.com")
    out, n = mask_text(src)
    for leaked in ("1234567", "2234567", "123-456789", "456789-01", "1002123456789", "5678-9012", "9876", "hong.gd"):
        assert leaked not in out, leaked
    assert "900101-1******" in out and "110-***-****89" in out and "010-****-5432" in out and "h***@example.com" in out
    assert n == 8


def test_keeps_business_number_dates_amounts_and_ids():
    src = "사업자 123-45-67890, 2026-12-12, 1,234,567원, 3300000원, C-2026-001, E-01"
    assert mask_text(src) == (src, 0)


def test_envelope_masks_before_digest_and_counts():
    env = envelope("t", {"memo": "환불 계좌 110-123-456789"})
    assert env["result"]["memo"] == "환불 계좌 110-***-****89"
    assert env["privacy"] == {"pii_masked_spans": 1, "external_calls": 0, "persisted": False}
    assert env["digest"] == digest_of(env["result"])


def test_audit_memo_with_pii_is_masked_in_tool_output():
    items = [dict(S2_EXPENSES[0], memo="민지 주민번호 950505-2123456 계좌 국민 123456-01-234567")]
    env = envelope("audit_expense_ledger", *audit(items))
    memo = env["result"]["items"][0]["memo"]
    assert "2123456" not in memo and "234567" not in memo and env["privacy"]["pii_masked_spans"] == 2


def _envs():
    w = [envelope("calculate_korean_withholding", *calculate("other", "gross_to_net", 1_000_000))]
    a = envelope("audit_expense_ledger", *audit(S2_EXPENSES))
    t = envelope("compute_min_transfers", *settle(["A", "B", "C"], [{"payer": "A", "amount": 100_000}]))
    r = envelope("reconcile_settlement_batch", *reconcile(S3_CONTRACTS, S3_PAYMENTS))
    return w, a, t, r


def test_package_all_sections_and_integrity_verified():
    w, a, t, r = _envs()
    res, warns = build("11월 정산", "2026-11", "팀", "총무", w, a, t, r,
                       {"B": "국민 123456-01-234567", "(주)픽셀랩": "기업은행 123-456789-01-012"}, "010-1234-5678")
    env = envelope("format_settlement_package", res, warns)
    md = env["result"]["settlement_summary_md"]
    for heading in ("원천징수·부가세 계산", "경비 감사 결과", "공동 경비 정산", "계약 대사"):
        assert heading in md
    assert all(x["status"] == "verified" for x in res["integrity"]) and warns == []
    notice = env["result"]["transfer_notice_md"]
    assert "송금액 2,200,000원" in notice and "기업은행 123-******-**-*12" in notice
    assert "**B → A** 33,333원" in notice  # A (payer) absorbed the 1-won remainder: 33,334 + 33,333×2
    assert "부가세 200,000원" in notice
    assert "123456-01-234567" not in str(env) and "010-1234-5678" not in str(env)
    ev = env["result"]["evidence_request_md"]
    assert "적격증빙 누락" in ev and "세율 오적용" in ev


def test_package_detects_altered_numbers():
    w, a, t, r = _envs()
    tampered = copy.deepcopy(r)
    tampered["result"]["summary"]["outstanding_amount"] = 0
    res, warns = build("x", None, None, None, [], None, None, tampered, {}, None)
    assert res["integrity"][0]["status"] == "altered" and warns
    res2, warns2 = build("x", None, None, None, [], None, None, {"result": r["result"]}, {}, None)
    assert res2["integrity"][0]["status"] == "unverified" and warns2
