"""Offline tests for the ASX trader skills. Run: python3 -m unittest discover -s tests -v"""

import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _load import load, FIX, ROOT  # noqa: E402

A = load("common", "asxlib")
alerts = load("asx-alerts", "alerts")
news = load("asx-news", "news")
directors = load("asx-directors", "directors")
fund = load("asx-analyst", "fundamentals")
universe = load("asx-screener", "universe")
targets = load("asx-screener", "targets")
size = load("asx-budget", "size")
risk = load("asx-risk", "check")
ticket = load("asx-commsec", "ticket")
cgt = load("asx-tax", "cgt")
reb = load("asx-rebalance", "rebalance")

D = dt.date


def quiet(fn, *a, **k):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*a, **k)
    return rc, out.getvalue(), err.getvalue()


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dir = os.path.join(self.tmp, "trader")
        os.makedirs(self.dir)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write(self, name, doc):
        A.save_json(os.path.join(self.dir, name), doc)

    def read(self, name):
        return A.load_json(os.path.join(self.dir, name))


# ------------------------------------------------------------------ calendar and time

class Calendar(unittest.TestCase):
    def test_holidays_and_open_days(self):
        self.assertFalse(A.is_trading_day("2026-12-25"))
        self.assertFalse(A.is_trading_day("2026-12-28"))          # Boxing Day substitute
        self.assertTrue(A.is_trading_day("2026-12-29"))
        self.assertTrue(A.is_trading_day("2027-04-26"))           # Anzac substitute: ASX open
        self.assertFalse(A.is_trading_day("2027-12-27"))
        self.assertFalse(A.is_trading_day("2026-12-05"))          # Saturday
        with self.assertRaises(A.CalendarError):
            A.is_trading_day("2028-01-04")

    def test_sydney_daylight_saving(self):
        self.assertEqual(A.sydney_offset(dt.datetime(2026, 10, 3, 15, 59, tzinfo=A.UTC)), A.AEST)
        self.assertEqual(A.sydney_offset(dt.datetime(2026, 10, 3, 16, 0, tzinfo=A.UTC)), A.AEDT)
        self.assertEqual(A.sydney_offset(dt.datetime(2027, 4, 3, 15, 59, tzinfo=A.UTC)), A.AEDT)
        self.assertEqual(A.sydney_offset(dt.datetime(2027, 4, 3, 16, 0, tzinfo=A.UTC)), A.AEST)
        # Melbourne and Sydney share the zone
        self.assertEqual(A.now_sydney("2026-12-07T08:23:00+11:00").hour, 8)

    def test_phases(self):
        self.assertEqual(A.phase("2026-12-07T08:30:00+11:00")[0], "pre_open")
        self.assertEqual(A.phase("2026-12-07T09:59:30+11:00")[0], "opening_auction")
        self.assertEqual(A.phase("2026-12-07T11:00:00+11:00")[0], "open")
        self.assertEqual(A.phase("2026-12-07T16:05:00+11:00")[0], "pre_cspa")
        self.assertEqual(A.phase("2026-12-07T16:10:30+11:00")[0], "closing_auction")
        self.assertEqual(A.phase("2026-12-07T18:00:00+11:00")[0], "closed")
        self.assertEqual(A.phase("2026-12-24T14:30:00+11:00")[0], "pre_cspa")   # early close
        self.assertEqual(A.phase("2026-12-25T11:00:00+11:00")[0], "closed")
        self.assertEqual(A.phase("2027-06-15T11:00:00+10:00")[0], "open")

    def test_next_open_and_settlement(self):
        self.assertEqual(A.next_open("2026-12-24T15:00:00+11:00").date(), D(2026, 12, 29))
        self.assertEqual(A.next_open("2026-12-07T08:00:00+11:00").date(), D(2026, 12, 7))
        self.assertEqual(A.settlement_date("2026-12-23"), D(2026, 12, 29))
        self.assertEqual(A.settlement_date("2026-12-07"), D(2026, 12, 9))
        self.assertEqual(A.business_days_between("2026-12-04", "2026-12-11"), 5)

    def test_brokerage_tiers(self):
        self.assertEqual(A.brokerage(500), 5)
        self.assertEqual(A.brokerage(1000), 5)
        self.assertEqual(A.brokerage(1000.01), 10)
        self.assertEqual(A.brokerage(3000), 10)
        self.assertEqual(A.brokerage(9999), 19.95)
        self.assertEqual(A.brokerage(25000), 29.95)
        self.assertEqual(A.brokerage(30000), 36.0)
        self.assertEqual(A.brokerage(30000, {"brokerage": 0}), 0)

    def test_ticks_and_limit_prices(self):
        self.assertEqual(A.tick_size(0.05), 0.001)
        self.assertEqual(A.tick_size(1.5), 0.005)
        self.assertEqual(A.tick_size(2.0), 0.01)
        self.assertEqual(A.limit_price(45.12, "buy"), 45.34)
        self.assertEqual(A.limit_price(1.875, "buy"), 1.88)
        self.assertEqual(A.limit_price(45.12, "sell"), 44.9)
        self.assertTrue(A.on_tick(1.885))
        self.assertFalse(A.on_tick(1.883))

    def test_tax_dates(self):
        self.assertEqual(A.cgt_discount_date("2025-07-02"), D(2026, 7, 3))
        self.assertEqual(A.cgt_discount_date("2024-02-29"), D(2025, 3, 1))
        self.assertEqual(A.fy_of("2026-06-30"), "2025-26")
        self.assertEqual(A.fy_of("2026-07-01"), "2026-27")
        self.assertEqual(A.code("bhp.ax"), "BHP")

    def test_key_dates(self):
        rows = alerts.key_dates(D(2026, 12, 7), 220)
        whats = [w for _, w, _ in rows]
        self.assertIn("Early close 2:10 pm", whats)
        self.assertIn("February reporting season", whats)
        self.assertIn("Financial year ends", whats)


