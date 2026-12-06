#!/usr/bin/env python3
"""Size ASX buy orders to your budget: whole shares, CommSec brokerage, the
$500 first-parcel minimum, a cash buffer and a cap on any one stock.

    python3 size.py                                   # trader/targets.json + trader/config.json + trader/prices.json
    python3 size.py --budget 10000 --write            # write trader/orders.json
    python3 size.py --weights BHP=30,CSL=25,WES=25,CBA=20 --budget 8000

The maths, in order:
  1. The cash buffer comes off the top.
  2. Weights are renormalised to 100 over the codes that are not blocked.
  3. Any code over the cap is pinned at the cap; the excess is shared over
     the rest by weight, until nobody is over.
  4. A new holding whose slice is under the A$500 minimum first parcel is
     dropped and its weight shared out (top-ups of codes you already hold
     only need min_order_aud).
  5. Each slice buys whole shares at a limit price a little above the last
     price (limit_buffer_pct, snapped to an ASX price step), leaving room for
     brokerage, so price + brokerage never exceeds the slice.
  6. Money left by whole-share rounding goes, one share at a time, to the
     code furthest below its target, without breaking the cap.
Orders are proposals in trader/orders.json. Nothing is placed.
"""

import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

DEFAULTS = {"budget": None, "cash_buffer_pct": 10, "max_position_pct": 25, "max_order_aud": 5000,
            "min_order_aud": 500, "limit_buffer_pct": 0.5, "brokerage_warn_pct": 1.0, "blocked": [],
            "expiry": "day"}


class SizeError(Exception):
    pass


def renormalise(weights):
    tot = sum(weights.values())
    if tot <= 0:
        raise SizeError("weights add up to zero")
    return {k: 100.0 * v / tot for k, v in weights.items()}


def apply_cap(weights, cap):
    """Pin anything over `cap` (% of the invested sleeve) and share the excess out."""
    w = dict(weights)
    pinned = set()
    for _ in range(len(w) + 1):
        over = {k for k, v in w.items() if v > cap + 1e-9 and k not in pinned}
        if not over:
            break
        excess = sum(w[k] - cap for k in over)
        for k in over:
            w[k] = cap
            pinned.add(k)
        free = {k: v for k, v in w.items() if k not in pinned}
        ft = sum(free.values())
        if ft <= 0:
            break
        for k, v in free.items():
            w[k] = v + excess * v / ft
    return w, pinned


def buy_qty(slice_aud, px, config):
    """Most whole shares at `px` such that value + brokerage <= slice."""
    if px <= 0:
        return 0, 0.0
    q = int(math.floor(slice_aud / px))
    while q > 0:
        fee = A.brokerage(q * px, config)
        if q * px + fee <= slice_aud + 1e-9:
            return q, fee
        q -= 1
    return 0, 0.0


def size(targets, prices, budget, config, held=None):
    """targets: {code: weight}. prices: {code: last}. held: {code: shares already held}."""
    c = dict(DEFAULTS)
    c.update({k: v for k, v in config.items() if v is not None})
    held = held or {}
    notes = []
    if not budget or budget <= 0:
        raise SizeError("no budget: pass --budget or set it in trader/config.json")
    blocked = {A.code(x) for x in c.get("blocked", [])}
    w = {A.code(k): float(v) for k, v in targets.items() if float(v) > 0}
    for k in list(w):
        if k in blocked:
            notes.append("%s is on your blocked list: left out" % k)
            del w[k]
    missing = [k for k in w if not prices.get(k)]
    for k in missing:
        notes.append("%s has no price in trader/prices.json: left out (run asx-alerts quote)" % k)
        del w[k]
    if not w:
        raise SizeError("nothing left to size")
    buffer_aud = round(budget * c["cash_buffer_pct"] / 100.0, 2)
    invest = budget - buffer_aud
    cap_pct_sleeve = 100.0 * (budget * c["max_position_pct"] / 100.0) / invest  # cap is % of the whole budget
    min_new = max(A.MIN_FIRST_PARCEL, float(c["min_order_aud"]))
    while True:
        wn = renormalise(w)
        wc, pinned = apply_cap(wn, cap_pct_sleeve)
        small = [k for k, v in wc.items() if k not in held and invest * v / 100.0 < min_new - 1e-9]
        small += [k for k, v in wc.items() if k in held and invest * v / 100.0 < float(c["min_order_aud"]) - 1e-9
                  and float(c["min_order_aud"]) > 0]
        if not small or len(small) == len(wc):
            break
        k = min(small, key=lambda x: wc[x])
        notes.append("%s: slice %s is under the %s minimum for a %s: dropped, weight shared out" % (
            k, A.money(invest * wc[k] / 100.0), A.money(min_new if k not in held else c["min_order_aud"]),
            "first purchase" if k not in held else "top-up"))
        del w[k]
    rows = {}
    for k, v in wc.items():
        slice_aud = invest * v / 100.0
        px = A.limit_price(prices[k], "buy", c["limit_buffer_pct"])
        if c.get("max_order_aud") and slice_aud > c["max_order_aud"]:
            notes.append("%s: slice %s is over your max order %s: cut to the max" % (
                k, A.money(slice_aud), A.money(c["max_order_aud"])))
            slice_aud = float(c["max_order_aud"])
        q, fee = buy_qty(slice_aud, px, c)
        rows[k] = {"code": k, "weight": round(v, 2), "slice": round(slice_aud, 2), "last": prices[k],
                   "limit": px, "qty": q, "brokerage": fee, "capped": k in pinned}
    # leftover: one share at a time to whoever is furthest under target, cap and slice-limits respected
    cap_aud = budget * c["max_position_pct"] / 100.0
    spent = lambda: sum(r["qty"] * r["limit"] + r["brokerage"] for r in rows.values())  # noqa: E731
    while True:
        left = invest - spent()
        best = None
        for r in rows.values():
            q = r["qty"] + 1
            fee = A.brokerage(q * r["limit"], c)
            extra = q * r["limit"] + fee - (r["qty"] * r["limit"] + r["brokerage"])
            if extra > left + 1e-9 or q * r["limit"] > cap_aud + 1e-9:
                continue
            if c.get("max_order_aud") and q * r["limit"] > c["max_order_aud"] + 1e-9:
                continue
            gap = r["slice"] - r["qty"] * r["limit"]
            if best is None or gap > best[0]:
                best = (gap, r, q, fee)
        if not best:
            break
        _, r, q, fee = best
        r["qty"], r["brokerage"] = q, fee
    orders = []
    for k in sorted(rows, key=lambda x: -rows[x]["weight"]):
        r = rows[k]
        value = round(r["qty"] * r["limit"], 2)
        if r["qty"] == 0 or (k not in held and value < A.MIN_FIRST_PARCEL - 1e-9):
            notes.append("%s: whole shares at %s do not reach the %s first parcel inside its slice: left out" % (
                k, A.money(r["limit"], 3), A.money(A.MIN_FIRST_PARCEL)))
            continue
        drag = 100.0 * r["brokerage"] / value if value else 0
        if drag > c["brokerage_warn_pct"]:
            notes.append("%s: brokerage %s is %.1f%% of the order" % (k, A.money(r["brokerage"]), drag))
        orders.append({"code": k, "side": "buy", "qty": r["qty"], "type": "limit",
                       "limit_price": "%.3f" % r["limit"] if r["limit"] < 2 else "%.2f" % r["limit"],
                       "expiry": c["expiry"], "last_price": r["last"], "est_value": value,
                       "est_brokerage": r["brokerage"], "est_total": round(value + r["brokerage"], 2),
                       "target_weight": r["weight"], "capped": r["capped"],
                       "new_holding": k not in held})
    total = sum(o["est_total"] for o in orders)
    if invest - total > 0.1 * invest:
        notes.append("%s of %s is left idle. Each stock is capped at %s (%s%% of the budget) and a first "
                     "purchase must be at least %s plus brokerage: fewer stocks, a bigger budget or a higher "
                     "cap would use more of it." % (A.money(invest - total), A.money(invest), A.money(cap_aud),
                                                     c["max_position_pct"], A.money(A.MIN_FIRST_PARCEL)))
    return {"budget": budget, "cash_buffer": buffer_aud, "invest": round(invest, 2),
            "spent": round(total, 2), "brokerage": round(sum(o["est_brokerage"] for o in orders), 2),
            "left_idle": round(invest - total, 2), "orders": orders, "notes": notes}


