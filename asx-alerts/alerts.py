#!/usr/bin/env python3
"""ASX price alerts, market clock and key-dates calendar. Standard library only.

    python3 alerts.py clock                         # ASX open or closed, phase, next open (Sydney time)
    python3 alerts.py calendar --days 90            # holidays, early closes, reporting season, 30 June
    python3 alerts.py quote BHP CBA --write         # delayed quotes -> trader/prices.json
    python3 alerts.py quote --holdings --write      # every code in portfolio, targets and watchlist
    python3 alerts.py add --code BHP --above 50
    python3 alerts.py add --code WBC --stop 33 --note "my stop"
    python3 alerts.py add --code CSL --pct 3
    python3 alerts.py add --opening-bell            # rings once per trading day at ~10:00
    python3 alerts.py check                         # exit 0 when something rang
    python3 alerts.py list | reset ID

Quotes come from Yahoo Finance's unofficial chart endpoint (CODE.AX), delayed
about 20 minutes, one request per code. An alert is information, never an order.
Use --now 2026-12-07T10:30:00+11:00 to test any moment; --offline DIR reads
yahoo-CODE.json files instead of the network.
"""

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=1d"


# ------------------------------------------------------------------ quotes

def parse_yahoo(text, asx_code):
    data = json.loads(text)
    chart = data.get("chart") or {}
    res = chart.get("result")
    if not res:
        err = chart.get("error") or {}
        raise ValueError("%s: no quote (%s)" % (asx_code, err.get("description") or "unknown code?"))
    m = res[0]["meta"]
    price = m.get("regularMarketPrice")
    if price is None:
        raise ValueError("%s: quote has no price" % asx_code)
    when = m.get("regularMarketTime")
    return {
        "code": A.code(asx_code),
        "price": float(price),
        "prev_close": m.get("previousClose") or m.get("chartPreviousClose"),
        "currency": m.get("currency"),
        "name": m.get("longName") or m.get("shortName"),
        "time": dt.datetime.fromtimestamp(when, A.UTC).isoformat() if when else None,
        "source": "yahoo (delayed)",
    }


def get_quotes(codes, offline=None):
    quotes, errors = {}, {}
    for c in codes:
        c = A.code(c)
        try:
            if offline:
                text = A.read_text(os.path.join(offline, "yahoo-%s.json" % c))
            else:
                text = A.http_get(YAHOO % A.yahoo_symbol(c), accept="application/json", min_gap=0.5)
            q = parse_yahoo(text, c)
            if q["currency"] and q["currency"] != "AUD":
                errors[c] = "quoted in %s, not AUD" % q["currency"]
            quotes[c] = q
        except Exception as e:  # keep going, report at the end
            errors[c] = str(e)
    return quotes, errors


def write_prices(quotes, base=None, now=None):
    p = A.path("prices.json", base)
    doc = A.load_json(p, {}) or {}
    prices = doc.get("prices", {})
    detail = doc.get("quotes", {})
    for c, q in quotes.items():
        prices[c] = q["price"]
        detail[c] = q
    doc.update({"as_of": A.now_sydney(now).isoformat(timespec="seconds"),
                "currency": "AUD", "prices": prices, "quotes": detail})
    A.save_json(p, doc)
    return p


def holdings_codes(base=None):
    codes = []
    pf = A.load_json(A.path("portfolio.json", base), {}) or {}
    codes += [p.get("code") or p.get("ticker") for p in pf.get("positions", [])]
    tg = A.load_json(A.path("targets.json", base), {}) or {}
    codes += [w.get("code") or w.get("ticker") for w in tg.get("weights", [])]
    wl = A.load_json(A.path("watchlist.json", base), {}) or {}
    codes += wl.get("codes", []) if isinstance(wl, dict) else wl
    seen, out = set(), []
    for c in codes:
        if c and A.code(c) not in seen:
            seen.add(A.code(c))
            out.append(A.code(c))
    return out


# ------------------------------------------------------------------ calendar of key dates