# ------------------------------------------------------------------ alerts

class Alerts(TempDir):
    def test_quotes(self):
        q, err = alerts.get_quotes(["bhp", "ZZZ"], FIX)
        self.assertEqual(q["BHP"]["price"], 45.12)
        self.assertEqual(q["BHP"]["prev_close"], 44.5)
        self.assertIn("ZZZ", err)

    def test_rules_ring_once(self):
        q, _ = alerts.get_quotes(["BHP"], FIX)
        rules = [{"type": "above", "code": "BHP", "price": 45.0}, {"type": "stop", "code": "BHP", "price": 40},
                 {"type": "pct_move", "code": "BHP", "pct": 1.0}, {"type": "opening_bell"}]
        st = {}
        rang = alerts.evaluate(rules, q, st, "2026-12-07T11:00:00+11:00")
        ids = [r for r, _ in rang]
        self.assertIn("bhp-above-45.0", ids)
        self.assertIn("bhp-pct_move-1.0", ids)
        self.assertIn("opening-bell", ids)
        self.assertNotIn("bhp-stop-40", ids)
        self.assertEqual(alerts.evaluate(rules, q, st, "2026-12-07T11:30:00+11:00"), [])

    def test_bell_quiet_on_holiday(self):
        self.assertEqual(alerts.evaluate([{"type": "opening_bell"}], {}, {}, "2026-12-25T11:00:00+11:00"), [])

    def test_cli_quote_write(self):
        rc, out, _ = quiet(alerts.main, ["--dir", self.dir, "--offline", FIX, "--now", "2026-12-07T11:00:00+11:00",
                                         "quote", "BHP", "CSL", "--write"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.read("prices.json")["prices"]["CSL"], 241.3)


# ------------------------------------------------------------------ news

class News(TempDir):
    def test_tags(self):
        self.assertIn("halt", news.tags_for("Trading Halt - pending capital raising"))
        self.assertIn("capital", news.tags_for("Trading Halt - pending capital raising"))
        self.assertIn("directors", news.tags_for("Appendix 3Y x2"))
        self.assertIn("results", news.tags_for("Appendix 4D and Half Year Report"))

    def test_new_then_seen(self):
        st = {}
        items, err = news.run(["BHP"], st, "2026-12-07T08:30:00+11:00", offline=FIX)
        self.assertEqual(err, [])
        srcs = {i["source"] for i in items}
        self.assertEqual(srcs, {"ASX", "headline"})
        top = items[0]
        self.assertTrue(top["headline"].startswith("BHP approves"))
        self.assertTrue(top["price_sensitive"])
        self.assertIn("cdn-api.markitdigital.com", top["url"])
        cba = [i for i in items if "CBA" in i["headline"]]
        self.assertTrue(cba)
        again, _ = news.run(["BHP"], st, "2026-12-07T09:00:00+11:00", offline=FIX)
        self.assertEqual(again, [])

    def test_sensitive_only(self):
        items, _ = news.run(["BHP", "SBK"], {}, "2026-12-07T08:30:00+11:00", sensitive_only=True, offline=FIX)
        self.assertTrue(items and all(i["price_sensitive"] for i in items))


# ------------------------------------------------------------------ directors

class Directors(TempDir):
    def text(self, name):
        return A.read_text(os.path.join(FIX, name))

    def test_on_market_buy(self):
        rows = directors.parse_notice(self.text("3y-TEST-BUY.txt"), D(2026, 12, 2), "EXR", "K")
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["director"], "Jane Mary Citizen")
        self.assertEqual(r["kind"], "on_market_buy")
        self.assertEqual(r["signal"], "BUY")
        self.assertEqual(r["acquired"], 20000)
        self.assertEqual(r["disposed"], 0)
        self.assertEqual(r["value_aud"], 91250.0)
        self.assertAlmostEqual(r["avg_price"], 4.5625)
        self.assertEqual(r["date_of_change"], "2026-11-28")
        self.assertFalse(r["check"])
        self.assertEqual(r["lag_business_days"], 3)

    def test_form_example_text_is_not_the_answer(self):
        # The printed form says "Example: on-market trade..." under every Nature of change.
        rows = directors.parse_notice(self.text("3y-TEST-MULTI.txt"), D(2026, 11, 25), "SBK", "K")
        self.assertEqual(len(rows), 2)
        vest, sale = rows
        self.assertEqual(vest["kind"], "exercise_or_vesting")
        self.assertEqual(vest["signal"], "-")
        self.assertEqual(vest["date_of_change"], "2026-11-20")
        self.assertEqual(sale["kind"], "on_market_sale")
        self.assertEqual(sale["disposed"], 10000)
        self.assertEqual(sale["value_aud"], 331000.0)
        self.assertTrue(sale["late"])

    # Real pdftotext -layout output wraps the printed hint ("...dividend reinvestment
    # plan...") around the director's answer. These fixtures copy that layout.
    def test_layout_hint_interleaved_sale_and_allocation(self):
        rows = directors.parse_notice(self.text("3y-TEST-LAYOUT-SALE.txt"), D(2026, 11, 13), "SRL", "K")
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["kind"], "on_market_sale")
        self.assertEqual(r["signal"], "SELL")
        self.assertEqual(r["disposed"], 169702)
        self.assertEqual(r["acquired"], 105112)
        self.assertNotIn("reinvestment", r["nature_text"].lower())
        self.assertNotIn("example", r["nature_text"].lower())
        self.assertTrue(r["check"])
        self.assertTrue(any("also acquired 105,112" in w for w in r["check_why"]))

    def test_layout_grant_eligible_to_vest_is_a_grant(self):
        rows = directors.parse_notice(self.text("3y-TEST-LAYOUT-GRANT.txt"), D(2026, 11, 11), "SML", "K")
        r = rows[0]
        self.assertEqual(r["kind"], "plan_issue")
        self.assertEqual(r["signal"], "-")
        self.assertEqual(r["disposed"], 0)            # "Not applicable" is nil
        self.assertIn("Plan that are eligible", r["nature_text"])   # the answer's own words survive
        self.assertFalse(any("also mentions" in w for w in r.get("check_why", [])))

    def test_layout_hint_far_below_answer_is_still_removed(self):
        rows = directors.parse_notice(self.text("3y-TEST-LAYOUT-VEST.txt"), D(2026, 12, 4), "SRL", "K")
        r = rows[0]
        self.assertEqual(r["kind"], "exercise_or_vesting")
        self.assertNotIn("buy-back", r["nature_text"].lower())
        self.assertFalse(any("also mentions" in w for w in r.get("check_why", [])))

    def test_share_count_and_money(self):
        self.assertEqual(directors.share_count("Not applicable"), (0, True))
        self.assertEqual(directors.share_count("Nil"), (0, True))
        self.assertEqual(directors.share_count("5,949 Invia Custodian  433 Invia Custodian")[0], 6382)
        self.assertEqual(directors.money_in("$0.007 per share"), (None, 0.007))
        self.assertEqual(directors.money_in("$54,320.50"), (54320.5, None))
        self.assertEqual(directors.parse_date_text("Various - 3 and 5 Dec 2026"), D(2026, 12, 5))
        self.assertEqual(directors.parse_date_text("24 and 25 September 2026"), D(2026, 9, 25))

    # Found reading a 90-day ASX 200 scan against the PDFs (December 2026).
    def test_money_per_share_wordings(self):
        self.assertEqual(directors.money_in("AUD 2.2007 per share"), (None, 2.2007))
        self.assertEqual(directors.money_in("$5.23 per Ordinary Share in Sample Ltd"), (None, 5.23))
        self.assertEqual(directors.money_in("$6.0196 (average price per share)"), (None, 6.0196))
        self.assertEqual(directors.money_in("$9.60 average per share"), (None, 9.6))
        self.assertEqual(directors.money_in("Average price of $3.01 per share"), (None, 3.01))
        self.assertEqual(directors.money_in("$80,004 (ave. $3.83 per security)"), (80004.0, 3.83))
        self.assertEqual(directors.money_in("$53,408.00 (3,200 at $16.69)"), (53408.0, 16.69))
        pairs = directors.trade_pairs("Sale of 15,813 Shares on 24 November 2026 (average price $119.16 per Share) "
                                      "Sale of 8,687 Shares on 25 November 2026 (average price $120.02 per Share)")
        self.assertEqual(pairs, [(15813, 119.16), (8687, 120.02)])

    def test_counts_ignore_dates_and_plan_names(self):
        self.assertEqual(directors.share_count("12,851 purchased on 28 October 2026"), (12851, True))
        self.assertEqual(directors.share_count("49,000 Appendix 3Y")[0], 49000)
        self.assertEqual(directors.share_count(
            "361,323 Performance Rights under the F26 Long Term Incentive Plan. Fully paid ordinary shares Nil",
            shares_only=True)[0] or 0, 0)
        self.assertEqual(directors.held_total("2,485,576 Ordinary Shares, being: 65,073 (direct); 2,420,503"), 2485576)

    def test_not_the_directors_own_on_market_trade(self):
        k = directors.classify
        self.assertEqual(k("Grant of 263,303 securities satisfied by on market acquisition as part of the FY26 STI", 1, 0),
                         "plan_issue")
        self.assertEqual(k("ON-MARKET TRADE Example: on-market trade, off-market trade, exercise of options", 1, 0),
                         "on_market_buy")
        self.assertEqual(k("On-market sale of an indirect holding in: and trade, off-market trade, 60,109 shares", 0, 1),
                         "on_market_sale")
        f = {"nature": "1. Application for units 2. On-market sale",
             "consideration": "1. 1,000 units in Sample Fund 2. 95,844 units in Other Fund - Active ETF (ASX: OPPT)"}
        self.assertEqual(directors.settle_on_market("on_market_sale", f, 0, 0, [], "SBK")[0], "other_security")

    def test_layout_date_and_price_float_above_their_labels(self):
        r = directors.parse_notice(self.text("3y-TEST-LAYOUT-FLOAT.txt"), D(2026, 10, 2), "SEN", "K")[0]
        self.assertEqual(r["kind"], "on_market_buy")
        self.assertEqual(r["date_of_change"], "2026-10-02")
        self.assertEqual(r["acquired"], 5000)
        self.assertEqual(r["value_aud"], 40617.26)

    def test_layout_swapped_boxes_follow_the_holding(self):
        r = directors.parse_notice(self.text("3y-TEST-LAYOUT-SWAP.txt"), D(2026, 12, 2), "SLB", "K")[0]
        self.assertEqual(r["kind"], "on_market_buy")       # 4,000 -> 6,000 held: a buy, not a sale
        self.assertEqual((r["acquired"], r["disposed"]), (2000, 0))
        self.assertEqual(r["value_aud"], 33800.0)

    def test_second_part_1_block_is_its_own_row(self):
        rows = directors.parse_notice(self.text("3y-TEST-TWO-BLOCKS.txt"), D(2026, 11, 23), "SHL", "K")
        sale = [r for r in rows if r["kind"] == "on_market_sale"]
        self.assertEqual(len(sale), 1)
        self.assertEqual(sale[0]["director"], "Daniel Sample")
        self.assertEqual(sale[0]["disposed"], 141000)
        self.assertEqual(sale[0]["value_aud"], 740250.0)
        self.assertEqual(sale[0]["date_of_change"], "2026-11-20")

    def test_transfer_between_own_holdings_is_not_a_sale(self):
        r = directors.parse_notice(self.text("3y-TEST-OWN-TRANSFER.txt"), D(2026, 12, 7), "SSW", "K")[0]
        self.assertEqual(r["kind"], "off_market")
        self.assertEqual(r["signal"], "-")

    def test_scan_and_summary(self):
        rc, out, err = quiet(directors.main, ["--dir", self.dir, "--offline", FIX, "--now", "2026-12-07T08:30:00+11:00",
                                              "scan", "--codes", "BHP", "SBK", "--read", "--days", "30"])
        self.assertEqual(rc, 0, err)
        self.assertIn("NEW 3Y  BHP", out)
        self.assertNotIn("CFO Update", out)
        st = self.read("state/directors.json")
        self.assertEqual(len(st["rows"]), 3)
        summ = directors.summarise(st["rows"], 90, "2026-12-07T08:30:00+11:00")
        by = {s["code"]: s for s in summ}
        self.assertEqual(by["BHP"]["buy_aud"], 91250.0)
        self.assertEqual(by["SBK"]["sell_aud"], 331000.0)
        rc, out, _ = quiet(directors.main, ["--dir", self.dir, "--offline", FIX, "scan", "--codes", "BHP"])
        self.assertIn("No new director notices", out)