def parse_weights(s):
    out = {}
    for part in s.split(","):
        k, v = part.split("=")
        out[A.code(k)] = float(v)
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--budget", type=float)
    p.add_argument("--weights", help="BHP=30,CSL=25,... instead of trader/targets.json")
    p.add_argument("--write", action="store_true", help="write trader/orders.json")
    p.add_argument("--dir")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    cfg = A.load_config(a.dir)
    budget = a.budget or cfg.get("budget")
    if a.weights:
        targets = parse_weights(a.weights)
        source = "--weights"
    else:
        tg = A.load_json(A.path("targets.json", a.dir))
        if not tg:
            print("No trader/targets.json: pass --weights BHP=30,CSL=25 or build a shortlist first.", file=sys.stderr)
            return 2
        targets = {A.code(x.get("code") or x.get("ticker")): x["weight"] for x in tg["weights"]}
        source = tg.get("source", "trader/targets.json")
    prices = (A.load_json(A.path("prices.json", a.dir), {}) or {}).get("prices", {})
    pf = A.load_json(A.path("portfolio.json", a.dir), {}) or {}
    held = {A.code(x.get("code") or x.get("ticker")): x.get("shares", 0) for x in pf.get("positions", [])}
    try:
        res = size(targets, prices, budget, cfg, held)
    except SizeError as e:
        print(e, file=sys.stderr)
        return 2
    res["source"] = source
    res["as_of"] = A.now_sydney(a.now).isoformat(timespec="seconds")
    if a.json:
        import json
        print(json.dumps(res, indent=2))
    else:
        print("Budget %s  cash buffer %s  to invest %s   (weights from %s)" % (
            A.money(res["budget"]), A.money(res["cash_buffer"]), A.money(res["invest"]), source))
        print("%-6s %7s %6s %10s %11s %10s %11s" % ("code", "weight", "qty", "limit", "value", "brokerage", "total"))
        for o in res["orders"]:
            print("%-6s %6.2f%% %6d %10s %11s %10s %11s%s%s" % (
                o["code"], o["target_weight"], o["qty"], A.money(float(o["limit_price"]), 3), A.money(o["est_value"]),
                A.money(o["est_brokerage"]), A.money(o["est_total"]), "  capped" if o["capped"] else "",
                "  new" if o["new_holding"] else ""))
        print("Spent %s (brokerage %s), left idle %s, cash buffer %s" % (
            A.money(res["spent"]), A.money(res["brokerage"]), A.money(res["left_idle"]), A.money(res["cash_buffer"])))
        for n in res["notes"]:
            print("note: " + n)
    if a.write:
        A.save_json(A.path("orders.json", a.dir), {"as_of": res["as_of"], "source": source, "status": "proposed",
                                                    "orders": res["orders"]})
        print("wrote", A.path("orders.json", a.dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
