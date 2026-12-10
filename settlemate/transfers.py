"""Multi-party settlement with exact won allocation and minimum number of transfers.

Allocation: each expense is split by integer weights (equal by default, or a subset, or fixed
amounts). floor(amount × w / W) per person, then the leftover won go one at a time to the
largest fractional remainders; ties go to the earlier participant in the input order.
Every leftover won is reported in `rounding_adjustments`, so Σ shares == amount exactly.

Minimum transfers: with n non-zero balances the optimum is n − (max number of disjoint
zero-sum groups). Computed exactly by bitmask DP for up to EXACT_LIMIT people (default 14),
then each group is settled greedily (k−1 transfers per group of k). Above the limit a
greedy largest-creditor↔largest-debtor match is used and `optimal` is reported false.
"""
from __future__ import annotations

EXACT_LIMIT = 14


def allocate(amount: int, weights: list[tuple[str, int]]) -> tuple[dict[str, int], list[dict]]:
    total_w = sum(w for _, w in weights)
    if total_w <= 0:
        raise ValueError("weights must sum to a positive number")
    shares, rems = {}, []
    for order, (name, w) in enumerate(weights):
        q, r = divmod(amount * w, total_w)
        shares[name] = q
        rems.append((-r, order, name))
    leftover = amount - sum(shares.values())
    rems.sort()
    adjustments = []
    for k in range(leftover):
        _, _, name = rems[k]
        shares[name] += 1
        adjustments.append({"participant": name, "won": 1})
    return shares, adjustments


def _min_groups(balances: list[int]) -> list[list[int]]:
    """Partition indices of non-zero balances into the max number of zero-sum groups."""
    n = len(balances)
    full = (1 << n) - 1
    sums = [0] * (1 << n)
    for m in range(1, 1 << n):
        low = (m & -m).bit_length() - 1
        sums[m] = sums[m & (m - 1)] + balances[low]
    dp = [0] * (1 << n)
    for m in range(1, 1 << n):
        best = 0
        mm = m
        while mm:
            low = mm & -mm
            v = dp[m ^ low]
            if v > best:
                best = v
            mm ^= low
        dp[m] = best + (1 if sums[m] == 0 else 0)
    # reconstruct removal order (deterministic: lowest index first)
    order, m = [], full
    while m:
        target = dp[m] - (1 if sums[m] == 0 else 0)
        for i in range(n):
            bit = 1 << i
            if m & bit and dp[m ^ bit] == target:
                order.append(i)
                m ^= bit
                break
    order.reverse()  # build-up order: prefix sums hit 0 exactly at group ends
    groups, cur, acc = [], [], 0
    for i in order:
        cur.append(i)
        acc += balances[i]
        if acc == 0:
            groups.append(sorted(cur))
            cur = []
    if cur:  # pragma: no cover - balances always sum to zero
        groups.append(sorted(cur))
    return groups


def _greedy(names: list[str], bal: list[int]) -> list[dict]:
    bal = list(bal)
    transfers = []
    while True:
        cred = [i for i in range(len(bal)) if bal[i] > 0]
        debt = [i for i in range(len(bal)) if bal[i] < 0]
        if not cred:
            break
        c = max(cred, key=lambda i: (bal[i], -i))
        d = max(debt, key=lambda i: (-bal[i], -i))
        amt = min(bal[c], -bal[d])
        transfers.append({"from": names[d], "to": names[c], "amount": amt})
        bal[c] -= amt
        bal[d] += amt
    return transfers


def settle(participants: list[str], expenses: list[dict]) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    if len(set(participants)) != len(participants):
        raise ValueError("participants must be unique")
    pset = set(participants)
    paid = {p: 0 for p in participants}
    owed = {p: 0 for p in participants}
    expense_rows = []
    for idx, e in enumerate(expenses):
        label = e.get("description") or f"지출 {idx + 1}"
        payer, amount = e["payer"], e["amount"]
        if payer not in pset:
            raise ValueError(f"'{label}': payer '{payer}' is not a participant")
        fixed = e.get("fixed_shares")
        weights = e.get("weights")
        shared_by = e.get("shared_by")
        if fixed:
            unknown = set(fixed) - pset
            if unknown:
                raise ValueError(f"'{label}': unknown participants in fixed_shares: {sorted(unknown)}")
            if sum(fixed.values()) != amount:
                raise ValueError(f"'{label}': fixed_shares sum {sum(fixed.values())} != amount {amount}")
            shares = {p: fixed[p] for p in participants if p in fixed}
            adjustments, method = [], "fixed"
        else:
            if weights:
                unknown = set(weights) - pset
                if unknown:
                    raise ValueError(f"'{label}': unknown participants in weights: {sorted(unknown)}")
                wl = [(p, weights[p]) for p in participants if p in weights and weights[p] > 0]
                method = "weighted"
            else:
                members = shared_by or participants
                unknown = set(members) - pset
                if unknown:
                    raise ValueError(f"'{label}': unknown participants in shared_by: {sorted(unknown)}")
                wl = [(p, 1) for p in participants if p in set(members)]
                method = "equal" if not shared_by else "equal_subset"
            shares, adjustments = allocate(amount, wl)
        paid[payer] += amount
        for p, s in shares.items():
            owed[p] += s
        expense_rows.append({
            "description": label, "payer": payer, "amount": amount, "split_method": method,
            "shares": shares, "rounding_adjustments": adjustments,
        })

    balances = {p: paid[p] - owed[p] for p in participants}
    assert sum(balances.values()) == 0
    nz = [p for p in participants if balances[p] != 0]
    if len(nz) <= EXACT_LIMIT:
        groups = _min_groups([balances[p] for p in nz]) if nz else []
        transfers = []
        for g in groups:
            names = [nz[i] for i in g]
            transfers.extend(_greedy(names, [balances[n] for n in names]))
        algorithm, optimal = "exact_zero_sum_partition_dp", True
    else:
        transfers = _greedy(nz, [balances[p] for p in nz])
        algorithm, optimal = "greedy_largest_first", False
        warnings.append(f"비정산 인원 {len(nz)}명 > {EXACT_LIMIT}명: 탐욕 매칭으로 계산(최적 보장 없음, 최대 n−1회).")

    # verify: applying transfers zeroes every balance
    check = dict(balances)
    for t in transfers:
        check[t["from"]] += t["amount"]
        check[t["to"]] -= t["amount"]
    assert all(v == 0 for v in check.values())

    total = sum(e["amount"] for e in expenses)
    # what it costs without netting: everyone repays each payer separately for each expense
    naive = sum(1 for r in expense_rows for p, s in r["shares"].items() if p != r["payer"] and s > 0)
    result = {
        "summary": {
            "participant_count": len(participants),
            "expense_count": len(expenses),
            "total_spent": total,
            "transfer_count": len(transfers),
            "naive_per_expense_transfer_count": naive,
            "algorithm": algorithm,
            "optimal": optimal,
            "rounding_won_total": sum(len(r["rounding_adjustments"]) for r in expense_rows),
            "zero_sum_verified": True,
        },
        "participants": [
            {"name": p, "paid": paid[p], "owed": owed[p], "net": balances[p],
             "position": "받을 돈" if balances[p] > 0 else ("보낼 돈" if balances[p] < 0 else "정산 완료")}
            for p in participants
        ],
        "transfers": transfers,
        "expenses": expense_rows,
    }
    return result, warnings