def key_dates(start, days):
    """Trading-relevant dates in [start, start+days]."""
    end = start + dt.timedelta(days=days)
    out = []
    for iso, name in sorted(A.HOLIDAYS.items()):
        d = dt.date.fromisoformat(iso)
        if start <= d <= end:
            out.append((d, "ASX closed", name))
    for iso, name in sorted(A.EARLY_CLOSES.items()):
        d = dt.date.fromisoformat(iso)
        if start <= d <= end:
            out.append((d, "Early close 2:10 pm", name))
    for y in range(start.year, end.year + 1):
        fy_end = dt.date(y, 6, 30)
        last = fy_end
        try:
            while not A.is_trading_day(last):
                last -= dt.timedelta(days=1)
        except A.CalendarError:
            last = None
        if start <= fy_end <= end:
            out.append((fy_end, "Financial year ends",
                        "CGT uses the trade (contract) date, not settlement: a sale must trade by %s to fall in FY%s"
                        % (last.isoformat() if last else "the last trading day", A.fy_of(fy_end))))
        seasons = [
            (dt.date(y, 2, 1), dt.date(y, 2, 28), "February reporting season",
             "Half-year results (Appendix 4D) for 31 December balance dates; due within 2 months"),
            (dt.date(y, 8, 1), dt.date(y, 8, 31), "August reporting season",
             "Full-year results (Appendix 4E) for 30 June balance dates; due within 2 months"),
        ]
        for a, b, name, note in seasons:
            if a <= end and b >= start:
                out.append((max(a, start), name, note))
        for m in (3, 6, 9, 12):
            first = dt.date(y, m, 1)
            fri = first + dt.timedelta(days=(4 - first.weekday()) % 7)
            if start <= fri <= end:
                out.append((fri, "S&P/ASX index rebalance announced",
                            "Quarterly review is announced on the first Friday; changes take effect after the third Friday"))
        for m in (1, 4, 7, 10):
            d = dt.date(y, m, 31) if m in (1, 7, 10) else dt.date(y, m, 30)
            if start <= d <= end:
                out.append((d, "Quarterly activity reports due",
                            "Miners and explorers (Appendix 5B) and some others (4C) report within a month of quarter end"))
    return sorted(out)


# ------------------------------------------------------------------ alerts

def alerts_path(base=None):
    return A.path("alerts.json", base)


def state_path(base=None):
    return A.path(os.path.join("state", "alerts.json"), base)


def load_rules(base=None):
    doc = A.load_json(alerts_path(base), {"alerts": []}) or {"alerts": []}
    return doc


def rule_id(r):
    if r["type"] == "opening_bell":
        return "opening-bell"
    v = r.get("price", r.get("pct"))
    return ("%s-%s-%s" % (r["code"], r["type"], v)).lower()


def evaluate(rules, quotes, state, now=None):
    """Return the list of messages that rang now, and update `state`."""
    t = A.now_sydney(now)
    today = t.date().isoformat()
    phase_code, phase_desc = A.phase(t)
    rang = []
    for r in rules:
        rid = r.get("id") or rule_id(r)
        st = state.setdefault(rid, {})
        typ = r["type"]
        if typ == "opening_bell":
            if phase_code in ("open",) and st.get("last_day") != today:
                st["last_day"] = today
                rang.append((rid, "ASX is open (%s)" % phase_desc))
            continue
        q = quotes.get(r["code"])
        if not q:
            continue
        price = q["price"]
        if typ in ("above", "below", "stop"):
            hit = price >= r["price"] if typ == "above" else price <= r["price"]
            if hit and not st.get("rang"):
                st.update({"rang": True, "at": t.isoformat(timespec="seconds"), "price": price})
                word = "at or above" if typ == "above" else "at or below"
                extra = " (stop: nothing is sold automatically)" if typ == "stop" else ""
                rang.append((rid, "%s %s is %s %s%s%s" % (
                    r["code"], A.money(price, 3), word, A.money(r["price"], 3), extra,
                    (" - " + r["note"]) if r.get("note") else "")))
            elif not hit and st.get("rang") and r.get("rearm"):
                st["rang"] = False
        elif typ == "pct_move":
            ref = r.get("ref") or q.get("prev_close")
            if not ref:
                continue
            move = 100.0 * (price - ref) / ref
            want = r.get("direction")
            ok = abs(move) >= r["pct"] and (not want or (want == "up") == (move > 0))
            if ok and st.get("last_day") != today:
                st["last_day"] = today
                rang.append((rid, "%s moved %+.2f%% to %s (from %s)" % (
                    r["code"], move, A.money(price, 3), A.money(ref, 3))))
    return rang


def cmd_clock(a):
    c = A.clock(a.now)
    if a.json:
        print(json.dumps(c, indent=2))
        return 0
    print("Sydney time  %s" % c["sydney_time"])
    print("ASX          %s" % c["status"])
    if c.get("close_today"):
        print("Close today  %s%s" % (c["close_today"][11:16], "  (early close: %s)" % c["early_close"] if c["early_close"] else ""))
    print("Next open    %s" % c["next_open"])
    print("Settlement   trades today settle T+2: %s" % A.settlement_date(
        A.next_trading_day(A.now_sydney(a.now).date(), include_today=True)).isoformat())
    return 0


def cmd_calendar(a):
    start = A.parse_date(a.start) if a.start else A.now_sydney(a.now).date()
    for d, what, note in key_dates(start, a.days):
        print("%s  %-36s %s" % (d.strftime("%a %d %b %Y"), what, note))
    return 0


