---
name: asx-analyst
description: >-
  ASX Earnings Analyst. Pulls each company's latest full-year numbers
  (revenue, margins, net income, diluted EPS and their growth, ROE, debt to
  equity, free cash flow) and its dividends over the last year, works out
  P/E, earnings yield and dividend yield in A$ (converting US-dollar
  reporters such as BHP and RIO), adds franking if you give it, and writes
  trader/metrics.json for the screener. Use when the user says "how did CSL's
  results look", "analyse the earnings", "compare WES and COL", "is revenue
  growing", "what's the P/E", "dividend yield", "grossed-up yield", or "run
  the analyst on the ASX 200".
argument-hint: "[codes] [--universe]"
---

# asx-analyst

Australian companies report every six months: a half-year report
(Appendix 4D) and a full-year report (Appendix 4E), each due within two
months of the period end, so most land in February and August. This skill
lines up the full-year numbers and says plainly what changed.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/fundamentals.py" CSL WES COL         # table
python3 "${CLAUDE_SKILL_DIR}/fundamentals.py" --universe --metrics # ASX 200 -> trader/metrics.json (a few minutes)
python3 "${CLAUDE_SKILL_DIR}/fundamentals.py" --holdings --metrics
```

## What it reads and writes

- Yahoo Finance fundamentals (annual) and chart (price, dividends) for
  `CODE.AX`, plus the exchange rate for non-A$ reporters. Unofficial, free.
- `trader/franking.json` (yours, optional): `{"CBA": 100, "WES": 100}`.
- `trader/metrics.json` with `--metrics`: one row per company. Director
  columns from `/asx-directors` are kept.

## The rules

- **The company's own report is the record.** These numbers are a fast,
  unofficial summary. Before saying "profit rose 12%", open the 4D or 4E
  (find it with `/asx-news --codes X --all`) and check it, including
  underlying versus statutory profit, which ASX companies both report.
- **Currency.** BHP, RIO, and others report in US dollars. The row says so;
  EPS is converted to A$ before any P/E.
- **Banks and insurers** have no gross margin (blank, not zero) and carry
  large debt by design: debt to equity is not meaningful for them.
- **Dividends** are cash per share paid in the last 12 months. Franking
  credits add to the yield for Australian residents: grossed-up yield =
  yield x (1 + franking% x 30/70).
- **No predictions.** Report what was filed.

## Steps

1. Run it for the codes the user asked about (or `--universe --metrics`).
2. For each: what changed year on year, the margins, the balance sheet,
   the valuation, and any notes (currency, missing lines).
3. Offer `/asx-screener` next to filter and rank, or `/asx-news` to read
   the results announcement itself.

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Nothing in this pack places an order. The user places every order themselves in CommSec.
- Data comes from free public endpoints (unofficial and delayed). Check anything that matters before acting.