# ------------------------------------------------------------------ analyst, universe, screener targets

class Analyst(TempDir):
    def test_aud_reporter(self):
        ts, (price, ccy, divs) = fund.fetch_one("WES", FIX)
        r = fund.metrics_for("WES", ts, 76.05, ccy, divs, 1.0, 100, "2026-12-07T08:30:00+11:00")
        self.assertEqual(r["revenue_growth_yoy"], 4.8)
        self.assertEqual(r["gross_margin"], 34.0)
        self.assertEqual(r["operating_margin"], 9.5)
        self.assertEqual(r["pe"], round(76.05 / 2.69, 1))
        self.assertEqual(r["dividends_ps_12m"], 2.06)
        self.assertEqual(r["dividend_yield"], round(100 * 2.06 / 76.05, 2))
        self.assertGreater(r["grossed_up_yield"], r["dividend_yield"])

    def test_usd_reporter_converted(self):
        ts, (price, ccy, divs) = fund.fetch_one("BHP", FIX)
        fx = fund.fx_rate("USD", FIX)
        r = fund.metrics_for("BHP", ts, price, ccy, divs, fx, None, "2026-12-07T08:30:00+11:00")
        self.assertEqual(r["reporting_currency"], "USD")
        self.assertAlmostEqual(r["eps_ttm"], 2.21 * 1.52, places=4)
        self.assertEqual(r["pe"], round(45.12 / (2.21 * 1.52), 1))
        self.assertIsNone(r["gross_margin"])
        self.assertTrue(any("USD" in n for n in r["notes"]))
        self.assertEqual(r["dividends_ps_12m"], 1.75)

    def test_cdi_ratio_divides_eps_before_pe(self):
        # ResMed: 10 ASX CDIs per NYSE share, so EPS per CDI is a tenth of EPS per share
        ts, (price, ccy, divs) = fund.fetch_one("BHP", FIX)
        fx = fund.fx_rate("USD", FIX)
        r = fund.metrics_for("BHP", ts, price, ccy, divs, fx, None, "2026-12-07T08:30:00+11:00", cdi=10)
        self.assertAlmostEqual(r["eps_ttm"], 2.21 * 1.52 / 10, places=4)
        self.assertEqual(r["pe"], round(45.12 / (2.21 * 1.52 / 10), 1))
        self.assertEqual(r["cdi_per_share"], 10)
        self.assertEqual(fund.CDI_PER_SHARE["RMD"], 10)
        self.assertEqual(fund.CDI_PER_SHARE["360"], 3)
        plain = fund.metrics_for("BHP", ts, price, ccy, divs, fx, None, "2026-12-07T08:30:00+11:00")
        self.assertNotIn("cdi_per_share", plain)

    def test_growth_needs_consecutive_years(self):
        def ts(years):
            return {
                "TotalRevenue": [(d, r, "AUD") for d, r, _ in years],
                "NetIncome": [(d, n, "AUD") for d, _, n in years],
                "OrdinarySharesNumber": [(d, 100.0, "AUD") for d, _, _ in years],
            }
        gap = fund.metrics_for("ZZZ", ts([("2024-06-30", 200.0, 20.0), ("2026-06-30", 800.0, 200.0)]))
        self.assertIsNone(gap["revenue_growth_yoy"])        # FY24 -> FY26 is two years, not year on year
        self.assertIsNone(gap["net_income_growth_yoy"])
        self.assertIsNone(gap["eps_growth_yoy"])
        self.assertTrue(any("year before" in n for n in gap["notes"]))
        ok = fund.metrics_for("ZZZ", ts([("2024-06-30", 200.0, 20.0), ("2025-06-30", 400.0, 100.0),
                                         ("2026-06-30", 800.0, 200.0)]))
        self.assertEqual(ok["revenue_growth_yoy"], 100.0)
        self.assertEqual(ok["net_income_growth_yoy"], 100.0)
        self.assertEqual(ok["eps_growth_yoy"], 100.0)
        self.assertFalse(any("year before" in n for n in ok["notes"]))

    def test_operating_revenue_when_total_revenue_missing(self):
        years = [("2025-06-30", 1647.0, 300.0), ("2026-06-30", 2349.0, 600.0)]
        ts = {
            "OperatingRevenue": [(d, r, "AUD") for d, r, _ in years],
            "NetIncome": [(d, n, "AUD") for d, _, n in years],
            "OrdinarySharesNumber": [(d, 100.0, "AUD") for d, _, _ in years],
        }
        r = fund.metrics_for("ZZZ", ts)
        self.assertEqual(r["revenue"], 2349.0)
        self.assertEqual(r["revenue_growth_yoy"], 42.6)
        self.assertEqual(r["period_end"], "2026-06-30")
        self.assertTrue(any("operating revenue" in n for n in r["notes"]))
        self.assertFalse(any("no annual financials" in n for n in r["notes"]))
        ts["TotalRevenue"] = [("2025-06-30", 1000.0, "AUD"), ("2026-06-30", 1100.0, "AUD")]
        both = fund.metrics_for("ZZZ", ts)
        self.assertEqual(both["revenue"], 1100.0)                # TotalRevenue still wins when sent
        no_rev = fund.metrics_for("ZZZ", {"NetIncome": ts["NetIncome"]})
        self.assertEqual(no_rev["period_end"], "2026-06-30")     # dated from net income

    def test_metrics_file_keeps_director_columns(self):
        self.write("metrics.json", {"companies": [{"code": "WES", "ticker": "WES", "directors_buying_90d": 2}]})
        rc, _, err = quiet(fund.main, ["--dir", self.dir, "--offline", FIX, "--metrics", "WES", "BHP"])
        self.assertEqual(rc, 0, err)
        rows = {c["code"]: c for c in self.read("metrics.json")["companies"]}
        self.assertEqual(rows["WES"]["directors_buying_90d"], 2)
        self.assertIn("BHP", rows)

    def test_universe(self):
        rows = universe.build(3, {"NEM"}, FIX)
        self.assertEqual([r["code"] for r in rows], ["CBA", "BHP", "WBC"])

    def test_targets_from_shortlist(self):
        sl = {"name": "t", "passed": [{"ticker": "WES", "score": 0.9}, {"ticker": "CBA", "score": 0.3},
                                      {"ticker": "BHP", "score": 0.6}]}
        w = targets.finish(*targets.from_shortlist(sl, 3, False))
        self.assertEqual(sum(x["weight"] for x in w), 100.0)
        w2 = {x["code"]: x["weight"] for x in targets.finish(*targets.from_shortlist(sl, 3, True))}
        self.assertEqual(w2["WES"], 50.0)