def cmd_quote(a):
    codes = list(a.codes)
    if a.holdings:
        codes += holdings_codes(a.dir)
    if not codes:
        print("No codes. Pass some (BHP CBA) or use --holdings.", file=sys.stderr)
        return 2
    quotes, errors = get_quotes(codes, a.offline)
    for c, q in quotes.items():
        prev = q.get("prev_close")
        chg = " %+.2f%%" % (100 * (q["price"] - prev) / prev) if prev else ""
        print("%-6s %10s%s  %s  %s" % (c, A.money(q["price"], 3), chg, q.get("currency") or "", (q.get("time") or "")[:16]))
    for c, e in errors.items():
        print("%-6s ERROR %s" % (c, e), file=sys.stderr)
    if a.write and quotes:
        print("wrote", write_prices(quotes, a.dir, a.now))
    return 0 if quotes else 1


def cmd_add(a):
    doc = load_rules(a.dir)
    if a.opening_bell:
        r = {"type": "opening_bell"}
    else:
        if not a.code:
            print("--code is required", file=sys.stderr)
            return 2
        c = A.code(a.code)
        if a.above is not None:
            r = {"type": "above", "code": c, "price": a.above}
        elif a.below is not None:
            r = {"type": "below", "code": c, "price": a.below}
        elif a.stop is not None:
            r = {"type": "stop", "code": c, "price": a.stop}
        elif a.pct is not None:
            r = {"type": "pct_move", "code": c, "pct": a.pct}
            if a.direction:
                r["direction"] = a.direction
        else:
            print("give --above, --below, --stop or --pct", file=sys.stderr)
            return 2
        if a.note:
            r["note"] = a.note
        if a.rearm:
            r["rearm"] = True
    r["id"] = rule_id(r)
    doc["alerts"] = [x for x in doc["alerts"] if (x.get("id") or rule_id(x)) != r["id"]] + [r]
    A.save_json(alerts_path(a.dir), doc)
    print("added", r["id"])
    return 0


def cmd_check(a):
    rules = load_rules(a.dir)["alerts"]
    codes = sorted({r["code"] for r in rules if r.get("code")})
    quotes, errors = get_quotes(codes, a.offline) if codes else ({}, {})
    state = A.load_json(state_path(a.dir), {}) or {}
    rang = evaluate(rules, quotes, state, a.now)
    A.save_json(state_path(a.dir), state)
    if quotes:
        write_prices(quotes, a.dir, a.now)
    for rid, msg in rang:
        print("RING  %s  %s" % (rid, msg))
    for c, e in errors.items():
        print("ERROR %s %s" % (c, e), file=sys.stderr)
    if not rang:
        print("Nothing rang. (%s)" % A.phase(a.now)[1])
    return 0 if rang else 1


def cmd_list(a):
    state = A.load_json(state_path(a.dir), {}) or {}
    for r in load_rules(a.dir)["alerts"]:
        rid = r.get("id") or rule_id(r)
        st = state.get(rid, {})
        print("%-28s %s%s" % (rid, "rang " + st["at"] if st.get("rang") else "armed",
                              ("  - " + r["note"]) if r.get("note") else ""))
    return 0


def cmd_reset(a):
    state = A.load_json(state_path(a.dir), {}) or {}
    if a.id in state:
        state[a.id] = {}
        A.save_json(state_path(a.dir), state)
        print("reset", a.id)
        return 0
    print("no state for", a.id, file=sys.stderr)
    return 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir", help="trader folder (default ./trader)")
    p.add_argument("--now", help="pretend it is this time, e.g. 2026-12-07T10:30:00+11:00")
    p.add_argument("--offline", help="read yahoo-CODE.json files from this folder")
    p.add_argument("--json", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("clock")
    c = sub.add_parser("calendar")
    c.add_argument("--start")
    c.add_argument("--days", type=int, default=90)
    q = sub.add_parser("quote")
    q.add_argument("codes", nargs="*")
    q.add_argument("--holdings", action="store_true")
    q.add_argument("--write", action="store_true")
    ad = sub.add_parser("add")
    ad.add_argument("--code")
    ad.add_argument("--above", type=float)
    ad.add_argument("--below", type=float)
    ad.add_argument("--stop", type=float)
    ad.add_argument("--pct", type=float)
    ad.add_argument("--direction", choices=["up", "down"])
    ad.add_argument("--opening-bell", action="store_true")
    ad.add_argument("--note")
    ad.add_argument("--rearm", action="store_true")
    sub.add_parser("check")
    sub.add_parser("list")
    r = sub.add_parser("reset")
    r.add_argument("id")
    a = p.parse_args(argv)
    try:
        return {"clock": cmd_clock, "calendar": cmd_calendar, "quote": cmd_quote, "add": cmd_add,
                "check": cmd_check, "list": cmd_list, "reset": cmd_reset}[a.cmd](a)
    except A.CalendarError as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
