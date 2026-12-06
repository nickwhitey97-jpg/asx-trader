---
name: asx-budget
description: >-
  ASX Budget Manager. Sizes buy orders to your budget for CommSec: whole
  shares, limit prices on valid ASX price steps, CommSec brokerage built in,
  the A$500 minimum first parcel, a cash buffer and a cap on any one stock.
  Writes proposed orders to trader/orders.json; nothing is placed. Use when
  the user says "I have $10,000", "size my trades", "how many shares of each",
  "split my money", "keep 10% in cash", "no stock over 25%", "set my rules",
  or after the screener writes targets.
argument-hint: "[budget in A$]"
---

# asx-budget

Turns "these five stocks, these weights" into "buy exactly this many
shares at this limit price", inside rules the user sets once.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py"                                # targets + config + prices
python3 "${CLAUDE_SKILL_DIR}/size.py" --budget 10000 --write         # -> trader/orders.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --weights BHP=30,CSL=25,WES=25,CBA=20 --budget 8000
```

Needs prices: run `/asx-alerts quote --holdings --write` first.

## Step 1: set the rules once

If `trader/config.json` does not exist, copy `config.example.json` from this
folder and ask the user for each value in plain words:

- **budget**: how much money this is for. Only money they can afford to lose.
- **cash_buffer_pct**: how much stays in cash (default 10).
- **max_position_pct**: the most any one stock may be, % of the budget (default 25).
- **max_order_aud**: the biggest single order (default 5,000).
- **min_order_aud**: the smallest top-up of a stock already held (default 500).
- **limit_buffer_pct**: how far above the last price a buy limit sits (default 0.5).
- **brokerage**: leave out for CommSec's standard rates (A$5 to A$1,000,
  A$10 to A$3,000, A$19.95 to A$10,000, A$29.95 to A$25,000, then 0.12%,
  settled to a CDIA). A number (e.g. 0 during a promotion) overrides it.
- **blocked**: codes they never want to own.

## Step 2: size it, then show the user

The table: code, weight, shares, limit price, value, brokerage, total, which
hit the cap, which are new holdings, the cash buffer and anything left idle,
plus every note (dropped because under A$500, brokerage over 1% of the
order). Say where the weights came from. Then hand over to `/asx-risk`.

## Why the ASX rules matter here

- **A$500 minimum first parcel.** A first purchase of a stock must be worth
  at least A$500 (a "marketable parcel"). Top-ups can be smaller.
- **Whole shares.** CommSec buys whole shares only.
- **Brokerage drag.** A$5 on a A$500 order is 1%. Fewer, larger orders cost less.
- **Price steps.** ASX prices move in steps: 0.1c under 10c, 0.5c from 10c
  to under $2, 1c from $2. A limit off the step is rejected.

## What it never does

It never places, approves or schedules an order, never raises a limit on
its own, and never sizes margin, options or short positions. It never
guesses a price.

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Nothing in this pack places an order. The user places every order themselves in CommSec, after
  asx-risk passed that exact order today and they typed an explicit yes for it.