# ------------------------------------------------------------------ budget, risk, tickets

PRICES = {"BHP": 45.12, "CSL": 241.30, "WES": 76.05, "CBA": 172.40, "PLS": 1.875}


class Budget(unittest.TestCase):
    def test_size(self):
        res = size.size({"BHP": 30, "CSL": 25, "WES": 25, "CBA": 15, "PLS": 5}, PRICES, 8000, {})
        self.assertEqual(res["cash_buffer"], 800)
        codes = [o["code"] for o in res["orders"]]
        self.assertNotIn("PLS", codes)                       # under the A$500 first parcel
        for o in res["orders"]:
            self.assertIsInstance(o["qty"], int)
            self.assertGreaterEqual(o["est_value"], 500)
            self.assertLessEqual(o["est_value"], 2000 + 1e-6)  # 25% of 8000
            self.assertTrue(A.on_tick(float(o["limit_price"])))
        self.assertLessEqual(res["spent"], res["invest"] + 1e-6)
        self.assertLess(res["left_idle"], 100)

    def test_small_budget_explains_idle_money(self):
        res = size.size({"BHP": 50, "CSL": 50}, PRICES, 1500, {})
        self.assertTrue(any("left idle" in n for n in res["notes"]))

    def test_top_up_needs_no_first_parcel(self):
        res = size.size({"BHP": 50, "WES": 50}, PRICES, 1200, {"min_order_aud": 100, "max_position_pct": 50},
                        held={"BHP": 10, "WES": 5})
        self.assertEqual(len(res["orders"]), 2)


