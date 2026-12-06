---
name: asx-risk
description: >-
  ASX Risk Manager. Checks every proposed order against your limits before it
  can become a CommSec ticket: blocked codes, limit orders only, valid ASX
  price steps, limit price close to the last price, order size, the A$500
  first parcel, position cap after the fill, the cash buffer, no short
  selling, orders per day. PASS or BLOCK with the reason, plus warnings for
  stale prices, sales that give up the 50% CGT discount, and brokerage drag.
  Use when the user says "check my orders", "is this safe", "risk check",
  "run the limits", or after /asx-budget or /asx-rebalance writes orders.
argument-hint: "[orders file]"
---

# asx-risk

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/check.py"                      # trader/orders.json
python3 "${CLAUDE_SKILL_DIR}/check.py" --orders other.json
```

Reads `trader/orders.json`, `trader/config.json`, `trader/portfolio.json`
and `trader/prices.json`. Every PASS is recorded by fingerprint for today in
`trader/state/risk.json`; `/asx-commsec` shows a ticket as READY only if that
exact order (code, side, shares, type, limit price) passed today. Change
anything and it must pass again.

## Limits (trader/config.json)

| key | default | blocks when |
| --- | --- | --- |
| `allow_market_orders` | false | a market order |
| `max_limit_deviation_pct` | 3 | the limit is further than this from the last price |
| `max_order_aud` | 5000 | one order is bigger |
| `max_position_pct` | 25 | a holding would be bigger, after the fill, as % of the portfolio |
| `cash_buffer_pct` | 10 | buys plus brokerage would eat into it |
| `max_orders_per_day` | 10 | more orders pass than this |
| `blocked` | [] | the code is on it |

Always blocked: a first purchase under A$500, a limit off an ASX price step,
selling more than you hold, fractions of a share.

## Steps

1. Run the check. Show each order PASS or BLOCK with every reason and warning.
2. Never change a limit to make an order pass. If the user wants a limit
   changed, they change it in their config, knowingly.
3. Hand the passing orders to `/asx-commsec`.

## Safety

- Education and tooling, not financial advice.
- Nothing in this pack places an order. The user places every order themselves in CommSec.
