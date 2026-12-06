---
name: asx-rebalance
description: >-
  ASX Rebalancer. Compares the portfolio with its target weights, and when a
  holding drifts past your band proposes whole-share limit orders to bring it
  back: sells first (with a note on whether those parcels have passed 12
  months for the CGT discount), then buys from the proceeds and cash, keeping
  the cash buffer, skipping trades too small to be worth the brokerage, and
  selling in full anything no longer in the targets. Use when the user says
  "rebalance", "I've drifted", "bring it back to target", "top up the
  laggards", or "quarterly rebalance".
argument-hint: "[--band points]"
---

# asx-rebalance

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/rebalance.py"                   # drift table and proposed trades
python3 "${CLAUDE_SKILL_DIR}/rebalance.py" --band 3 --write  # -> trader/orders.json
```

Needs `trader/portfolio.json`, `trader/targets.json` and fresh prices
(`/asx-alerts quote --holdings --write`). Config keys: `band_pct` (default 5
percentage points), `min_trade_aud` (default 500), `cash_buffer_pct`,
`max_position_pct`, `limit_buffer_pct`.

## Steps

1. Show the drift table: value, now %, target %, drift, action.
2. For every proposed sell, run `/asx-tax plan --code X --qty N` and say
   what it costs in tax and whether waiting would cross the 12-month line.
   Often the cheapest rebalance is to buy the laggards with new money
   instead of selling the winners.
3. Sale proceeds settle T+2. Place the buys after the sells settle, or have
   the cash ready.
4. Hand the orders to `/asx-risk`, then `/asx-commsec`.

## Safety

- Education and tooling, not financial or tax advice.
- Nothing in this pack places an order. The user places every order themselves in CommSec.