class RiskAndTickets(TempDir):
    def setUp(self):
        super().setUp()
        self.write("config.json", {"budget": 8000})
        self.write("prices.json", {"as_of": "2026-12-07T10:30:00+11:00", "prices": PRICES})
        self.write("portfolio.json", {"cash": 8000.0, "positions": []})
        self.now = "2026-12-07T11:00:00+11:00"

    def orders(self, lst):
        self.write("orders.json", {"orders": lst})

    def test_pass_and_blocks(self):
        good = {"code": "BHP", "side": "buy", "qty": 44, "type": "limit", "limit_price": "45.34"}
        res = risk.check([good, dict(good, type="market"), dict(good, limit_price="45.345"),
                          dict(good, limit_price="49.00"), {"code": "CSL", "side": "sell", "qty": 1, "type": "limit",
                                                             "limit_price": "240.00"},
                          dict(good, qty=200), dict(good, code="PLS", qty=100, limit_price="1.880")],
                         {"budget": 8000}, {"cash": 8000.0, "positions": []}, PRICES, self.now)
        r = [x["result"] for x in res["results"]]
        self.assertEqual(r, ["PASS", "BLOCK", "BLOCK", "BLOCK", "BLOCK", "BLOCK", "BLOCK"])
        why = " ".join(" ".join(x["why"]) for x in res["results"])
        for frag in ("market orders are off", "price step", "from the last price", "no short selling",
                     "over your", "A$500 minimum"):
            self.assertIn(frag, why)

    def test_cash_buffer(self):
        res = risk.check([{"code": "CSL", "side": "buy", "qty": 31, "type": "limit", "limit_price": "242.50"}],
                         {"budget": 8000, "max_order_aud": 10000, "max_position_pct": 100},
                         {"cash": 8000.0, "positions": []}, PRICES, self.now)
        self.assertIn("cash buffer", " ".join(res["results"][0]["why"]))

    def test_ticket_flow(self):
        o = {"code": "BHP", "side": "buy", "qty": 44, "type": "limit", "limit_price": "45.34", "expiry": "day"}
        self.orders([o])
        # not ready before risk
        rc, _, err = quiet(ticket.main, ["--dir", self.dir, "--now", self.now, "approve", "--index", "1", "--reply", "yes"])
        self.assertEqual(rc, 1)
        rc, _, _ = quiet(risk.main, ["--dir", self.dir, "--now", self.now])
        self.assertEqual(rc, 0)
        rc, out, _ = quiet(ticket.main, ["--dir", self.dir, "--now", self.now, "show"])
        self.assertIn("READY: needs your yes", out)
        self.assertIn("At limit", out)
        self.assertIn("settles 2026-12-09", out)
        for bad in ("no", "yes but wait", "yes buy 40 BHP", "yes CBA"):
            rc, _, _ = quiet(ticket.main, ["--dir", self.dir, "--now", self.now, "approve", "--index", "1", "--reply", bad])
            self.assertEqual(rc, 1, bad)
        rc, _, _ = quiet(ticket.main, ["--dir", self.dir, "--now", self.now, "approve", "--index", "1",
                                       "--reply", "Yes, buy 44 BHP"])
        self.assertEqual(rc, 0)
        rc, _, err = quiet(ticket.main, ["--dir", self.dir, "--now", self.now, "record", "--index", "1", "--qty", "44",
                                         "--price", "45.30", "--brokerage", "10", "--date", "2026-12-07"])
        self.assertEqual(rc, 0, err)
        pf = self.read("portfolio.json")
        lot = pf["positions"][0]["lots"][0]
        self.assertEqual(lot["cost"], round(44 * 45.30 + 10, 2))
        self.assertEqual(pf["cash"], round(8000 - 44 * 45.30 - 10, 2))

    def test_sell_records_parcels(self):
        self.write("portfolio.json", {"cash": 0, "positions": [{"code": "WES", "shares": 30, "lots": [
            {"id": "WES-1", "date": "2025-01-10", "shares": 10, "cost": 600.0},
            {"id": "WES-2", "date": "2026-09-01", "shares": 20, "cost": 1500.0}]}]})
        self.orders([{"code": "WES", "side": "sell", "qty": 20, "type": "limit", "limit_price": "75.70"}])
        rc, _, err = quiet(ticket.main, ["--dir", self.dir, "--now", self.now, "record", "--index", "1", "--qty", "20",
                                         "--price", "76.00", "--brokerage", "10", "--parcels", "WES-1:10,WES-2:10"])
        self.assertEqual(rc, 0, err)
        pf = self.read("portfolio.json")
        self.assertEqual(pf["positions"][0]["shares"], 10)
        self.assertEqual(pf["sales"][0]["proceeds"], 1510.0)
        self.assertEqual([p["cost"] for p in pf["sales"][0]["parcels"]], [600.0, 750.0])


