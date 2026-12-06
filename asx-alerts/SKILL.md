---
name: asx-alerts
description: >-
  ASX Price Alerts and market timing. Knows the ASX trading day in Sydney time
  (pre-open 7:00, opening auction ~9:59, normal trading to 4:00, closing
  auction ~4:10, post close), the 2026 and 2027 ASX holidays and 2:10 pm early
  closes, T+2 settlement, and the dates that matter (February and August
  reporting seasons, quarterly reports, S&P/ASX index rebalances, 30 June
  tax year end). Fetches delayed quotes for CODE.AX, writes trader/prices.json
  for the other skills, and rings once when a price target, stop, percentage
  move or the opening bell hits. Use when the user says "is the ASX open",
  "when does the market open", "alert me when BHP hits", "set a stop", "get me
  prices", "what dates are coming up", "when is reporting season", or "when
  does my trade settle".
argument-hint: "[code] [price]"
---

# asx-alerts

Timing on the ASX is its own thing: one exchange, Sydney time (AEST/AEDT,
the same as Melbourne), auctions at the open and close, T+2 settlement, and
results seasons twice a year. This skill keeps the clock and watches prices.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/alerts.py" clock                          # phase now, today's close, next open, settlement
python3 "${CLAUDE_SKILL_DIR}/alerts.py" calendar --days 120            # holidays, early closes, seasons, 30 June
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote BHP CBA --write          # -> trader/prices.json
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote --holdings --write       # portfolio, targets, watchlist
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --code BHP --above 50
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --code WBC --stop 33 --note "my stop"
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --code CSL --pct 3 --direction down
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --opening-bell
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check                          # exit 0 = something rang
python3 "${CLAUDE_SKILL_DIR}/alerts.py" list
python3 "${CLAUDE_SKILL_DIR}/alerts.py" reset bhp-above-50.0
```

`--now 2026-12-24T14:30:00+11:00` tests any moment.

## The ASX day (Sydney time)

| time | phase | orders |
| --- | --- | --- |
| 7:00 - ~9:59 | pre-open | enter, amend, cancel; nothing trades |
| ~9:59 - 10:00 | opening auction | the opening price is set |
| 10:00 - 4:00 | normal trading | |
| 4:00 - 4:10 | pre-closing auction | enter and amend; nothing trades |
| ~4:10 - 4:11 | closing auction | the closing price is set |
| 4:11 - ~4:21 | post close | trades at the closing price only |

On 24 and 31 December normal trading stops at 2:10 pm. Trades settle two
business days later (T+2): the cash must be in the CommSec CDIA by then.

## The rules

- **Quotes are delayed** (about 20 minutes, Yahoo's unofficial endpoint).
  For a live price, look in CommSec.
- **An alert is information, never an order.** A stop ringing sells nothing.
- **Watch the open and the close.** Prices around the opening auction and
  in the first minutes can jump; the closing auction sets the official close.
- **Calendar years.** The calendar covers 2026 and 2027 from the ASX Trade
  calendar. For 2028, add the dates from asx.com.au to `asxlib.py`
  (HOLIDAYS, EARLY_CLOSES) and run `build.py`.

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Nothing in this pack places an order. The user places every order themselves in CommSec.
- Data comes from free public endpoints (unofficial and delayed). Check anything that matters before acting.
