#!/usr/bin/env python3
"""ASX company fundamentals from Yahoo Finance, ready for the screener.

    python3 fundamentals.py BHP CSL WES              # a table, latest financial year vs the one before
    python3 fundamentals.py --universe --metrics     # every code in trader/universe.json -> trader/metrics.json
    python3 fundamentals.py --holdings --metrics     # portfolio, targets and watchlist codes

Per company: revenue, gross / operating / net margin, net income, diluted EPS
and growth on the year before, return on equity, debt to equity, free cash
flow, dividends paid per share over the last 12 months, and with a price
(trader/prices.json or fetched here) the P/E, earnings yield and dividend yield.

Australian companies report half-yearly (Appendix 4D) and yearly (4E), so
growth here is financial year on financial year. Several large ASX companies
report in US dollars (BHP, RIO and others): EPS is converted to A$ at today's
rate before any P/E is worked out, and the row says so.

Data: Yahoo's unofficial fundamentals-timeseries and chart endpoints, no key.
They can change or fail without notice; the company's own 4D / 4E on ASX is
the record (asx-news finds them). Franking is not in this data: add it by
hand in trader/franking.json as {"CBA": 100} if you want it screened.

Foreign companies quoted on the ASX as CDIs: the price is per CDI but the
company's EPS is per share of its own stock. Where one share is several CDIs
(ResMed 10, Life360 3), EPS is divided by that ratio before the P/E. Add or
correct ratios in trader/cdi.json as {"RMD": 10}; check one by comparing the
home-market price in A$ with the ASX price.

--offline DIR reads ts-CODE.json, chart-CODE.json and fx-CUR.json instead.
"""

import argparse
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

TS = ("https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/%s"
      "?symbol=%s&type=%s&period1=%d&period2=%d")
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d&events=div"

TYPES = ["TotalRevenue", "OperatingRevenue", "GrossProfit", "OperatingIncome", "NetIncome", "DilutedEPS",
         "FreeCashFlow", "TotalDebt", "StockholdersEquity", "DilutedAverageShares",
         "OrdinarySharesNumber"]


def ts_url(asx_code, now=None):
    sym = A.yahoo_symbol(asx_code)
    types = ",".join("annual" + t for t in TYPES)
    end = int(time.time()) if now is None else int(A.now_sydney(now).timestamp())
    return TS % (sym, sym, types, end - 6 * 366 * 86400, end)


def parse_timeseries(payload):
    """{metric: [(asOfDate, value, currency), ...] oldest first}."""
    out = {}
    res = ((payload.get("timeseries") or {}).get("result")) or []
    for block in res:
        typ = ((block.get("meta") or {}).get("type") or [None])[0]
        if not typ or typ not in block:
            continue
        name = typ[len("annual"):] if typ.startswith("annual") else typ
        rows = []
        for e in block.get(typ) or []:
            if not e:
                continue
            v = (e.get("reportedValue") or {}).get("raw")
            if v is None:
                continue
            rows.append((e.get("asOfDate"), float(v), e.get("currencyCode")))
        rows.sort()
        out[name] = rows
    return out


def parse_chart(payload):
    """(price, currency, dividends [(date, amount)]) from a chart response."""
    res = ((payload.get("chart") or {}).get("result")) or []
    if not res:
        return None, None, []
    r = res[0]
    meta = r.get("meta", {})
    divs = []
    for ev in ((r.get("events") or {}).get("dividends") or {}).values():
        d = dt.datetime.fromtimestamp(ev["date"], A.UTC).date()
        divs.append((d.isoformat(), float(ev["amount"])))
    return meta.get("regularMarketPrice"), meta.get("currency"), sorted(divs)


def pct(a, b):
    if a is None or b is None or b == 0:
        return None
    return round(100.0 * (a - b) / abs(b), 1)


def ratio(a, b, scale=100.0):
    if a is None or b in (None, 0):
        return None
    return round(scale * a / b, 1 if scale == 100.0 else 2)


def latest(ts, name, back=0):
    rows = ts.get(name) or []
    if len(rows) <= back:
        return None, None, None
    return rows[-1 - back]


def year_before(ts, name):
    """(date, value, currency) for the financial year just before the latest one.

    Only a row dated 11 to 13 months before the latest counts: when Yahoo has a
    gap (no figures for last year), growth against an older year is not
    year-on-year and is left out."""
    rows = ts.get(name) or []
    if len(rows) < 2:
        return None, None, None
    last = dt.date.fromisoformat(rows[-1][0])
    for d, v, c in reversed(rows[:-1]):
        gap = (last - dt.date.fromisoformat(d)).days
        if 330 <= gap <= 400:
            return d, v, c
        if gap > 400:
            break
    return None, None, None


def derived_eps(ts, back=0):
    """Net income / shares for the latest year (back=0) or the year before it (back=1).

    Uses diluted average shares when Yahoo has them, otherwise the shares on
    issue at year end (OrdinarySharesNumber), matched to the same year-end date.
    """
    date, ni, _ = latest(ts, "NetIncome") if back == 0 else year_before(ts, "NetIncome")
    if ni is None:
        return None
    for name in ("DilutedAverageShares", "OrdinarySharesNumber"):
        sh = {d: v for d, v, _ in ts.get(name) or []}.get(date)
        if sh:
            return round(ni / sh, 4)
    return None