# ------------------------------------------------------------------ tax

class Tax(TempDir):
    def test_net_capital_gain_ordering(self):
        rows = [{"gain": 1000, "discountable": True}, {"gain": 400, "discountable": False},
                {"gain": -600, "discountable": False}]
        r = cgt.net_capital_gain(rows)
        # loss 600 -> 400 non-discount first, 200 off the discount gain; (1000-200)*50% = 400
        self.assertEqual(r["net_capital_gain"], 400.0)
        self.assertEqual(r["loss_to_carry_forward"], 0)
        r2 = cgt.net_capital_gain([{"gain": -300, "discountable": False}], carried_losses=100)
        self.assertEqual(r2["loss_to_carry_forward"], 400)

    def test_realised_discount_boundary(self):
        pf = {"positions": [], "sales": [
            {"code": "X", "date": "2026-07-02", "shares": 10, "proceeds": 2000.0,
             "parcels": [{"id": "X-1", "date": "2025-07-02", "shares": 10, "cost": 1000.0}]},
            {"code": "X", "date": "2026-07-03", "shares": 10, "proceeds": 2000.0,
             "parcels": [{"id": "X-2", "date": "2025-07-02", "shares": 10, "cost": 1000.0}]}]}
        rows = cgt.realised(pf, "2026-27")
        self.assertEqual([r["discountable"] for r in rows], [False, True])

    def test_plan_least_tax(self):
        lots = [{"id": "B-1", "date": "2024-01-10", "shares": 20, "cost": 600.0},
                {"id": "B-2", "date": "2026-10-01", "shares": 20, "cost": 900.0}]
        res = cgt.plan_sale(lots, 20, 46.0, D(2026, 12, 7))
        self.assertEqual(res["oldest_first"]["taxable_after_discount"], round((920 - 600) * 0.5, 2))
        self.assertEqual(res["newest_first"]["taxable_after_discount"], 20.0)
        self.assertEqual(res["least_tax"]["spec"], "B-2:20")

    def test_cli(self):
        self.write("portfolio.json", {"cash": 0, "positions": [{"code": "BHP", "shares": 40, "lots": [
            {"id": "BHP-1", "date": "2026-02-01", "shares": 20, "cost": 1100.0},
            {"id": "BHP-2", "date": "2026-11-20", "shares": 20, "cost": 880.0}]}]})
        self.write("prices.json", {"prices": PRICES})
        for args in (["holdings"], ["harvest", "--min-loss", "50"], ["soon", "--days", "90"],
                     ["plan", "--code", "BHP", "--qty", "25"], ["report"],
                     ["franking", "--code", "BHP", "--ex-date", "2027-03-05"]):
            rc, out, err = quiet(cgt.main, ["--dir", self.dir, "--now", "2026-12-07T09:00:00+11:00"] + args)
            self.assertEqual(rc, 0, (args, err))
        rc, out, _ = quiet(cgt.main, ["--dir", self.dir, "--now", "2026-12-07T09:00:00+11:00", "harvest", "--min-loss", "50"])
        self.assertIn("BHP-1", out)
        self.assertIn("2027-06-30", out)


