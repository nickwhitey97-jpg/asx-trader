---
name: asx-screener
description: >-
  ASX Stock Screener. Builds and maintains the ASX 200 list the other skills
  scan, screens companies against your own rules (growth, margins, ROE, debt,
  P/E, dividend yield, franking, director buying), says exactly why each one
  passes or fails, ranks what passes, and turns a shortlist or your own picks
  into target weights. Use when the user says "screen the ASX 200", "find
  profitable growing companies", "high yield fully franked shares", "build my
  universe", "what passes my rules", "pick my top 5", or "set my target
  weights".
argument-hint: "[rules file] [--top N]"
---

# asx-screener

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/universe.py" build                    # ASX top 200 by market cap -> trader/universe.json
python3 "${CLAUDE_SKILL_DIR}/universe.py" add ELS SIQ              # apply S&P's quarterly changes by hand
python3 "${CLAUDE_SKILL_DIR}/universe.py" show
python3 "${CLAUDE_SKILL_DIR}/screen.py" trader/metrics.json --rules trader/rules.json --prices trader/prices.json --out trader/shortlist.json
python3 "${CLAUDE_SKILL_DIR}/targets.py" --shortlist trader/shortlist.json --top 5            # equal weights
python3 "${CLAUDE_SKILL_DIR}/targets.py" --weights BHP=30,CSL=25,WES=25,CBA=20                # or your own
```

## The flow

1. `universe.py build` once, then after each S&P/ASX quarterly rebalance
   (announced the first Friday of March, June, September and December).
2. `/asx-analyst --universe --metrics` for the numbers; optionally
   `/asx-directors summary --days 90 --merge-metrics` for director buying.
3. Copy `rules.example.json` to `trader/rules.json` and set the rules with
   the user in plain words. Metrics available: `revenue_growth_yoy`,
   `net_income_growth_yoy`, `eps_growth_yoy`, `gross_margin`,
   `operating_margin`, `net_margin`, `roe`, `debt_to_equity`, `pe`,
   `earnings_yield`, `dividend_yield`, `grossed_up_yield`, `franking_pct`,
   `director_net_buy_aud_90d`, `directors_buying_90d`. Ops: `> >= < <= ==
   != between in "not in"`. `"missing": "skip"` ignores a rule when a
   company lacks that number; `"fail"` fails it.
4. Run the screen, show why each passed or failed, then `targets.py` to
   write `trader/targets.json` for `/asx-budget`.

## The rules

- **The universe is a proxy.** S&P's constituent file is paid data. The
  list is the largest ASX companies by market cap, which tracks the
  S&P/ASX 200 closely, not exactly. Foreign companies quoted as CDIs can
  rank on their global size: check the top of the list.
- **Banks are different.** Debt to equity and gross margin rules will fail
  banks and insurers; use `"missing": "skip"` or screen them separately.
- **A screen is a filter, not a recommendation.** Read the results
  announcement before anything goes near `/asx-budget`.

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Nothing in this pack places an order. The user places every order themselves in CommSec.
- Data comes from free public endpoints (unofficial and delayed). Check anything that matters before acting.
