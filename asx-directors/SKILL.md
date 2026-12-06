---
name: asx-directors
description: >-
  ASX Director Trades. Reads every Appendix 3Y "Change of Director's Interest
  Notice" for the codes you watch (or the whole ASX 200), turns each PDF into
  clean rows (director, date, on-market buy or sale, shares, A$ value, average
  price, days to lodge) and separates real on-market buying and selling from
  option exercises, plan issues, rights vesting and DRP shares. Summarises
  net director buying per stock and flags clusters (two or more directors
  buying). Use when the user says "director buying", "insider buying ASX",
  "Appendix 3Y", "who's buying their own shares", "director trades on BHP",
  "any directors selling", or "run the directors scan".
argument-hint: "[codes] [--days N]"
---

# asx-directors

The Australian replacement for "copy an investor" and "Congress trades".
Company directors know their business better than anyone, and when one
buys shares **on-market with their own money** the market must be told:
ASX Listing Rule 3.19A.2 gives the company 5 business days to lodge an
Appendix 3Y. This skill reads those notices as they post.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/directors.py" scan --codes BHP CBA WES --read     # new 3Ys, read and parsed
python3 "${CLAUDE_SKILL_DIR}/directors.py" scan --universe --read --days 14    # whole ASX 200 (about 2 minutes)
python3 "${CLAUDE_SKILL_DIR}/directors.py" read 2924-03170541-3A708206 --code BHP --lodged 2026-12-03
python3 "${CLAUDE_SKILL_DIR}/directors.py" summary --days 90                   # net on-market buying by code
python3 "${CLAUDE_SKILL_DIR}/directors.py" summary --days 90 --merge-metrics   # add to trader/metrics.json for the screener
```

`--universe` needs `trader/universe.json` (asx-screener: `universe.py build`).
Reading PDFs needs `pdftotext` (poppler: `brew install poppler`, or
`apt install poppler-utils`). Without it, open the PDF link and read it.

## What it reads and writes

| file | what |
| --- | --- |
| ASX announcements (asx.com.au's backend) | each code's latest announcements; 3Ys picked by headline |
| the notice PDF | parsed with pdftotext |
| `trader/state/directors.json` | notices already seen (each alerts once) and every parsed row |
| `trader/metrics.json` | `director_net_buy_aud_90d`, `directors_buying_90d` with `--merge-metrics` |

## How to read a row

| kind | meaning | signal |
| --- | --- | --- |
| `on_market_buy` | bought on the ASX with their own money | **BUY** |
| `on_market_sale` | sold on the ASX | **SELL** (often tax, diversification or a house: weaker than a buy) |
| `exercise_or_vesting` | options exercised, performance rights vested | none: part of pay |
| `plan_issue` | shares granted under an incentive plan | none |
| `drp` | dividend reinvestment | none |
| `capital_raising` | took up a placement, SPP or entitlement offer | weak |
| `off_market` | transfer between their own entities (even one done "via an on-market sale"), gift | none |
| `other_security` | the on-market trade was in another security listed on the same notice (a fund's units, say) | none |

Shares bought on-market *to satisfy an incentive award* are `plan_issue`:
the company paid, not the director.

## The rules

- **Only on-market trades are signals.** Say so every time a notice is
  something else. Never call a vesting or a plan issue "director buying".
- **Check the PDF when a row says CHECK.** The form is free text: several
  holders, several dates and odd layouts happen. The PDF is the record.
  Quote the director's name, date, shares and value from it.
- **The printed form says "Example: on-market trade..." under every Nature
  of change.** The parser strips that line; read past it yourself too.
- **Say how fresh it is.** A notice can arrive up to 5 business days after
  the trade (`lag_business_days`); late ones are flagged.
- **Clusters matter more than one trade.** Two or more directors buying in
  the same stock within weeks is the pattern worth flagging; one director
  buying A$20,000 of a A$50bn company is not.
- **No predictions.** Report what was filed. Directors can be wrong, and
  they cannot trade in blackout periods, so silence means little.

## Steps

1. Run `scan` with the user's codes (or `--universe`) and `--read`.
2. For each BUY or SELL: director, stock, date, shares, value, average
   price and whether others did the same. Mark anything with CHECK and read
   that PDF before reporting it.
3. Run `summary --days 90` for the bigger picture; offer `--merge-metrics`
   so the screener can rank on it.
4. If the user wants to act, hand over to `/asx-analyst` (look at the
   numbers first), then `/asx-budget` and `/asx-risk`.

Schedule it after the close each trading day (around 6 pm Sydney time) to
catch the day's notices.

## Safety

- Education and tooling, not financial or tax advice. Nothing here predicts prices or promises returns.
- Nothing in this pack places an order. CommSec has no connection to Claude: the user places every order
  themselves in CommSec after asx-risk passed that exact order today and they typed an explicit yes for it.
- Data comes from free public endpoints (the ASX's own announcements backend and Yahoo Finance, both
  unofficial and delayed). Check anything that matters before acting.