# ------------------------------------------------------------------ rebalance

class Rebalance(unittest.TestCase):
    def test_drift(self):
        pf = {"cash": 1000.0, "positions": [
            {"code": "BHP", "shares": 100, "lots": [{"id": "BHP-1", "date": "2026-09-01", "shares": 100, "cost": 4000}]},
            {"code": "WES", "shares": 20, "lots": []},
            {"code": "PLS", "shares": 400, "lots": []}]}
        res = reb.plan(pf, PRICES, {"BHP": 50, "WES": 50}, {"max_position_pct": 60}, 5, D(2026, 12, 7))
        acts = {r["code"]: r["action"] for r in res["rows"]}
        self.assertTrue(acts["PLS"].startswith("sell all"))
        sells = [o for o in res["orders"] if o["side"] == "sell"]
        buys = [o for o in res["orders"] if o["side"] == "buy"]
        self.assertTrue(any(o["code"] == "PLS" and o["qty"] == 400 for o in sells))
        self.assertTrue(any(o["code"] == "WES" for o in buys))
        bhp = [o for o in sells if o["code"] == "BHP"]
        if bhp:
            self.assertIn("under 12 months", bhp[0]["cgt"])


# ------------------------------------------------------------------ the pack itself

class Pack(unittest.TestCase):
    def test_skill_folders(self):
        lib = A.read_text(os.path.join(ROOT, "common", "asxlib.py"))
        folders = sorted(f for f in os.listdir(ROOT) if f.startswith("asx-"))
        self.assertEqual(len(folders), 10)
        for f in folders:
            md = A.read_text(os.path.join(ROOT, f, "SKILL.md"))
            self.assertTrue(md.startswith("---\nname: %s\n" % f), f)
            self.assertIn("description:", md.split("---")[1])
            if os.path.exists(os.path.join(ROOT, f, "asxlib.py")):
                self.assertEqual(A.read_text(os.path.join(ROOT, f, "asxlib.py")), lib,
                                 "%s/asxlib.py is stale: run build.py" % f)

    def test_help_runs(self):
        for folder, name in (("asx-alerts", "alerts"), ("asx-news", "news"), ("asx-directors", "directors"),
                             ("asx-analyst", "fundamentals"), ("asx-screener", "universe"), ("asx-screener", "targets"),
                             ("asx-budget", "size"), ("asx-risk", "check"), ("asx-commsec", "ticket"),
                             ("asx-tax", "cgt"), ("asx-rebalance", "rebalance")):
            mod = load(folder, name)
            with self.assertRaises(SystemExit) as cm:
                quiet(mod.main, ["--help"])
            self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
