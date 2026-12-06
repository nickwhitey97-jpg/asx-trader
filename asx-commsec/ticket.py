#!/usr/bin/env python3
"""CommSec order tickets: what to type into CommSec's order pad, your yes,
and the fill from your contract note. It never talks to CommSec.

    python3 ticket.py show                               # every order, READY or not, as a CommSec ticket
    python3 ticket.py approve --index 1 --reply "yes"     # record your yes for that one order
    python3 ticket.py record --index 1 --qty 44 --price 45.31 --brokerage 10 --date 2026-12-08
    python3 ticket.py record --index 2 --qty 20 --price 76.90 --brokerage 10 --parcels WES-1:20
    python3 ticket.py log

A ticket is READY only when asx-risk passed this exact order today
(fingerprint match). You then place it yourself in CommSec (app or
commsec.com.au), and `record` the fill from the contract note so the
portfolio, cost base (price x shares + brokerage) and tax parcels stay right.
Buys add a parcel (lot) to trader/portfolio.json; sells take shares from the
parcels you name (--parcels CODE-1:20,CODE-2:10) or, if you name none, the
oldest first, and the sale is kept for asx-tax.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

YES = re.compile(r"^\s*(yes|y|yep|yeah|approve[d]?|confirm(ed)?|go ahead|place it|do it)\b", re.I)
NO = re.compile(r"\b(no|not|don'?t|do not|cancel|wait|stop|hold off|never|later)\b", re.I)


def is_yes(reply, order):
    if not reply or not YES.search(reply) or NO.search(reply):
        return False, "the reply is not a clear yes"
    codes = set(re.findall(r"\b[A-Z]{3}\b", reply))
    if codes and A.code(order["code"]) not in codes and codes - {"YES", "BUY", "AUD"}:
        return False, "the reply names %s, not %s" % (", ".join(sorted(codes)), order["code"])
    nums = [int(n.replace(",", "")) for n in re.findall(r"\b\d[\d,]*\b", reply)]
    if nums and int(order["qty"]) not in nums:
        return False, "the reply's quantity %s does not match %s" % (nums, order["qty"])
    return True, ""


def fingerprint(o, day):
    import hashlib
    s = "|".join(str(x) for x in (day, A.code(o["code"]), o["side"], int(o["qty"]), o.get("type", "limit"),
                                  o.get("limit_price", "")))
    return hashlib.sha1(s.encode()).hexdigest()[:16]


def ticket_lines(i, o, status, now=None):
    t = A.now_sydney(now)
    before_close = (t.hour, t.minute) < A.close_time(t.date()) if A.is_trading_day(t.date()) else False
    trade_day = A.next_trading_day(t.date(), include_today=before_close)
    px = o.get("limit_price")
    value = int(o["qty"]) * float(px) if px else None
    fee = A.brokerage(value) if value else None
    expiry = {"day": "Good for day", "gtc": "Good till cancelled"}.get(o.get("expiry", "day"), o.get("expiry"))
    return [
        "Ticket #%d  [%s]" % (i, status),
        "  Buy or sell   %s" % o["side"].upper(),
        "  Code          %s" % A.code(o["code"]),
        "  Quantity      %s shares" % o["qty"],
        "  Price type    %s" % ("At limit" if o.get("type", "limit") == "limit" else "At market"),
        "  Limit price   %s" % (A.money(float(px), 3) if px else "-"),
        "  Expiry        %s" % expiry,
        "  Est. value    %s  + brokerage ~%s  = %s" % (A.money(value), A.money(fee),
                                                     A.money(value + fee if value else None)),
        "  If it trades on %s it settles %s (T+2): have the cash in your CDIA by then." % (
            trade_day.isoformat(), A.settlement_date(trade_day).isoformat()),
    ]


def load(a):
    od = A.load_json(A.path("orders.json", a.dir)) or {"orders": []}
    st = A.load_json(A.path(os.path.join("state", "broker.json"), a.dir), {"approvals": {}, "log": []}) or {}
    st.setdefault("approvals", {})
    st.setdefault("log", [])
    risk = A.load_json(A.path(os.path.join("state", "risk.json"), a.dir), {}) or {}
    return od, st, risk


def status_of(o, risk, st, day):
    fp = fingerprint(o, day)
    passed = risk.get(day, {}).get(fp) == "PASS"
    if not passed:
        return fp, "NOT READY: asx-risk has not passed this exact order today"
    ap = st["approvals"].get(fp)
    if ap and ap.get("recorded"):
        return fp, "RECORDED"
    if ap:
        return fp, "APPROVED: place it in CommSec, then record the fill"
    return fp, "READY: needs your yes"


def cmd_show(a):
    od, st, risk = load(a)
    day = A.now_sydney(a.now).date().isoformat()
    if not od["orders"]:
        print("No orders in trader/orders.json.")
        return 1
    for i, o in enumerate(od["orders"], 1):
        _, s = status_of(o, risk, st, day)
        print("\n".join(ticket_lines(i, o, s, a.now)))
        print()
    print("ASX now: %s" % A.phase(a.now)[1])
    return 0


def cmd_approve(a):
    od, st, risk = load(a)
    day = A.now_sydney(a.now).date().isoformat()
    try:
        o = od["orders"][a.index - 1]
    except IndexError:
        print("No order #%d." % a.index, file=sys.stderr)
        return 2
    fp, s = status_of(o, risk, st, day)
    if s.startswith("NOT READY"):
        print(s, file=sys.stderr)
        return 1
    ok, why = is_yes(a.reply, o)
    if not ok:
        print("Not approved: %s. Ask again for this one order." % why, file=sys.stderr)
        return 1
    st["approvals"][fp] = {"index": a.index, "order": o, "reply": a.reply,
                           "at": A.now_sydney(a.now).isoformat(timespec="seconds")}
    st["log"].append({"event": "approved", "fingerprint": fp, "order": o, "reply": a.reply,
                      "at": st["approvals"][fp]["at"]})
    A.save_json(A.path(os.path.join("state", "broker.json"), a.dir), st)
    print("Approved #%d: %s %s %s at %s. Place it in CommSec yourself, then record the fill." % (
        a.index, o["side"].upper(), o["qty"], A.code(o["code"]), o.get("limit_price", "market")))
    return 0


def take_parcels(lots, qty, spec=None):
    """Remove qty shares from lots, by spec 'ID:n,ID:n' or oldest first. Returns the parcels sold."""
    taken = []
    if spec:
        want = {}
        for part in spec.split(","):
            lid, n = part.split(":")
            want[lid.strip()] = float(n)
        if abs(sum(want.values()) - qty) > 1e-9:
            raise ValueError("--parcels add up to %g, not %g" % (sum(want.values()), qty))
        order = [l for l in lots if l["id"] in want]
        if len(order) != len(want):
            raise ValueError("unknown parcel id in --parcels")
    else:
        order = sorted(lots, key=lambda l: l["date"])
        want = None
    left = qty
    for l in order:
        n = want[l["id"]] if want else min(left, l["shares"])
        if n <= 0:
            continue
        if n > l["shares"] + 1e-9:
            raise ValueError("parcel %s has %g shares, not %g" % (l["id"], l["shares"], n))
        cost_part = l["cost"] * n / l["shares"]
        taken.append({"id": l["id"], "date": l["date"], "shares": n, "cost": round(cost_part, 2)})
        l["shares"] = round(l["shares"] - n, 6)
        l["cost"] = round(l["cost"] - cost_part, 2)
        left -= n
        if left <= 1e-9 and not want:
            break
    if left > 1e-9:
        raise ValueError("not enough shares in the parcels")
    lots[:] = [l for l in lots if l["shares"] > 1e-9]
    return taken


def cmd_record(a):
    od, st, risk = load(a)
    try:
        o = od["orders"][a.index - 1]
    except IndexError:
        print("No order #%d." % a.index, file=sys.stderr)
        return 2
    trade_date = A.parse_date(a.date) if a.date else A.now_sydney(a.now).date()
    pp = A.path("portfolio.json", a.dir)
    pf = A.load_json(pp, {"cash": 0.0, "positions": [], "sales": []}) or {}
    pf.setdefault("positions", [])
    pf.setdefault("sales", [])
    code = A.code(o["code"])
    pos = next((p for p in pf["positions"] if A.code(p.get("code") or p.get("ticker")) == code), None)
    value = a.qty * a.price
    if o["side"] == "buy":
        if pos is None:
            pos = {"code": code, "shares": 0, "lots": []}
            pf["positions"].append(pos)
        n = len(pos["lots"]) + 1
        ids = {l["id"] for l in pos["lots"]}
        while "%s-%d" % (code, n) in ids:
            n += 1
        pos["lots"].append({"id": "%s-%d" % (code, n), "date": trade_date.isoformat(), "shares": a.qty,
                            "cost": round(value + a.brokerage, 2), "price": a.price, "brokerage": a.brokerage,
                            "contract_note": a.contract_note})
        pos["shares"] = round(sum(l["shares"] for l in pos["lots"]), 6)
        pf["cash"] = round(float(pf.get("cash") or 0) - value - a.brokerage, 2)
    else:
        if pos is None:
            print("You hold no %s." % code, file=sys.stderr)
            return 1
        try:
            parcels = take_parcels(pos["lots"], a.qty, a.parcels)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        pos["shares"] = round(sum(l["shares"] for l in pos["lots"]), 6)
        proceeds = round(value - a.brokerage, 2)
        pf["sales"].append({"code": code, "date": trade_date.isoformat(), "shares": a.qty, "price": a.price,
                            "brokerage": a.brokerage, "proceeds": proceeds, "parcels": parcels,
                            "contract_note": a.contract_note})
        pf["cash"] = round(float(pf.get("cash") or 0) + proceeds, 2)
        pf["positions"] = [p for p in pf["positions"] if p["shares"] > 1e-9]
    A.save_json(pp, pf)
    fp = fingerprint(o, A.now_sydney(a.now).date().isoformat())
    st["approvals"].setdefault(fp, {})["recorded"] = True
    st["log"].append({"event": "filled", "order": o, "qty": a.qty, "price": a.price, "brokerage": a.brokerage,
                      "trade_date": trade_date.isoformat(), "at": A.now_sydney(a.now).isoformat(timespec="seconds")})
    A.save_json(A.path(os.path.join("state", "broker.json"), a.dir), st)
    print("Recorded %s %g %s at %s (+%s brokerage) on %s. Cash now %s." % (
        o["side"], a.qty, code, A.money(a.price, 3), A.money(a.brokerage), trade_date, A.money(pf["cash"])))
    return 0


def cmd_log(a):
    _, st, _ = load(a)
    for e in st["log"]:
        print(json.dumps(e))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir")
    p.add_argument("--now")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    ap = sub.add_parser("approve")
    ap.add_argument("--index", type=int, required=True)
    ap.add_argument("--reply", required=True, help="the user's reply, word for word")
    rc = sub.add_parser("record")
    rc.add_argument("--index", type=int, required=True)
    rc.add_argument("--qty", type=float, required=True)
    rc.add_argument("--price", type=float, required=True)
    rc.add_argument("--brokerage", type=float, required=True)
    rc.add_argument("--date", help="trade date from the contract note (default today)")
    rc.add_argument("--parcels", help="for sells: ID:n,ID:n")
    rc.add_argument("--contract-note")
    sub.add_parser("log")
    a = p.parse_args(argv)
    return {"show": cmd_show, "approve": cmd_approve, "record": cmd_record, "log": cmd_log}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
