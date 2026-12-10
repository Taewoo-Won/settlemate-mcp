from scenarios import S2_EXPENSES

from settlemate.ledger_audit import audit


def _flags(result, item_id):
    return {f["code"] for i in result["items"] if i["id"] == item_id for f in i["flags"]}


def test_scenario_ledger_flags():
    r, w = audit(S2_EXPENSES)
    assert w == []
    assert _flags(r, "E-01") == {"weekend_or_holiday"}
    assert _flags(r, "E-02") == {"duplicate_payment", "weekend_or_holiday"}
    assert _flags(r, "E-03") == {"missing_qualified_proof", "non_deductible_merchant", "late_night", "weekend_or_holiday"}
    assert _flags(r, "E-04") == set()  # 28,500원 simple receipt: under the 30,000 threshold
    assert _flags(r, "E-05") == {"missing_qualified_proof"}
    assert _flags(r, "E-06") == {"over_item_limit"}
    s = r["summary"]
    assert (s["material_item_count"], s["material_amount"], s["risk_score"]) == (4, 897_000, 73)
    assert s["risk_rating"] == "높음"
    assert {c["code"] for c in r["checklist"]} == set(s["flag_counts"]) - {k for k, v in s["flag_counts"].items() if v == 0}


def _item(i, **kw):
    base = {"id": f"X{i}", "date": "2026-12-09", "time": "12:00", "merchant": "가게", "amount": 10_000, "proof_type": "card_receipt"}
    base.update(kw)
    return base


def test_proof_threshold_is_strictly_over_30000():
    r, _ = audit([_item(1, amount=30_000, proof_type="none"), _item(2, amount=30_001, proof_type="simple_receipt", merchant="B")])
    assert _flags(r, "X1") == set() and _flags(r, "X2") == {"missing_qualified_proof"}


def test_duplicate_window_and_merchant_normalisation():
    items = [_item(1, time="12:00"), _item(2, time="12:59", merchant=" 가 게 "), _item(3, time="14:30")]
    r, _ = audit(items, duplicate_window_minutes=60)
    assert "duplicate_payment" in _flags(r, "X2") and "duplicate_payment" not in _flags(r, "X3")


def test_duplicate_same_day_without_time():
    r, _ = audit([_item(1, time=None), _item(2, time=None)])
    assert "duplicate_payment" in _flags(r, "X2")


def test_night_boundaries_and_holiday():
    r, _ = audit([_item(1, time="22:59", merchant="a"), _item(2, time="23:00", merchant="b"),
                  _item(3, time="05:59", merchant="c"), _item(4, time="06:00", merchant="d")], holidays=["2026-12-09"])
    assert ["late_night" in _flags(r, f"X{i}") for i in range(1, 5)] == [False, True, True, False]
    assert all("weekend_or_holiday" in _flags(r, f"X{i}") for i in range(1, 5))


def test_non_deductible_by_category_and_clean_ledger():
    r, _ = audit([_item(1, merchant="강남 라운지", merchant_category="유흥주점")])
    assert "non_deductible_merchant" in _flags(r, "X1")
    clean, _ = audit([_item(1)])
    assert clean["summary"]["risk_score"] == 0 and clean["summary"]["risk_rating"] == "낮음" and clean["checklist"] == []


def test_duplicate_ids_warn():
    _, w = audit([_item(1, merchant="a"), _item(1, merchant="b")])
    assert w