# CDIs per share of the company's own stock, where it is not 1. Checked
# 2026-12-07 against the home-market price: RMD (NYSE) 10.08, 360 (Nasdaq: LIF)
# 3.03; NEM, XYZ, JHX, NWS, LNW, AAI, GLC, PAF, ORE, DPM, CSC, NXG and SX2 are 1.
CDI_PER_SHARE = {"RMD": 10, "360": 3}


def metrics_for(asx_code, ts, price=None, price_ccy="AUD", divs=None, fx=None, franking=None, now=None,
                cdi=None):
    """One metrics row. fx: A$ per 1 unit of the reporting currency.
    cdi: CDIs per share (default from CDI_PER_SHARE; 1 when not listed)."""
    if cdi is None:
        cdi = CDI_PER_SHARE.get(A.code(asx_code), 1)
    # Yahoo has stopped sending TotalRevenue for ASX codes (December 2026);
    # OperatingRevenue carries the same figure, so fall back to it.
    rev_key = "TotalRevenue" if ts.get("TotalRevenue") else "OperatingRevenue"
    date, rev, ccy = latest(ts, rev_key)
    _, rev0, _ = year_before(ts, rev_key)
    _, gp, _ = latest(ts, "GrossProfit")
    _, op, _ = latest(ts, "OperatingIncome")
    _, ni, ni_ccy = latest(ts, "NetIncome")
    _, ni0, _ = year_before(ts, "NetIncome")
    _, eps, eps_ccy = latest(ts, "DilutedEPS")
    _, eps0, _ = year_before(ts, "DilutedEPS")
    eps_derived = False
    if eps is None:
        # Yahoo has stopped sending DilutedEPS for ASX codes; derive it from
        # net income / diluted average shares for the same financial year.
        eps, eps0 = derived_eps(ts), derived_eps(ts, 1)
        eps_derived = eps is not None
    _, fcf, _ = latest(ts, "FreeCashFlow")
    _, debt, _ = latest(ts, "TotalDebt")
    _, eq, _ = latest(ts, "StockholdersEquity")
    ccy = ccy or eps_ccy or ni_ccy or "AUD"
    row = {
        "code": asx_code, "ticker": asx_code, "period_end": date, "reporting_currency": ccy,
        "revenue": rev, "revenue_growth_yoy": pct(rev, rev0),
        "net_income": ni, "net_income_growth_yoy": pct(ni, ni0),
        "eps": eps, "eps_growth_yoy": pct(eps, eps0),
        "gross_margin": ratio(gp, rev), "operating_margin": ratio(op, rev), "net_margin": ratio(ni, rev),
        "roe": ratio(ni, eq), "debt_to_equity": ratio(debt, eq, 1.0),
        "free_cash_flow": fcf, "notes": [],
    }
    if gp is None and rev:
        row["notes"].append("no gross profit line (normal for banks and insurers)")
    for name, now_v, before in (("revenue", rev, rev0), ("net income", ni, ni0)):
        if now_v is not None and before is None and len(ts.get(rev_key if name == "revenue" else "NetIncome") or []) > 1:
            row["notes"].append("no %s figures for the year before the latest; growth left out (not year on year)" % name)
    if rev_key == "OperatingRevenue" and rev is not None:
        row["notes"].append("revenue is Yahoo's operating revenue line (no total revenue sent)")
    if date is None:
        # no revenue at all: date the row from the latest net income instead
        date = latest(ts, "NetIncome")[0]
        row["period_end"] = date
    if eps_derived:
        row["notes"].append("EPS worked out as net income / shares on issue (no reported EPS); check the 4E")
    eps_aud = eps
    if eps is not None and ccy != "AUD":
        if fx:
            eps_aud = round(eps * fx, 4)
            row["notes"].append("reports in %s; EPS converted at A$%.4f per %s" % (ccy, fx, ccy))
        else:
            eps_aud = None
            row["notes"].append("reports in %s; no exchange rate, so no P/E" % ccy)
    if cdi and cdi != 1:
        row["cdi_per_share"] = cdi
        if eps_aud is not None:
            eps_aud = round(eps_aud / cdi, 4)
        row["notes"].append("quoted as CDIs, %s per share: EPS per CDI = EPS per share / %s" % (cdi, cdi))
    row["eps_ttm"] = eps_aud  # the screener's P/E uses eps_ttm; here it is the latest full year, in A$
    if price is not None and price_ccy in (None, "AUD"):
        row["price"] = price
        if eps_aud and eps_aud > 0:
            row["pe"] = round(price / eps_aud, 1)
            row["earnings_yield"] = round(100 * eps_aud / price, 2)
    if divs is not None:
        t = A.now_sydney(now).date()
        last12 = [a for d, a in divs if A.parse_date(d) > t - dt.timedelta(days=365)]
        row["dividends_ps_12m"] = round(sum(last12), 4) if last12 else 0.0
        if price:
            row["dividend_yield"] = round(100 * row["dividends_ps_12m"] / price, 2)
    if franking is not None:
        row["franking_pct"] = franking
        if row.get("dividend_yield") is not None:
            # grossed-up yield at the 30% company tax rate
            row["grossed_up_yield"] = round(row["dividend_yield"] * (1 + franking / 100 * 0.3 / 0.7), 2)
    if date is None:
        row["notes"].append("no annual financials found")
    row["source"] = "Yahoo Finance fundamentals (unofficial); check the company's 4D/4E"
    return row


