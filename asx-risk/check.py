#!/usr/bin/env python3
"""Check proposed ASX orders against your limits. PASS or BLOCK, with the reason.

    python3 check.py                       # trader/orders.json against trader/config.json
    python3 check.py --orders other.json
    python3 check.py --json

Blocks (any one blocks the order):
  * a blocked code, a malformed code, side or quantity (whole shares only)
  * a market order when allow_market_orders is false (the default: limit orders only)
  * a limit price that is not on a valid ASX price step, or further than
    max_limit_deviation_pct (default 3%) from the last price
  * an order over max_order_aud
  * a first purchase under the A$500 minimum parcel
  * selling more than you hold (no short selling)
  * a position over max_position_pct of the portfolio after the fill
  * buys (plus brokerage) that would eat into the cash buffer
  * more than max_orders_per_day
Warns (does not block): a stale price file, a sale that gives up the 50%
CGT discount because a parcel is under 12 months old, brokerage over 1% of
the order, and the market being closed (the order will queue for the open).

Every PASS is recorded by fingerprint in trader/state/risk.json for today;
asx-commsec will only show a ticket as READY if this exact order passed today.
"""

import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

DEFAULTS = {"cash_buffer_pct": 10, "max_position_pct": 25, "max_order_aud": 5000, "max_orders_per_day": 10,
            "max_limit_deviation_pct": 3.0, "allow_market_orders": False, "blocked": [], "brokerage_warn_pct": 1.0}


def fingerprint(o, day):
    s = "|".join(str(x) for x in (day, A.code(o["code"]), o["side"], int(o["qty"]), o.get("type", "limit"),
                                  o.get("limit_price", "")))
    return hashlib.sha1(s.encode()).hexdigest()[:16]


def portfolio_state(pf, prices):
    held = {}
    lots = {}
    for p in pf.get("positions", []):
        c = A.code(p.get("code") or p.get("ticker"))
        held[c] = float(p.get("shares", 0))
        lots[c] = p.get("lots", [])
    value = float(pf.get("cash", 0) or 0) + sum(held[c] * prices.get(c, 0) for c in held)
    return held, lots, value


