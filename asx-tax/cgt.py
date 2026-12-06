#!/usr/bin/env python3
"""Australian capital gains tax arithmetic for ASX shares held by an individual.

    python3 cgt.py holdings                         # every parcel: cost base, gain, when the 50% discount applies
    python3 cgt.py report --fy 2026-27              # realised gains and losses, net capital gain for the year
    python3 cgt.py harvest --min-loss 200           # parcels with a loss you could realise before 30 June
    python3 cgt.py soon --days 60                   # parcels that become discount-eligible soon
    python3 cgt.py plan --code BHP --qty 30         # which parcels to sell: oldest first vs least tax
    python3 cgt.py franking --code CBA --ex-date 2027-02-18   # the 45-day holding rule per parcel

Rules used (individual, Australian resident):
  * Cost base = price x shares + brokerage. Proceeds = price x shares - brokerage.
  * CGT happens on the trade (contract) date, not settlement, so a sale traded
    on the last trading day before 30 June falls in that financial year.
  * 50% discount on a gain from a parcel owned at least 12 months, not counting
    the day bought or the day sold (bought 2 July 2025 -> eligible from 3 July 2026).
  * Capital losses this year, then carried-forward losses (config:
    carried_forward_losses), come off gains BEFORE the discount; they are
    applied to non-discount gains first, which leaves you the most discount.
  * You may choose which parcels you sell if your records identify them; the
    ATO's holding-period rule for franking uses last-in first-out instead.
  * Wash sales: selling and buying back the same shares mainly for the tax loss
    can be cancelled by the ATO's anti-avoidance rules (TR 2008/1). There is
    no safe number of days.
  * Franking: to claim franking credits you must hold the shares "at risk" for
    45 days (not counting the days bought and sold) unless your total franking
    credits for the year are A$5,000 or less (small shareholder exemption).
This is arithmetic on your records, not tax advice.
"""

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402


def load_pf(base=None):
    pf = A.load_json(A.path("portfolio.json", base), {}) or {}
    pf.setdefault("positions", [])
    pf.setdefault("sales", [])
    return pf


def parcels(pf, prices, today):
    out = []
    for p in pf["positions"]:
        c = A.code(p.get("code") or p.get("ticker"))
        for l in p.get("lots", []):
            px = prices.get(c)
            value = l["shares"] * px if px else None
            elig = A.cgt_discount_date(l["date"])
            out.append({"code": c, "id": l["id"], "date": l["date"], "shares": l["shares"], "cost": l["cost"],
                        "price": px, "value": round(value, 2) if value is not None else None,
                        "gain": round(value - l["cost"], 2) if value is not None else None,
                        "discount_from": elig.isoformat(), "discount_now": elig <= today,
                        "days_to_discount": max(0, (elig - today).days)})
    return out


def realised(pf, fy=None):
    """One row per parcel sold: proceeds share, cost, gain, discount eligibility."""
    rows = []
    for s in pf["sales"]:
        sold = A.parse_date(s["date"])
        if fy and A.fy_of(sold) != fy:
            continue
        total_sh = sum(x["shares"] for x in s["parcels"])
        for x in s["parcels"]:
            proceeds = s["proceeds"] * x["shares"] / total_sh
            gain = proceeds - x["cost"]
            rows.append({"code": s["code"], "parcel": x["id"], "bought": x["date"], "sold": s["date"],
                         "shares": x["shares"], "proceeds": round(proceeds, 2), "cost": x["cost"],
                         "gain": round(gain, 2),
                         "discountable": gain > 0 and sold >= A.cgt_discount_date(x["date"])})
    return rows


def net_capital_gain(rows, carried_losses=0.0, discount=0.5):
    disc = sum(r["gain"] for r in rows if r["gain"] > 0 and r["discountable"])
    other = sum(r["gain"] for r in rows if r["gain"] > 0 and not r["discountable"])
    losses = -sum(r["gain"] for r in rows if r["gain"] < 0) + float(carried_losses or 0)
    used_other = min(losses, other)
    other_left = other - used_other
    losses_left = losses - used_other
    used_disc = min(losses_left, disc)
    disc_left = disc - used_disc
    losses_left -= used_disc
    net = other_left + disc_left * (1 - discount)
    return {"gross_gains": round(disc + other, 2), "discountable_gains": round(disc, 2),
            "other_gains": round(other, 2), "losses_this_year_and_carried": round(losses, 2),
            "discount_applied": round(disc_left * discount, 2), "net_capital_gain": round(net, 2),
            "loss_to_carry_forward": round(losses_left, 2)}


