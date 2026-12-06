"""Shared helpers for the ASX trader skills. Standard library only.

A copy of this file sits in every skill folder so each folder works on its own.
Edit common/asxlib.py and run `python3 build.py` to copy it out again.

Covers:
  * Sydney time (AEST/AEDT) without needing tzdata, so it works on Windows too
  * the ASX Trade calendar for 2026 and 2027 (holidays, 2:10 pm early closes)
  * ASX cash-market session phases (pre-open, opening auction, open, pre-CSPA,
    closing auction, post close)
  * business days, T+2 settlement, the 5-business-day Appendix 3Y deadline
  * CommSec brokerage (standard online rates, CDIA settled)
  * Australian financial years (1 July to 30 June)
  * a polite HTTP getter and JSON file helpers
"""

import datetime as dt
import gzip
import json
import os
import time
import urllib.error
import urllib.request

# ------------------------------------------------------------------ time

UTC = dt.timezone.utc
AEST = dt.timezone(dt.timedelta(hours=10), "AEST")
AEDT = dt.timezone(dt.timedelta(hours=11), "AEDT")


def _first_sunday(year, month):
    d = dt.date(year, month, 1)
    return d + dt.timedelta(days=(6 - d.weekday()) % 7)


def sydney_offset(utc_dt):
    """AEDT (UTC+11) from 2 am on the first Sunday of October to 3 am on the
    first Sunday of April; AEST (UTC+10) otherwise. Rule in force since 2008."""
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=UTC)
    u = utc_dt.astimezone(UTC).replace(tzinfo=None)
    y = u.year
    # DST ends: 3:00 AEDT = 16:00 UTC the Saturday before the first Sunday of April
    end = dt.datetime.combine(_first_sunday(y, 4), dt.time(3)) - dt.timedelta(hours=11)
    # DST starts: 2:00 AEST = 16:00 UTC the Saturday before the first Sunday of October
    start = dt.datetime.combine(_first_sunday(y, 10), dt.time(2)) - dt.timedelta(hours=10)
    return AEDT if (u < end or u >= start) else AEST


def now_sydney(now=None):
    """Current time in Sydney (aware). `now` may be an aware datetime or an ISO string."""
    if now is None:
        now = dt.datetime.now(UTC)
    elif isinstance(now, str):
        now = parse_dt(now)
    if now.tzinfo is None:
        raise ValueError("pass an aware time, e.g. 2026-12-07T10:30:00+11:00")
    return now.astimezone(sydney_offset(now))


def sydney(date, hh, mm=0, ss=0):
    """An aware datetime for a Sydney wall-clock time on `date`."""
    naive = dt.datetime.combine(date, dt.time(hh, mm, ss))
    guess = naive.replace(tzinfo=AEST)
    tz = sydney_offset(guess)
    return naive.replace(tzinfo=tz)


def parse_dt(s):
    s = s.strip().replace("Z", "+00:00")
    d = dt.datetime.fromisoformat(s)
    return d


def parse_date(s):
    if isinstance(s, dt.date) and not isinstance(s, dt.datetime):
        return s
    if isinstance(s, dt.datetime):
        return s.date()
    return dt.date.fromisoformat(str(s)[:10])


# ------------------------------------------------------------------ ASX calendar

# Source: ASX Trade calendar, asx.com.au (checked 2026-12-07). ASX may change these.
HOLIDAYS = {
    "2026-01-01": "New Year's Day",
    "2026-01-26": "Australia Day",
    "2026-04-03": "Good Friday",
    "2026-04-06": "Easter Monday",
    "2026-06-08": "King's Birthday",
    "2026-12-25": "Christmas Day",
    "2026-12-28": "Boxing Day (substitute)",
    "2027-01-01": "New Year's Day",
    "2027-01-26": "Australia Day",
    "2027-03-26": "Good Friday",
    "2027-03-29": "Easter Monday",
    "2027-06-14": "King's Birthday",
    "2027-12-27": "Christmas Day (substitute)",
    "2027-12-28": "Boxing Day (substitute)",
}
# Normal trading ceases at 14:10 Sydney time on these days.
EARLY_CLOSES = {
    "2026-12-24": "Last business day before Christmas",
    "2026-12-31": "Last business day of the year",
    "2027-12-24": "Last business day before Christmas",
    "2027-12-31": "Last business day of the year",
}
CALENDAR_YEARS = (2026, 2027)


class CalendarError(Exception):
    pass


def _check_year(d):
    if d.year not in CALENDAR_YEARS:
        raise CalendarError(
            "The ASX calendar in asxlib.py covers %s only; add %d's holidays from "
            "asx.com.au (ASX Trade calendar) first." % (" and ".join(map(str, CALENDAR_YEARS)), d.year))


def is_trading_day(d):
    d = parse_date(d)
    _check_year(d)
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS


def holiday_name(d):
    return HOLIDAYS.get(parse_date(d).isoformat())