def check(orders, config, pf, prices, now=None, prices_as_of=None):
    c = dict(DEFAULTS)
    c.update({k: v for k, v in config.items() if v is not None})
    t = A.now_sydney(now)
    day = t.date().isoformat()
    held, lots, pf_value = portfolio_state(pf, prices)
    budget = float(c.get("budget") or 0)
    base_value = max(pf_value, budget)
    cash = pf.get("cash")
    cash = float(cash) if cash is not None else budget
    buffer_aud = base_value * c["cash_buffer_pct"] / 100.0
    blocked = {A.code(x) for x in c.get("blocked", [])}
    results = []
    cash_left = cash
    after = dict(held)
    general = []
    phase_code, phase_desc = A.phase(t)
    if phase_code != "open":
        general.append("ASX now: %s. Orders entered now queue for the next session." % phase_desc)
    if prices_as_of:
        try:
            age = A.business_days_between(A.parse_dt(prices_as_of).date(), t.date())
            if age >= 1:
                general.append("prices are from %s: refresh with asx-alerts quote before placing" % prices_as_of[:16])
        except (ValueError, A.CalendarError):
            pass
    for i, o in enumerate(orders, 1):
        why, warn = [], []
        code = A.code(o.get("code") or o.get("symbol") or "")
        side = o.get("side")
        typ = o.get("type", "limit")
        last = prices.get(code)
        try:
            qty = int(o.get("qty"))
            if float(o.get("qty")) != qty or qty <= 0:
                raise ValueError
        except (TypeError, ValueError):
            qty = 0
            why.append("quantity must be a positive whole number of shares")
        if not re.fullmatch(r"[A-Z0-9]{2,6}", code):
            why.append("'%s' is not an ASX code" % code)
        if side not in ("buy", "sell"):
            why.append("side must be buy or sell")
        if code in blocked:
            why.append("%s is on your blocked list" % code)
        if typ == "market" and not c["allow_market_orders"]:
            why.append("market orders are off (allow_market_orders: false): use a limit price")
        px = None
        if typ == "limit":
            try:
                px = float(o.get("limit_price"))
            except (TypeError, ValueError):
                why.append("limit order without a limit price")
            if px is not None:
                if not A.on_tick(px):
                    why.append("limit %s is not on an ASX price step (%s)" % (px, A.tick_size(px)))
                if last:
                    dev = 100.0 * (px - last) / last
                    if abs(dev) > c["max_limit_deviation_pct"]:
                        why.append("limit %s is %+.1f%% from the last price %s (max %.1f%%)" % (
                            A.money(px, 3), dev, A.money(last, 3), c["max_limit_deviation_pct"]))
        ref = px or last
        if not ref:
            why.append("no price for %s: run asx-alerts quote --write" % code)
            ref = 0
        value = qty * ref
        fee = A.brokerage(value, c) if value else 0
        if c.get("max_order_aud") and value > c["max_order_aud"] + 1e-9:
            why.append("order %s is over your max order %s" % (A.money(value), A.money(c["max_order_aud"])))
        if side == "buy":
            if held.get(code, 0) <= 0 and value < A.MIN_FIRST_PARCEL - 1e-9:
                why.append("first purchase of %s is %s, under the A$500 minimum parcel" % (code, A.money(value)))
            if cash_left - value - fee < buffer_aud - 1e-9:
                why.append("cash after this order %s would be under your cash buffer %s" % (
                    A.money(cash_left - value - fee), A.money(buffer_aud)))
            pos_after = (after.get(code, 0) + qty) * (last or ref)
            cap = base_value * c["max_position_pct"] / 100.0
            if pos_after > cap + 1e-6:
                why.append("%s would be %s after the fill, over your %s%% cap %s" % (
                    code, A.money(pos_after), c["max_position_pct"], A.money(cap)))
        elif side == "sell":
            if qty > after.get(code, 0) + 1e-9:
                why.append("selling %d %s but you hold %g (no short selling)" % (qty, code, after.get(code, 0)))
            young = [l for l in lots.get(code, []) if A.cgt_discount_date(l["date"]) > t.date()]
            if young:
                first = min(A.cgt_discount_date(l["date"]) for l in young)
                warn.append("%d parcel(s) under 12 months old: gains on them get no 50%% CGT discount "
                            "(earliest eligible %s); asx-tax plan shows which to sell" % (len(young), first))
        if value and 100.0 * fee / value > c["brokerage_warn_pct"]:
            warn.append("brokerage %s is %.1f%% of the order" % (A.money(fee), 100.0 * fee / value))
        ok = not why
        if ok:
            if side == "buy":
                cash_left -= value + fee
                after[code] = after.get(code, 0) + qty
            else:
                cash_left += value - fee
                after[code] = after.get(code, 0) - qty
        results.append({"index": i, "code": code, "side": side, "qty": qty, "type": typ,
                        "limit_price": o.get("limit_price"), "est_value": round(value, 2), "est_brokerage": fee,
                        "result": "PASS" if ok else "BLOCK", "why": why, "warnings": warn,
                        "fingerprint": fingerprint(dict(o, code=code), day)})
    passed = [r for r in results if r["result"] == "PASS"]
    if len(passed) > c["max_orders_per_day"]:
        for r in passed[c["max_orders_per_day"]:]:
            r["result"] = "BLOCK"
            r["why"].append("over your %d orders a day" % c["max_orders_per_day"])
    return {"date": day, "results": results, "notes": general, "cash_after": round(cash_left, 2),
            "cash_buffer": round(buffer_aud, 2)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--orders")
    p.add_argument("--dir")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    op = a.orders or A.path("orders.json", a.dir)
    od = A.load_json(op)
    if not od:
        print("No orders at %s." % op, file=sys.stderr)
        return 2
    cfg = A.load_config(a.dir)
    pf = A.load_json(A.path("portfolio.json", a.dir), {}) or {}
    pr = A.load_json(A.path("prices.json", a.dir), {}) or {}
    try:
        res = check(od.get("orders", []), cfg, pf, pr.get("prices", {}), a.now, pr.get("as_of"))
    except A.CalendarError as e:
        print(e, file=sys.stderr)
        return 2
    sp = A.path(os.path.join("state", "risk.json"), a.dir)
    st = A.load_json(sp, {}) or {}
    st = {k: v for k, v in st.items() if k >= res["date"]}  # keep today only
    day = st.setdefault(res["date"], {})
    for r in res["results"]:
        day[r["fingerprint"]] = r["result"]
    A.save_json(sp, st)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        for r in res["results"]:
            print("%-5s #%d %s %d %s %s %s  (~%s + %s brokerage)" % (
                r["result"], r["index"], r["side"].upper() if r["side"] else "?", r["qty"], r["code"], r["type"],
                r.get("limit_price") or "", A.money(r["est_value"]), A.money(r["est_brokerage"])))
            for w in r["why"]:
                print("        BLOCK: " + w)
            for w in r["warnings"]:
                print("        warn:  " + w)
        print("Cash after the passing orders: %s (buffer %s)" % (A.money(res["cash_after"]), A.money(res["cash_buffer"])))
        for n in res["notes"]:
            print("note: " + n)
    return 0 if all(r["result"] == "PASS" for r in res["results"]) else 1


if __name__ == "__main__":
    sys.exit(main())
