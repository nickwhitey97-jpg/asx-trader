---
name: asx-commsec
description: >-
  CommSec Order Tickets. Turns each order that passed /asx-risk today into a
  ticket laid out the way CommSec's order pad asks for it (buy or sell, code,
  quantity, at limit, limit price, expiry), with estimated brokerage and the
  T+2 settlement date, records the user's explicit yes, and after the user
  places it in CommSec records the fill from the contract note so the
  portfolio, cash and tax parcels stay right. Claude never places the order.
  Use when the user says "place the orders", "give me the tickets", "what do
  I put into CommSec", "I bought them", "record my trade", "here's my
  contract note", or after /asx-risk passes.
argument-hint: "[ticket number]"
---

# asx-commsec

CommSec has no connection Claude can use, so the user places every order
themselves, in the CommSec app or at commsec.com.au. That is the safest
setup there is: this skill prepares the exact ticket and keeps the records.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes, buy 44 BHP"
python3 "${CLAUDE_SKILL_DIR}/ticket.py" record --index 1 --qty 44 --price 45.31 --brokerage 10 --date 2026-12-08 --contract-note C12345
python3 "${CLAUDE_SKILL_DIR}/ticket.py" record --index 2 --qty 20 --price 76.90 --brokerage 10 --parcels WES-1:20
python3 "${CLAUDE_SKILL_DIR}/ticket.py" log
```

## Steps

1. `show`. Only READY tickets go further. NOT READY means asx-risk has not
   passed this exact order today: run `/asx-risk` first.
2. Show one ticket at a time and ask: "Place this order? Buy 44 BHP at a
   limit of A$45.34, good for day, about A$2,005 with brokerage." Record the
   user's reply word for word with `approve`. Anything other than a clear
   yes for that order (a no, a "wait", a different code or quantity) is not
   approval; the tool refuses it.
3. Tell the user to place it in CommSec exactly as shown: buy or sell, the
   code, the quantity, a limit price type with the limit shown, and the
   expiry, then check CommSec's own review screen against the ticket before
   confirming.
4. When it fills, ask for the contract note figures (trade date, shares,
   average price, brokerage) and `record` them. For a sale, run
   `/asx-tax plan` first and pass the parcels chosen with `--parcels`; keep
   the contract notes, which are the ATO's evidence of which parcels sold.
5. Remind them settlement is T+2: the cash must be in the CDIA by then.

## The rules

- **Never place, never pretend.** Claude cannot see CommSec. Never say an
  order is placed or filled until the user says so and gives the numbers.
- **One yes per order.** A yes for ticket 1 is not a yes for ticket 2.
- **Limit orders.** At-market orders are off by default in `/asx-risk`.
- **Record from the contract note,** not from the proposal: the fill price
  and brokerage are what the tax records need.

## Safety

- Education and tooling, not financial advice.
- Claude never places an order, logs into CommSec, or asks for a CommSec password.