def add_business_days(d, n):
    d = parse_date(d)
    step = 1 if n >= 0 else -1
    left = abs(n)
    while left:
        d += dt.timedelta(days=step)
        if is_trading_day(d):
            left -= 1
    return d


def business_days_between(a, b):
    """Business days after `a` up to and including `b` (0 when b <= a)."""
    a, b = parse_date(a), parse_date(b)
    n, d = 0, a
    while d < b:
        d += dt.timedelta(days=1)
        if is_trading_day(d):
            n += 1
    return n


def settlement_date(trade_date):
    """ASX settles T+2 business days."""
    return add_business_days(trade_date, 2)


def next_trading_day(d, include_today=False):
    d = parse_date(d)
    if include_today and is_trading_day(d):
        return d
    d += dt.timedelta(days=1)
    while not is_trading_day(d):
        d += dt.timedelta(days=1)
    return d


# Session phases, Sydney time, for ASX equities since the single open (23 June 2025).
# Times marked * are randomised by ASX by up to 15-60 seconds.
PHASES = [
    ((7, 0), "pre_open", "Pre-open: orders can be entered, amended and cancelled; nothing trades"),
    ((9, 59), "opening_auction", "Opening auction (~9:59): the opening price is set; cancel only"),
    ((10, 0), "open", "Normal trading"),
    ((16, 0), "pre_cspa", "Pre-closing auction: orders can be entered or amended; nothing trades"),
    ((16, 10), "closing_auction", "Closing auction (~4:10-4:11): the closing price is set"),
    ((16, 11), "post_close", "Post close: trades only at the closing price, eligible stocks"),
    ((16, 22), "closed", "Closed"),
]
EARLY_PHASES = [
    ((7, 0), "pre_open", "Pre-open"),
    ((9, 59), "opening_auction", "Opening auction"),
    ((10, 0), "open", "Normal trading (early close today: 2:10 pm)"),
    # ASX publishes only "normal trading ceases at 14:10"; the closing auction
    # follows. Treat the afternoon as closed for new trading.
    ((14, 10), "pre_cspa", "Normal trading has ceased (early close day); closing auction follows"),
    ((15, 0), "closed", "Closed (early close day)"),
]


def close_time(d):
    d = parse_date(d)
    return (14, 10) if d.isoformat() in EARLY_CLOSES else (16, 0)


def phase(now=None):
    """(code, description) of the ASX session at `now` (default: right now)."""
    t = now_sydney(now)
    d = t.date()
    if not is_trading_day(d):
        why = holiday_name(d) or "weekend"
        return "closed", "Closed (%s)" % why
    table = EARLY_PHASES if d.isoformat() in EARLY_CLOSES else PHASES
    hm = (t.hour, t.minute)
    current = ("closed", "Closed (before pre-open)")
    for start, code, desc in table:
        if hm >= start:
            current = (code, desc)
    return current


def next_open(now=None):
    """Aware datetime of the next ~10:00 open (today's if it is still to come)."""
    t = now_sydney(now)
    d = t.date()
    if is_trading_day(d) and (t.hour, t.minute) < (10, 0):
        return sydney(d, 10)
    return sydney(next_trading_day(d), 10)


def clock(now=None):
    t = now_sydney(now)
    code, desc = phase(t)
    d = t.date()
    out = {
        "sydney_time": t.isoformat(timespec="seconds"),
        "phase": code,
        "status": desc,
        "trading_day": is_trading_day(d),
        "early_close": EARLY_CLOSES.get(d.isoformat()),
        "next_open": next_open(t).isoformat(timespec="minutes"),
    }
    if is_trading_day(d):
        hh, mm = close_time(d)
        out["close_today"] = sydney(d, hh, mm).isoformat(timespec="minutes")
    return out


# ------------------------------------------------------------------ CommSec brokerage

# CommSec standard online brokerage, Australian shares, settled to a CDIA
# (commbank.com.au, checked 2026-12-07). Promotions and other settlement
# methods differ: set "brokerage" in trader/config.json to override.
COMMSEC_TIERS = [
    (1000, 5.00),
    (3000, 10.00),
    (10000, 19.95),
    (25000, 29.95),
]
COMMSEC_PCT_OVER = 0.0012  # 0.12% over $25,000


def brokerage(value, config=None):
    """Brokerage in A$ for one order of `value` A$."""
    config = config or {}
    b = config.get("brokerage")
    if isinstance(b, (int, float)):
        return float(b)
    tiers = COMMSEC_TIERS
    pct = COMMSEC_PCT_OVER
    if isinstance(b, dict):
        tiers = [tuple(x) for x in b.get("tiers", tiers)]
        pct = b.get("pct_over", pct)
    for limit, fee in tiers:
        if value <= limit + 1e-9:
            return float(fee)
    return round(value * pct, 2)


MIN_FIRST_PARCEL = 500.0  # ASX minimum marketable parcel for a first purchase


