# ASX trader skills

Ten Claude skills for trading ASX shares through CommSec. They read the
ASX's own announcements, track director buying, keep the market clock, screen
the ASX 200, size trades to your budget, check every order against your
limits, prepare CommSec tickets, and do the Australian CGT and franking
arithmetic. **Nothing in this pack can place an order.** You place every
trade yourself in CommSec.

Adapted from [trader-skill](https://github.com/Jakeschincariol/trader-skill)
by Jake Schincariol (MIT). The US-only parts (SEC 13F, Congress trades,
Alpaca, US wash-sale rules, NYSE hours) are replaced with ASX equivalents.

## The ten

| command | job | what it does |
| --- | --- | --- |
| `/asx-directors` | Director trades | Reads Appendix 3Y notices and separates real on-market buying and selling from option exercises, plan issues and DRP. Flags clusters. |
| `/asx-news` | News monitor | ASX announcements (price-sensitive flag, PDF) and headlines for your codes, new items only, tagged. |
| `/asx-alerts` | Timing and alerts | ASX phases in Sydney time, 2026-27 holidays and early closes, T+2, reporting seasons, 30 June; delayed quotes; price alerts. |
| `/asx-analyst` | Fundamentals | Full-year growth, margins, ROE, debt, P/E and dividend yield in A$ (converts US-dollar reporters). |
| `/asx-screener` | Screener | Builds the ASX 200 list, screens it on your rules, ranks what passes, writes target weights. |
| `/asx-budget` | Budget | Whole shares, limit prices on valid ASX price steps, CommSec brokerage, A$500 first parcel, cash buffer, cap per stock. |
| `/asx-risk` | Risk limits | PASS or BLOCK every order against your limits. |
| `/asx-commsec` | Order tickets | The exact ticket to enter in CommSec, your recorded yes, and the fill from your contract note. |
| `/asx-tax` | CGT and franking | Parcels, cost base, 12-month discount dates, net capital gain by financial year, loss harvesting, least-tax parcels, the 45-day rule. |
| `/asx-rebalance` | Rebalancer | Back to target weights when you drift past a band, with the CGT cost of each sell. |

## How they fit together

Everything lands in a `trader/` folder in your project:

```
universe -> analyst (+ directors) -> screener -> targets -> budget -> risk -> commsec   (pick shares)
news / directors / alerts                                                               (watch, on a schedule)
rebalance / tax -> risk -> commsec                                                      (maintain)
```

Example, A$10,000:

1. `/asx-screener` "build the ASX 200 universe", then `/asx-analyst --universe --metrics`.
2. `/asx-directors` "scan the ASX 200 for director buying over 90 days" and merge it into the metrics.
3. `/asx-screener` with your rules, top 5, equal weight -> `trader/targets.json`.
4. `/asx-alerts` "get prices for my targets", then `/asx-budget` "I have $10,000".
5. `/asx-risk` checks each order. `/asx-commsec` shows the ticket; you say yes,
   place it in CommSec, and give Claude the contract note to record.
6. On a schedule: `/asx-news` before the open and after the close,
   `/asx-directors` after the close, `/asx-alerts check` during the day.
7. Before any sale and before 30 June: `/asx-tax`.

## Install

Claude Code, as a plugin from a folder or your own GitHub copy:

```
/plugin marketplace add ./asx-trader
/plugin install asx-trader@asx-trader
```

Or copy the skill folders: `cp -r asx-trader/asx-* ~/.claude/skills/`.

Needs Python 3.8+ and nothing to pip install. Reading director notice PDFs
needs `pdftotext` (macOS: `brew install poppler`; Windows: install poppler and
add it to PATH). The tools reach `asx.api.markitdigital.com`,
`cdn-api.markitdigital.com`, `query1/query2.finance.yahoo.com` and
`feeds.finance.yahoo.com`, so they need normal internet access.

Run the offline tests: `python3 -m unittest discover -s tests -v`.
If you edit `common/asxlib.py`, run `python3 build.py` to copy it into each skill.

## Fine print

**Not financial or tax advice.** This is software that reads public data and
does arithmetic. It does not know your situation and cannot see the future.
You can lose money.

**No order is placed by Claude.** CommSec has no connection Claude can use.
`/asx-risk` must pass the exact order today and you must type a clear yes for
it before a ticket is shown as approved; then you enter it in CommSec yourself.
Limit orders only by default. No margin, options, warrants or short selling.

**Data.** Announcements come from the backend of asx.com.au's own pages;
quotes, fundamentals and headlines from Yahoo Finance's unofficial endpoints,
delayed about 20 minutes. Either can change without notice. For personal use;
the tools pause between requests. Check anything that matters in CommSec or in
the company's own announcement.

**ASX 200.** S&P's constituent list is paid data. The universe here is the
largest ASX companies by market cap, which tracks the S&P/ASX 200 closely, not
exactly. Apply S&P's quarterly changes with `universe.py add/remove`.

**Calendar.** ASX holidays and early closes are built in for 2026 and 2027
(from the ASX Trade calendar). Add later years in `common/asxlib.py`.

**Brokerage.** CommSec standard online rates settled to a CDIA, as published
on 7 December 2026. Promotions and other settlement methods differ: set
`brokerage` in `trader/config.json`.

**Tax.** Individual Australian resident rules: 12-month 50% discount, losses
before the discount, 1 July to 30 June years, the 45-day franking rule and the
A$5,000 small shareholder exemption, and the ATO's view on wash sales
(TR 2008/1). SMSFs, companies and trusts differ. Your accountant decides.

MIT. See LICENSE.