def last_trading_day_of_fy(fy):
    _, end = A.fy_bounds(fy)
    d = end
    while not A.is_trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def plan_sale(lots, qty, price, sell_date):
    """Compare parcel choices for selling qty shares at price on sell_date."""
    def taxable(l, n):
        cost = l["cost"] * n / l["shares"]
        g = n * price - cost
        disc = g > 0 and sell_date >= A.cgt_discount_date(l["date"])
        return g, (g * 0.5 if disc else g), disc

    def pick(order):
        left, chosen = qty, []
        for l in order:
            if left <= 1e-9:
                break
            n = min(left, l["shares"])
            g, tg, disc = taxable(l, n)
            chosen.append({"id": l["id"], "date": l["date"], "shares": n, "gain": round(g, 2),
                           "taxable_after_discount": round(tg, 2), "discount": disc})
            left -= n
        return chosen, left

    per_share = lambda l: taxable(l, 1)[1] if l["shares"] >= 1 else taxable(l, l["shares"])[1] / l["shares"]  # noqa: E731
    options = {
        "oldest_first": sorted(lots, key=lambda l: l["date"]),
        "newest_first": sorted(lots, key=lambda l: l["date"], reverse=True),
        "least_tax": sorted(lots, key=per_share),
    }
    out = {}
    for name, order in options.items():
        chosen, left = pick(order)
        out[name] = {"parcels": chosen, "short_by": left,
                     "taxable_after_discount": round(sum(c["taxable_after_discount"] for c in chosen), 2),
                     "spec": ",".join("%s:%g" % (c["id"], c["shares"]) for c in chosen)}
    return out


def cmd_holdings(a, pf, prices, today):
    rows = parcels(pf, prices, today)
    print("%-6s %-9s %-10s %8s %11s %11s %11s  %s" % ("code", "parcel", "bought", "shares", "cost base", "value", "gain", "50% discount"))
    for r in rows:
        when = "yes" if r["discount_now"] else "from %s (%d days)" % (r["discount_from"], r["days_to_discount"])
        print("%-6s %-9s %-10s %8g %11s %11s %11s  %s" % (r["code"], r["id"], r["date"], r["shares"], A.money(r["cost"]),
                                                         A.money(r["value"]), A.money(r["gain"]), when))
    return 0


def cmd_report(a, pf, prices, today):
    fy = a.fy or A.fy_of(today)
    rows = realised(pf, fy)
    cfg = A.load_config(a.dir)
    res = net_capital_gain(rows, cfg.get("carried_forward_losses", 0))
    if a.json:
        print(json.dumps({"fy": fy, "rows": rows, "summary": res}, indent=2))
        return 0
    print("Financial year %s (1 July to 30 June), individual" % fy)
    for r in rows:
        print("  %-6s %-9s bought %s sold %s %8g sh  proceeds %11s cost %11s gain %11s%s" % (
            r["code"], r["parcel"], r["bought"], r["sold"], r["shares"], A.money(r["proceeds"]), A.money(r["cost"]),
            A.money(r["gain"]), "  (discount)" if r["discountable"] else ""))
    if not rows:
        print("  No sales recorded in this year.")
    for k, v in res.items():
        print("  %-32s %s" % (k.replace("_", " "), A.money(v)))
    return 0


def cmd_harvest(a, pf, prices, today):
    fy = A.fy_of(today)
    last = last_trading_day_of_fy(fy)
    rows = [r for r in parcels(pf, prices, today) if r["gain"] is not None and r["gain"] <= -abs(a.min_loss)]
    gains = net_capital_gain(realised(pf, fy), A.load_config(a.dir).get("carried_forward_losses", 0))
    print("FY%s: last trading day %s (%d days). Net capital gain so far: %s." % (
        fy, last, (last - today).days, A.money(gains["net_capital_gain"])))
    if not rows:
        print("No parcel with an unrealised loss of %s or more." % A.money(a.min_loss))
    for r in sorted(rows, key=lambda x: x["gain"]):
        print("  %-6s %-9s bought %s  %g sh  loss %s" % (r["code"], r["id"], r["date"], r["shares"], A.money(r["gain"])))
    if rows:
        print("A realised loss first offsets this year's gains (non-discount gains first), then carries forward.")
        print("Do not sell and buy the same shares back just for the loss: the ATO can cancel it (TR 2008/1).")
    return 0