def tick_size(price):
    """ASX equity price steps: 0.1c under 10c, 0.5c from 10c to under $2, 1c from $2."""
    if price < 0.10:
        return 0.001
    if price < 2.00:
        return 0.005
    return 0.01


def on_tick(price):
    t = tick_size(price)
    return abs(round(price / t) * t - price) < 1e-9


def limit_price(last, side, buffer_pct=0.5):
    """A limit price `buffer_pct` through the last price, snapped to a valid tick:
    rounded down for a buy (never pay more than the buffer), up for a sell."""
    import math
    raw = last * (1 + buffer_pct / 100.0) if side == "buy" else last * (1 - buffer_pct / 100.0)
    t = tick_size(raw)
    steps = math.floor(raw / t + 1e-9) if side == "buy" else math.ceil(raw / t - 1e-9)
    return round(steps * t, 3)


# ------------------------------------------------------------------ financial year

def fy_of(d):
    """'2026-27' for any date from 1 July 2026 to 30 June 2027."""
    d = parse_date(d)
    start = d.year if d.month >= 7 else d.year - 1
    return "%d-%02d" % (start, (start + 1) % 100)


def fy_bounds(fy):
    """(1 July, 30 June) for '2026-27'."""
    start = int(fy[:4])
    return dt.date(start, 7, 1), dt.date(start + 1, 6, 30)


def add_years(d, n):
    try:
        return d.replace(year=d.year + n)
    except ValueError:  # 29 February
        return d.replace(year=d.year + n, day=28)


def cgt_discount_date(acquired):
    """First disposal date that is eligible for the 50% CGT discount for an
    individual: the asset must be owned for at least 12 months, not counting
    the day it was acquired or the day it is disposed of."""
    return add_years(parse_date(acquired), 1) + dt.timedelta(days=1)


# ------------------------------------------------------------------ files

def trader_dir(base=None):
    return base or os.environ.get("TRADER_DIR") or "trader"


def path(name, base=None):
    return os.path.join(trader_dir(base), name)


def read_text(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def load_json(p, default=None):
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_json(p, data):
    d = os.path.dirname(p)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, p)


def load_config(base=None):
    return load_json(path("config.json", base), {}) or {}


def money(x, dp=2):
    if x is None:
        return "-"
    sign = "-" if x < 0 else ""
    s = "{:,.{}f}".format(abs(x), dp)
    if dp and s.endswith("." + "0" * dp):
        s = s[: -(dp + 1)]
    return sign + "A$" + s


def code(t):
    """Normalise a ticker to a bare ASX code: 'bhp.ax' -> 'BHP'."""
    t = str(t).strip().upper()
    for suf in (".AX", ".ASX", ":ASX"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    if t.startswith("ASX:"):
        t = t[4:]
    return t


def yahoo_symbol(t):
    return code(t) + ".AX"


# ------------------------------------------------------------------ http

USER_AGENT = "asx-trader-skill/1.0 (personal research; python urllib)"
_last = [0.0]


def http_get(url, accept="*/*", min_gap=0.5, timeout=30, retries=2, binary=False):
    """GET with a small gap between requests and a couple of retries."""
    wait = _last[0] + min_gap - time.time()
    if wait > 0:
        time.sleep(wait)
    err = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                _last[0] = time.time()
                return data if binary else data.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            err = e
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError as e:
            err = e
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise err


def http_json(url, **kw):
    return json.loads(http_get(url, accept="application/json", **kw))


# ------------------------------------------------------------------ ASX data endpoints

# The public backend of asx.com.au's own announcements pages. Personal use;
# keep it polite (one request every half second or slower).
ASX_API = "https://asx.api.markitdigital.com/asx-research/1.0"
ASX_FILE = ("https://cdn-api.markitdigital.com/apiman-gateway/ASX/asx-research/1.0/file/"
            "%s?access_token=83ff96335c2d45a094df02a206a39ff4")


def announcements_url(asx_code, count=None):
    u = "%s/companies/%s/announcements" % (ASX_API, code(asx_code).lower())
    if count:
        u += "?count=%d" % count
    return u


def announcement_pdf_url(document_key):
    return ASX_FILE % document_key


def parse_announcements(payload, asx_code=None):
    """Normalise the ASX announcements JSON into a list of dicts."""
    data = payload.get("data", payload) if isinstance(payload, dict) else {}
    sym = code(data.get("symbol") or asx_code or "")
    out = []
    for it in data.get("items") or []:
        key = it.get("documentKey") or ""
        out.append({
            "code": sym,
            "company": data.get("displayName"),
            "id": key,
            "date": it.get("date"),
            "headline": (it.get("headline") or "").strip(),
            "type": (it.get("announcementType") or "").strip(),
            "price_sensitive": bool(it.get("isPriceSensitive")),
            "url": it.get("url") or (announcement_pdf_url(key) if key else ""),
            "size": it.get("fileSize"),
        })
    return out
