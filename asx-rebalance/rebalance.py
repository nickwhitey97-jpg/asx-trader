#!/usr/bin/env python3
"""Bring an ASX portfolio back to its target weights when it drifts past a band.

    python3 rebalance.py                    # drift table and proposed trades (band from config, default 5 points)
    python3 rebalance.py --band 3 --write   # write the trades to trader/orders.json for asx-risk

Reads trader/portfolio.json (cash, positions with parcels), trader/prices.json
and trader/targets.json. Sells come first (their cash pays for the buys,
after T+2 settlement), whole shares only, limit prices a little through the
last price on a valid ASX price step. Trades smaller than min_trade_aud
(default A$500) are skipped because brokerage eats small trades; a code no
longer in the targets is sold in full. Every sell says whether its parcels
are past 12 months (50% CGT discount) so you can check asx-tax plan first.
"""

import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

DEFAULTS = {"cash_buffer_pct": 10, "max_position_pct": 25, "band_pct": 5.0, "min_trade_aud": 500,
            "limit_buffer_pct": 0.5, "expiry": "day", "blocked": []}


def plan(pf, prices, targets, config, band=None, today=None):
    c = dict(DEFAULTS)
    c.update({k: v for k, v in config.items() if v is not None})
    band = c["band_pct"] if band is None else band
    held, lots = {}, {}
    for p in pf.get("positions", []):
        k = A.code(p.get("code") or p.get("ticker"))
        held[k] = float(p["shares"])
        lots[k] = p.get("lots", [])
    cash = float(pf.get("cash") or 0)
    missing = [k for k in set(held) | set(targets) if not prices.get(k)]
    if missing:
        raise ValueError("no price for %s: run asx-alerts quote --holdings --write" % ", ".join(sorted(missing)))
    value = {k: held[k] * prices[k] for k in held}
    total = cash + sum(value.values())
    sleeve = total * (1 - c["cash_buffer_pct"] / 100.0)
    tw = {A.code(k): float(v) for k, v in targets.items() if A.code(k) not in {A.code(b) for b in c["blocked"]}}
    s = sum(tw.values()) or 1
    cap = total * c["max_position_pct"] / 100.0
    target_aud = {k: min(sleeve * v / s, cap) for k, v in tw.items()}
    rows, sells, buys, notes = [], [], [], []
    for k in sorted(set(held) | set(tw)):
        cur = value.get(k, 0.0)
        tgt = target_aud.get(k, 0.0)
        cur_pct, tgt_pct = 100 * cur / total, 100 * tgt / total
        drift = cur_pct - tgt_pct
        action = "hold"
        if k not in tw and held.get(k):
            action = "sell all (not in targets)"
            sells.append((k, int(held[k]), "not in the targets"))
        elif abs(drift) > band:
            delta = tgt - cur
            if delta < 0:
                px = A.limit_price(prices[k], "sell", c["limit_buffer_pct"])
                q = min(int(math.floor(-delta / px)), int(held.get(k, 0)))
                if q * px >= c["min_trade_aud"]:
                    action = "sell"
                    sells.append((k, q, "%.1f points over target" % drift))
                else:
                    action = "hold (trade under %s)" % A.money(c["min_trade_aud"])
            else:
                action = "buy"
                buys.append((k, delta, "%.1f points under target" % -drift))
        rows.append({"code": k, "value": round(cur, 2), "pct": round(cur_pct, 2), "target_pct": round(tgt_pct, 2),
                     "drift": round(drift, 2), "action": action})
    orders = []
    proceeds = 0.0
    for k, q, why in sells:
        px = A.limit_price(prices[k], "sell", c["limit_buffer_pct"])
        fee = A.brokerage(q * px, c)
        proceeds += q * px - fee
        young = [l for l in lots.get(k, []) if today and A.cgt_discount_date(l["date"]) > today]
        tax = ("%d parcel(s) under 12 months: check asx-tax plan" % len(young)) if young else "all parcels past 12 months"
        orders.append({"code": k, "side": "sell", "qty": q, "type": "limit",
                       "limit_price": "%.3f" % px if px < 2 else "%.2f" % px, "expiry": c["expiry"],
                       "last_price": prices[k], "est_value": round(q * px, 2), "est_brokerage": fee,
                       "why": why, "cgt": tax})
    spendable = cash + proceeds - total * c["cash_buffer_pct"] / 100.0
    want = sum(d for _, d, _ in buys)
    scale = min(1.0, spendable / want) if want > 0 else 0
    if 0 < scale < 1:
        notes.append("buys scaled to %.0f%% to keep the cash buffer" % (100 * scale))
    for k, delta, why in buys:
        px = A.limit_price(prices[k], "buy", c["limit_buffer_pct"])
        budget = delta * scale
        q = int(math.floor(budget / px))
        while q > 0 and q * px + A.brokerage(q * px, c) > budget + 1e-9:
            q -= 1
        if q * px < max(c["min_trade_aud"], A.MIN_FIRST_PARCEL if not held.get(k) else 0):
            notes.append("%s buy of %s skipped: under the minimum trade" % (k, A.money(q * px)))
            continue
        orders.append({"code": k, "side": "buy", "qty": q, "type": "limit",
                       "limit_price": "%.3f" % px if px < 2 else "%.2f" % px, "expiry": c["expiry"],
                       "last_price": prices[k], "est_value": round(q * px, 2),
                       "est_brokerage": A.brokerage(q * px, c), "why": why})
    if sells and buys:
        notes.append("sale proceeds settle T+2: place the buys once the sells have settled, or have the cash ready")
    return {"total": round(total, 2), "cash": cash, "band": band, "rows": rows, "orders": orders, "notes": notes}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--band", type=float)
    p.add_argument("--write", action="store_true")
    p.add_argument("--dir")
    p.add_argument("--now")
    a = p.parse_args(argv)
    pf = A.load_json(A.path("portfolio.json", a.dir))
    tg = A.load_json(A.path("targets.json", a.dir))
    if not pf or not tg:
        print("Needs trader/portfolio.json and trader/targets.json.", file=sys.stderr)
        return 2
    prices = (A.load_json(A.path("prices.json", a.dir), {}) or {}).get("prices", {})
    targets = {A.code(x.get("code") or x.get("ticker")): x["weight"] for x in tg["weights"]}
    try:
        res = plan(pf, prices, targets, A.load_config(a.dir), a.band, A.now_sydney(a.now).date())
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    print("Portfolio %s (cash %s), band %.1f points" % (A.money(res["total"]), A.money(res["cash"]), res["band"]))
    print("%-6s %12s %7s %7s %7s  %s" % ("code", "value", "now%", "target%", "drift", "action"))
    for r in res["rows"]:
        print("%-6s %12s %6.2f%% %6.2f%% %+6.2f  %s" % (r["code"], A.money(r["value"]), r["pct"], r["target_pct"],
                                                      r["drift"], r["action"]))
    for o in res["orders"]:
        print("%s %d %s limit %s (~%s + %s)  %s%s" % (o["side"].upper(), o["qty"], o["code"], o["limit_price"],
                                                   A.money(o["est_value"]), A.money(o["est_brokerage"]), o["why"],
                                                   "; " + o["cgt"] if o.get("cgt") else ""))
    for n in res["notes"]:
        print("note: " + n)
    if a.write and res["orders"]:
        A.save_json(A.path("orders.json", a.dir), {"as_of": A.now_sydney(a.now).isoformat(timespec="seconds"),
                                                    "source": "asx-rebalance", "status": "proposed",
                                                    "orders": res["orders"]})
        print("wrote", A.path("orders.json", a.dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
