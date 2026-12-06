---
name: asx-tax
description: >-
  Australian Tax Helper for ASX shares held by an individual. Tracks every
  parcel's cost base (price plus brokerage), unrealised gains, the date each
  parcel becomes eligible for the 50% CGT discount, realised gains and losses
  by financial year (1 July to 30 June) with losses applied the right way,
  tax-loss candidates before 30 June, which parcels to sell to pay the least
  tax, and the 45-day holding rule for franking credits. Use when the user
  says "capital gains", "CGT", "tax on my shares", "which parcel should I
  sell", "tax-loss selling", "end of financial year", "50% discount", "when
  can I sell without losing the discount", "franking credits", or "45 day
  rule".
argument-hint: "[holdings | report | harvest | soon | plan | franking]"
---

# asx-tax

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/cgt.py" holdings                       # every parcel and its discount date
python3 "${CLAUDE_SKILL_DIR}/cgt.py" report --fy 2026-27            # realised gains, net capital gain
python3 "${CLAUDE_SKILL_DIR}/cgt.py" harvest --min-loss 200         # losses you could realise before 30 June
python3 "${CLAUDE_SKILL_DIR}/cgt.py" soon --days 60                 # parcels about to pass 12 months
python3 "${CLAUDE_SKILL_DIR}/cgt.py" plan --code BHP --qty 30       # oldest first vs least tax
python3 "${CLAUDE_SKILL_DIR}/cgt.py" franking --code CBA --ex-date 2027-02-18
```

Reads `trader/portfolio.json` (parcels and sales, kept by `/asx-commsec
record`), `trader/prices.json` and `carried_forward_losses` in
`trader/config.json`. A parcel looks like
`{"id": "BHP-1", "date": "2026-02-01", "shares": 20, "cost": 1100.0}` (cost
includes brokerage). Parcels bought before this pack can be typed in by hand
from the contract notes.

## The rules it applies (individual, Australian resident)

- **Cost base** = price x shares + brokerage. **Proceeds** = price x shares - brokerage.
- **Timing**: CGT happens on the trade date, not settlement. A sale must trade
  by the last trading day before 30 June to land in that financial year.
- **50% discount**: on a gain from a parcel held at least 12 months, not
  counting the day bought or sold (bought 2 July 2025, eligible from 3 July 2026).
- **Losses** come off gains before the discount, non-discount gains first;
  what is left carries forward. Losses never come off other income.
- **Choosing parcels**: allowed when the records identify them (keep the
  contract notes). `plan` compares oldest first, newest first and least tax.
- **Wash sales**: selling and buying back the same shares mainly to bank a
  loss can be cancelled by the ATO (TR 2008/1). There is no safe number of
  days. Never suggest it as a strategy.
- **Franking credits**: shares must be held "at risk" 45 days (not counting
  the days bought and sold) to claim the credits, unless total franking
  credits for the year are A$5,000 or less. Buy before the ex-dividend date
  to receive the dividend.

## Steps

1. Run what the user asked for and show the numbers with the rule behind each.
2. Before any sale: run `soon` and `plan`. If waiting a few weeks crosses the
   12-month line, say how much gain the discount would cover.
3. Before 30 June: `harvest` and `report` together, so a loss is weighed
   against this year's gains.

This is arithmetic on the user's records, not tax advice: their accountant
or the ATO decides. SMSFs, companies and trusts have different rules; this
skill is for individuals.

## Safety

- Not tax or financial advice.
- Nothing in this pack places an order. The user places every order themselves in CommSec.
