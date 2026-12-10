import pytest

from settlemate.withholding import calculate, solve_gross_for_net, vat_forward, vat_reverse, withhold


def test_business_3_3_percent():
    r, w = calculate("business", "gross_to_net", 3_000_000)
    assert (r["income_tax"], r["local_income_tax"], r["net_amount"]) == (90_000, 9_000, 2_901_000)
    assert w == []


def test_business_ten_won_truncation_per_tax_item():
    # 1,234,567 × 3% = 37,037.01 → 37,030 ; ×10% = 3,703 → 3,700
    r, _ = calculate("business", "gross_to_net", 1_234_567)
    assert (r["income_tax"], r["local_income_tax"], r["net_amount"]) == (37_030, 3_700, 1_193_837)
    r1, _ = calculate("business", "gross_to_net", 1_234_567, truncation_unit=1)
    assert (r1["income_tax"], r1["local_income_tax"]) == (37_037, 3_703)


def test_other_income_8_8_percent():
    r, _ = calculate("other", "gross_to_net", 1_000_000)
    assert r["necessary_expense"] == 600_000 and r["taxable_income"] == 400_000
    assert (r["income_tax"], r["local_income_tax"], r["net_amount"]) == (80_000, 8_000, 912_000)
    assert r["minimum_threshold_applied"] is False


@pytest.mark.parametrize("gross,exempt", [(0, True), (120_000, True), (125_000, True), (125_001, False), (125_005, False)])
def test_other_income_minimum_taxable_threshold_boundary(gross, exempt):
    r, _ = calculate("other", "gross_to_net", gross)
    assert r["minimum_threshold_applied"] is exempt
    assert (r["total_withholding"] == 0) is exempt
    assert r["taxable_income"] <= 50_000 if exempt else r["taxable_income"] > 50_000


def test_other_income_just_above_threshold_exact_values():
    r, _ = calculate("other", "gross_to_net", 125_001)
    # 필요경비 floor(75,000.6)=75,000 → 소득금액 50,001 → 10,000.2 → 10,000 ; 1,000
    assert (r["taxable_income"], r["income_tax"], r["local_income_tax"], r["net_amount"]) == (50_001, 10_000, 1_000, 114_001)


def test_custom_expense_rate_warns():
    r, w = calculate("other", "gross_to_net", 1_000_000, necessary_expense_rate_pct=0)
    assert r["income_tax"] == 200_000 and r["local_income_tax"] == 20_000
    assert w and "필요경비율 0%" in w[0]


def test_net_to_gross_business_exact():
    r, w = calculate("business", "net_to_gross", 1_000_000)
    assert r["gross_amount"] == 1_034_120 and r["net_amount"] == 1_000_000 and r["exact_match"] and w == []


@pytest.mark.parametrize("itype", ["business", "other"])
@pytest.mark.parametrize("net", [0, 1, 9, 99_999, 114_001, 125_000, 500_000, 1_000_000, 2_000_000, 7_777_777, 123_456_789])
def test_net_to_gross_roundtrip_and_minimality(itype, net):
    gross, exact = solve_gross_for_net(net, itype)
    got = withhold(gross, itype).net
    if exact:
        assert got == net
        # minimal: no smaller gross in the neighbourhood gives the same net
        assert all(withhold(g, itype).net != net for g in range(max(0, gross - 60), gross))
    else:
        assert got > net
        assert all(withhold(g, itype).net != net for g in range(max(0, gross - 60), gross + 60))


@pytest.mark.parametrize("itype", ["business", "other"])
@pytest.mark.parametrize("unit", [1, 10])
def test_every_net_is_reachable_exactly(itype, unit):
    # net(g) rises by at most 1 won per won of gross, so no net value is skipped
    for n in list(range(1_000_000, 1_000_120)) + list(range(113_990, 125_010)):
        assert solve_gross_for_net(n, itype, unit)[1], n


def test_vat_forward_and_reverse():
    assert vat_forward(1_234_567) == {"supply_amount": 1_234_567, "vat_amount": 123_456, "total_amount": 1_358_023}
    r = vat_reverse(3_300_000)
    assert (r["supply_amount"], r["vat_amount"], r["forward_check_consistent"]) == (3_000_000, 300_000, True)
    assert vat_reverse(21)["forward_check_consistent"] is False
    _, w = calculate("vat", "net_to_gross", 21)
    assert w


def test_no_float_in_outputs():
    def walk(o):
        if isinstance(o, float):
            raise AssertionError("float leaked into output")
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        if isinstance(o, list):
            for v in o:
                walk(v)
    for itype in ("business", "other", "vat"):
        for d in ("gross_to_net", "net_to_gross"):
            walk(calculate(itype, d, 987_654)[0])
