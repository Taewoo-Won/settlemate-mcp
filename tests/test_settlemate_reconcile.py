import pytest
from scenarios import S3_CONTRACTS, S3_PAYMENTS

from settlemate.reconcile import reconcile


def _row(r, cid):
    return next(c for c in r["contracts"] if c["contract_id"] == cid)


def test_scenario_three_reconciliation():
    r, w = reconcile(S3_CONTRACTS, S3_PAYMENTS)
    assert _row(r, "C-01")["status"] == "settled" and _row(r, "C-01")["balance"] == 0
    c2 = _row(r, "C-02")
    assert c2["issue_codes"] == ["tax_rate_mismatch"]
    assert c2["payments"][0]["expected_tax_amount"] == 88_000 and c2["payments"][0]["tax_difference"] == -55_000
    assert "3.3%(사업소득)" in c2["payments"][0]["applied_rate_guess"]
    assert _row(r, "C-03")["issue_codes"] == ["outstanding"] and _row(r, "C-03")["balance"] == 2_000_000
    assert _row(r, "C-04")["issue_codes"] == ["overpaid"] and _row(r, "C-04")["balance"] == -800_000
    s = r["summary"]
    assert (s["outstanding_amount"], s["overpaid_amount"], s["tax_difference_amount"], s["unmatched_payment_count"]) == (
        2_000_000, 800_000, 55_000, 1)
    assert s["clean"] is False and w


def test_no_payment_and_none_income_type():
    r, _ = reconcile([{"contract_id": "K", "counterparty": "x", "contract_amount": 500, "income_type": "none"}], [])
    assert _row(r, "K")["issue_codes"] == ["no_payment", "outstanding"]


def test_clean_batch():
    r, w = reconcile([{"contract_id": "K", "counterparty": "x", "contract_amount": 1_000_000, "income_type": "other"}],
                     [{"payment_id": "p", "contract_id": "K", "paid_amount": 912_000, "tax_amount": 88_000}])
    assert r["summary"]["clean"] is True and w == []


def test_vat_wrong_rate_detected():
    r, _ = reconcile([{"contract_id": "V", "counterparty": "x", "contract_amount": 1_000_000, "income_type": "vat"}],
                     [{"payment_id": "p", "contract_id": "V", "paid_amount": 1_050_000, "tax_amount": 50_000}])
    assert "tax_rate_mismatch" in _row(r, "V")["issue_codes"]


def test_duplicate_contract_ids_rejected():
    c = {"contract_id": "K", "counterparty": "x", "contract_amount": 1}
    with pytest.raises(ValueError):
        reconcile([c, c], [])
