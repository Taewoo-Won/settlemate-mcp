import itertools
import random

import pytest

from settlemate.transfers import EXACT_LIMIT, allocate, settle


def test_one_won_remainder_largest_remainder_and_order_tiebreak():
    shares, adj = allocate(100_000, [("A", 1), ("B", 1), ("C", 1)])
    assert shares == {"A": 33_334, "B": 33_333, "C": 33_333} and adj == [{"participant": "A", "won": 1}]
    shares, adj = allocate(10, [("A", 1), ("B", 2)])  # 3.33 / 6.67 → B has the larger remainder
    assert shares == {"A": 3, "B": 7} and adj == [{"participant": "B", "won": 1}]
    assert sum(allocate(7, [("A", 1)] * 1 + [("B", 1), ("C", 1), ("D", 1)])[0].values()) == 7


def test_scenario_two_settlement():
    from scenarios import SCENARIO_2
    args = SCENARIO_2["steps"][1][1]
    r, w = settle(args["participants"], args["expenses"])
    assert w == []
    net = {p["name"]: p["net"] for p in r["participants"]}
    assert net == {"민지": 59_766, "준호": 139_100, "서연": -56_900, "도윤": -44_233, "하은": -97_733}
    assert sum(net.values()) == 0
    assert r["summary"]["transfer_count"] == 4 and r["summary"]["optimal"] is True
    assert r["summary"]["naive_per_expense_transfer_count"] == 16
    assert r["expenses"][3]["rounding_adjustments"] == [{"participant": "민지", "won": 1}]


def test_weights_fixed_and_subset():
    r, _ = settle(["A", "B", "C"], [
        {"payer": "A", "amount": 90_000, "weights": {"A": 1, "B": 2}},
        {"payer": "B", "amount": 10_000, "fixed_shares": {"A": 2_500, "C": 7_500}},
        {"payer": "C", "amount": 1, "shared_by": ["A", "B"]},
    ])
    owed = {p["name"]: p["owed"] for p in r["participants"]}
    assert owed == {"A": 30_000 + 2_500 + 1, "B": 60_000, "C": 7_500}


@pytest.mark.parametrize("bad", [
    {"payer": "Z", "amount": 1},
    {"payer": "A", "amount": 10, "fixed_shares": {"A": 3, "B": 3}},
    {"payer": "A", "amount": 10, "weights": {"Q": 1}},
    {"payer": "A", "amount": 10, "shared_by": ["Q"]},
])
def test_validation_errors(bad):
    with pytest.raises(ValueError):
        settle(["A", "B"], [bad])


def _brute_min(bal):
    """Reference: n - max number of disjoint zero-sum groups, by exhaustive partition search."""
    idx = [i for i, b in enumerate(bal) if b]
    best = 0

    def rec(rem, groups):
        nonlocal best
        if not rem:
            best = max(best, groups)
            return
        first, rest = rem[0], rem[1:]
        for k in range(len(rest) + 1):
            for combo in itertools.combinations(rest, k):
                if bal[first] + sum(bal[c] for c in combo) == 0:
                    rec([r for r in rest if r not in combo], groups + 1)
    rec(idx, 0)
    return len(idx) - best


def test_exact_minimum_matches_bruteforce_on_random_cases():
    rng = random.Random(20261212)
    for _ in range(60):
        n = rng.randint(2, 7)
        names = [f"P{i}" for i in range(n)]
        exps = [{"payer": rng.choice(names), "amount": rng.choice([3_000, 6_000, 9_000, 12_000, 10_001])}
                for _ in range(rng.randint(1, 6))]
        r, _ = settle(names, exps)
        bal = [p["net"] for p in r["participants"]]
        assert r["summary"]["transfer_count"] == _brute_min(bal)


def test_zero_sum_groups_are_exploited():
    # A↔B and C↔D are independent pairs: optimum is 2 transfers, not 3
    r, _ = settle(["A", "B", "C", "D"], [
        {"payer": "A", "amount": 10_000, "shared_by": ["A", "B"]},
        {"payer": "C", "amount": 30_000, "shared_by": ["C", "D"]},
    ])
    assert r["summary"]["transfer_count"] == 2


def test_greedy_fallback_above_exact_limit():
    names = [f"P{i:02d}" for i in range(EXACT_LIMIT + 4)]
    r, w = settle(names, [{"payer": n, "amount": 1_000 * (i + 1)} for i, n in enumerate(names)])
    assert r["summary"]["optimal"] is False and w
    assert r["summary"]["transfer_count"] <= len(names) - 1


def test_deterministic_repeat():
    args = (["가", "나", "다"], [{"payer": "가", "amount": 100}, {"payer": "나", "amount": 50}])
    assert settle(*args) == settle(*args)