def fetch_one(asx_code, offline=None, now=None):
    c = A.code(asx_code)
    if offline:
        ts = A.load_json(os.path.join(offline, "ts-%s.json" % c))
        cp = os.path.join(offline, "chart-%s.json" % c)
        chart = A.load_json(cp, {})
    else:
        ts = A.http_json(ts_url(c, now), min_gap=0.6)
        chart = A.http_json(CHART % (A.yahoo_symbol(c), "1y"), min_gap=0.6)
    return parse_timeseries(ts), parse_chart(chart)


def fx_rate(ccy, offline=None):
    """A$ per one unit of ccy."""
    if ccy in (None, "AUD"):
        return 1.0
    if offline:
        p = os.path.join(offline, "fx-%s.json" % ccy)
        if not os.path.exists(p):
            return None
        payload = A.load_json(p)
    else:
        payload = A.http_json("https://query1.finance.yahoo.com/v8/finance/chart/%sAUD=X?range=1d&interval=1d" % ccy)
    price, _, _ = parse_chart(payload)
    return price


def codes_from(a):
    codes = [A.code(c) for c in a.codes]
    if a.universe:
        u = A.load_json(A.path("universe.json", a.dir), {}) or {}
        codes += [A.code(x["code"]) for x in u.get("codes", [])]
    if a.holdings:
        for name, key in (("portfolio.json", "positions"), ("targets.json", "weights")):
            doc = A.load_json(A.path(name, a.dir), {}) or {}
            codes += [A.code(x.get("code") or x.get("ticker")) for x in doc.get(key, [])]
    seen, out = set(), []
    for c in codes:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("codes", nargs="*")
    p.add_argument("--universe", action="store_true")
    p.add_argument("--holdings", action="store_true")
    p.add_argument("--metrics", action="store_true", help="write trader/metrics.json")
    p.add_argument("--dir")
    p.add_argument("--now")
    p.add_argument("--offline")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    codes = codes_from(a)
    if not codes:
        print("Pass codes (BHP CSL), --universe or --holdings.", file=sys.stderr)
        return 2
    franking = A.load_json(A.path("franking.json", a.dir), {}) or {}
    cdis = {A.code(k): v for k, v in (A.load_json(A.path("cdi.json", a.dir), {}) or {}).items()}
    fx_cache, rows, errors = {}, [], []
    for c in codes:
        try:
            ts, (price, pccy, divs) = fetch_one(c, a.offline, a.now)
            ccy = next((r[0][2] for r in ts.values() if r and r[0][2]), "AUD")
            if ccy not in fx_cache:
                fx_cache[ccy] = fx_rate(ccy, a.offline)
            rows.append(metrics_for(c, ts, price, pccy, divs, fx_cache[ccy], franking.get(c), a.now,
                                    cdis.get(c)))
        except Exception as e:
            errors.append("%s: %s" % (c, e))
    if a.metrics:
        mp = A.path("metrics.json", a.dir)
        old = A.load_json(mp, {"companies": []}) or {"companies": []}
        extra = {A.code(x.get("code") or x.get("ticker")): x for x in old.get("companies", [])}
        for r in rows:
            prev = extra.get(r["code"], {})
            keep = {k: v for k, v in prev.items() if k.startswith("director")}
            r.update(keep)
            extra[r["code"]] = r
        A.save_json(mp, {"as_of": A.now_sydney(a.now).date().isoformat(), "currency": "AUD",
                         "companies": list(extra.values())})
        print("wrote %s (%d companies)" % (mp, len(rows)))
    if a.json:
        print(json.dumps(rows, indent=2))
    elif not a.metrics or len(rows) <= 20:
        print("%-6s %-10s %9s %7s %7s %7s %7s %7s %6s %6s %6s" % (
            "code", "FY end", "rev gr%", "op m%", "net m%", "EPS gr%", "ROE%", "D/E", "P/E", "yld%", "ccy"))
        f = lambda v: "-" if v is None else v  # noqa: E731
        for r in rows:
            print("%-6s %-10s %9s %7s %7s %7s %7s %7s %6s %6s %6s" % (
                r["code"], f(r["period_end"]), f(r["revenue_growth_yoy"]), f(r["operating_margin"]),
                f(r["net_margin"]), f(r["eps_growth_yoy"]), f(r["roe"]), f(r["debt_to_equity"]),
                f(r.get("pe")), f(r.get("dividend_yield")), r["reporting_currency"]))
            for n in r["notes"]:
                print("       " + n)
    for e in errors:
        print("ERROR " + e, file=sys.stderr)
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
