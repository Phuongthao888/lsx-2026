"""Quy đổi vote ra tiền (giá trị ước tính) và máy tính chi phí."""
import math
from functools import reduce

import pandas as pd

DP_LIMIT_UNITS = 100_000


def normalize_packages(pkgs):
    out = []
    for p in pkgs or []:
        try:
            votes, price = int(p.get("votes") or 0), float(p.get("price") or 0)
        except (TypeError, ValueError):
            continue
        if votes > 0 and price > 0:
            out.append({"name": str(p.get("name") or f"{votes} vote"), "votes": votes, "price": price})
    return out


def per_vote_range(pkgs):
    pkgs = normalize_packages(pkgs)
    if not pkgs:
        return None
    rates = [p["price"] / p["votes"] for p in pkgs]
    return min(rates), max(rates)


def estimate_vnd(votes, pkgs):
    """(thấp, cao): thấp = theo gói rẻ nhất/vote, cao = theo gói đắt nhất/vote.
    Chỉ là giá trị ƯỚC TÍNH: có vote miễn phí và không biết ai mua gói nào."""
    r = per_vote_range(pkgs)
    if r is None or votes is None or pd.isna(votes):
        return None
    return votes * r[0], votes * r[1]


def cheapest_combo(pkgs, need):
    """Tổ hợp gói rẻ nhất để có >= `need` vote. Trả về dict hoặc None nếu chưa có gói."""
    pkgs = normalize_packages(pkgs)
    if not pkgs:
        return None
    need = int(math.ceil(need))
    if need <= 0:
        return {"cost": 0.0, "votes": 0, "items": {}}
    g = reduce(math.gcd, [p["votes"] for p in pkgs])
    sizes = [p["votes"] // g for p in pkgs]
    units = -(-need // g)
    best = min(range(len(pkgs)), key=lambda i: pkgs[i]["price"] / pkgs[i]["votes"])
    # Số lượng lớn: phần lớn dùng gói có giá/vote rẻ nhất, phần còn lại giải chính xác bằng DP
    k_best = 0
    if units > DP_LIMIT_UNITS:
        k_best = -(-(units - DP_LIMIT_UNITS) // sizes[best])
    target = max(units - k_best * sizes[best], 0)
    top = target + max(sizes)
    INF = float("inf")
    cost = [INF] * (top + 1)
    pick = [-1] * (top + 1)
    cost[0] = 0.0
    for t in range(1, top + 1):
        for i, s in enumerate(sizes):
            if s <= t and cost[t - s] + pkgs[i]["price"] < cost[t]:
                cost[t] = cost[t - s] + pkgs[i]["price"]
                pick[t] = i
    t_best = min(range(target, top + 1), key=lambda t: cost[t])
    counts = [0] * len(pkgs)
    counts[best] += k_best
    t = t_best
    while t > 0:
        counts[pick[t]] += 1
        t -= sizes[pick[t]]
    items = {pkgs[i]["name"]: c for i, c in enumerate(counts) if c}
    total_votes = sum(pkgs[i]["votes"] * c for i, c in enumerate(counts))
    total_cost = sum(pkgs[i]["price"] * c for i, c in enumerate(counts))
    return {"cost": total_cost, "votes": total_votes, "items": items}


def plan_target(lb, me_id, mode, rival_id=None, top_n=10, hours_left=0.0,
                include_own_growth=False, margin_pct=0.0):
    """Tính số vote cần mua thêm.

    lb: bảng xếp hạng (cột candidate_id, name, votes, rate_h)
    mode: 'pass' (vượt rival_id) hoặc 'top' (vào/giữ Top N)
    Dự báo đến hạn: số vote hiện tại + tốc độ tăng (vote/giờ) x số giờ còn lại.
    """
    lb = lb.copy()
    lb["rate_h"] = lb["rate_h"].fillna(0).clip(lower=0)
    lb["proj"] = lb["votes"] + lb["rate_h"] * max(hours_left, 0)
    me = lb[lb["candidate_id"] == me_id].iloc[0]
    others = lb[lb["candidate_id"] != me_id]
    if mode == "pass":
        r = others[others["candidate_id"] == rival_id].iloc[0]
        target_now, target_final, target_name, target_rate = r["votes"], r["proj"], r["name"], r["rate_h"]
    else:
        if len(others) < top_n:
            target_now = target_final = 0
            target_name, target_rate = "(không đủ đối thủ)", 0
        else:
            by_now = others.sort_values("votes", ascending=False).iloc[top_n - 1]
            by_proj = others.sort_values("proj", ascending=False).iloc[top_n - 1]
            target_now = by_now["votes"]
            target_final, target_name, target_rate = by_proj["proj"], by_proj["name"], by_proj["rate_h"]
    my_final = me["votes"] + (me["rate_h"] * max(hours_left, 0) if include_own_growth else 0)
    need_now = max(0, int(target_now - me["votes"] + 1))
    need_deadline = max(0, int(math.floor(target_final - my_final)) + 1)
    need_safe = int(math.ceil(need_deadline * (1 + margin_pct / 100)))
    return {
        "me_name": me["name"], "me_votes": int(me["votes"]), "me_rate": float(me["rate_h"]),
        "target_name": target_name, "target_now": int(target_now), "target_final": float(target_final),
        "target_rate": float(target_rate), "my_final": float(my_final),
        "need_now": need_now, "need_deadline": need_deadline, "need_safe": need_safe,
    }