def cmd_soon(a, pf, prices, today):
    rows = [r for r in parcels(pf, prices, today) if not r["discount_now"] and r["days_to_discount"] <= a.days]
    if not rows:
        print("No parcel becomes discount-eligible in the next %d days." % a.days)
    for r in sorted(rows, key=lambda x: x["days_to_discount"]):
        g = r["gain"]
        hint = ""
        if g and g > 0:
            hint = "  waiting saves tax on about %s of gain" % A.money(g * 0.5)
        print("  %-6s %-9s bought %s  discount from %s (%d days)  gain %s%s" % (
            r["code"], r["id"], r["date"], r["discount_from"], r["days_to_discount"], A.money(g), hint))
    return 0


def cmd_plan(a, pf, prices, today):
    c = A.code(a.code)
    pos = next((p for p in pf["positions"] if A.code(p.get("code") or p.get("ticker")) == c), None)
    if not pos:
        print("You hold no %s." % c, file=sys.stderr)
        return 1
    price = a.price or prices.get(c)
    if not price:
        print("No price for %s: pass --price or run asx-alerts quote --write." % c, file=sys.stderr)
        return 2
    when = A.parse_date(a.date) if a.date else today
    res = plan_sale(pos["lots"], a.qty, price, when)
    if a.json:
        print(json.dumps(res, indent=2))
        return 0
    print("Selling %g %s at %s on %s:" % (a.qty, c, A.money(price, 3), when))
    for name, r in res.items():
        print("  %-13s taxable after discount %11s   --parcels %s%s" % (
            name.replace("_", " "), A.money(r["taxable_after_discount"]), r["spec"],
            "  (short by %g)" % r["short_by"] if r["short_by"] > 1e-9 else ""))
    print("Brokerage is not included here. Keep the contract notes that identify the parcels you choose.")
    return 0


def cmd_franking(a, pf, prices, today):
    c = A.code(a.code)
    ex = A.parse_date(a.ex_date)
    pos = next((p for p in pf["positions"] if A.code(p.get("code") or p.get("ticker")) == c), None)
    if not pos:
        print("You hold no %s." % c, file=sys.stderr)
        return 1
    end = ex + dt.timedelta(days=45)
    print("%s ex-dividend %s. Buy before the ex-date to get the dividend; the holding period runs to %s." % (c, ex, end))
    for l in sorted(pos["lots"], key=lambda x: x["date"]):
        bought = A.parse_date(l["date"])
        if bought >= ex:
            print("  %-9s bought %s: on or after the ex-date, no dividend on this parcel" % (l["id"], bought))
            continue
        safe = bought + dt.timedelta(days=46)
        state = "passes already" if safe <= today else "keep it until at least %s" % safe
        print("  %-9s bought %s: 45 days at risk reached when held to %s -> %s" % (l["id"], bought, safe, state))
    print("Not needed if your total franking credits for the year are A$5,000 or less. Sales of identical "
          "shares are matched last-in first-out for this rule.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("holdings")
    r = sub.add_parser("report")
    r.add_argument("--fy", help="e.g. 2026-27")
    h = sub.add_parser("harvest")
    h.add_argument("--min-loss", type=float, default=100)
    s = sub.add_parser("soon")
    s.add_argument("--days", type=int, default=60)
    pl = sub.add_parser("plan")
    pl.add_argument("--code", required=True)
    pl.add_argument("--qty", type=float, required=True)
    pl.add_argument("--price", type=float)
    pl.add_argument("--date")
    f = sub.add_parser("franking")
    f.add_argument("--code", required=True)
    f.add_argument("--ex-date", required=True)
    a = p.parse_args(argv)
    pf = load_pf(a.dir)
    prices = (A.load_json(A.path("prices.json", a.dir), {}) or {}).get("prices", {})
    today = A.now_sydney(a.now).date()
    fn = {"holdings": cmd_holdings, "report": cmd_report, "harvest": cmd_harvest, "soon": cmd_soon,
          "plan": cmd_plan, "franking": cmd_franking}[a.cmd]
    try:
        return fn(a, pf, prices, today)
    except A.CalendarError as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
