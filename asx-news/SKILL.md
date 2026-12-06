---
name: asx-news
description: >-
  ASX News Monitor. Watches ASX company announcements (with the ASX
  price-sensitive flag and the PDF) and news headlines for every code you hold
  or watch, shows only what is new since the last check, newest first, and
  tags it: results (4D/4E), guidance, trading halts, capital raisings,
  dividends, director notices, substantial holders, takeovers, people changes,
  quarterly reports, ASX queries, legal and risk. Use when the user says "any
  news on my shares", "what's happening with CSL", "ASX announcements",
  "price sensitive announcements", "is BHP in a trading halt", "morning
  briefing", "check my watchlist", or "monitor the news".
argument-hint: "[codes] [--hours N]"
---

# asx-news

On the ASX, the company announcement is the news: results, guidance,
halts and capital raisings are all lodged on the ASX Market Announcements
Platform first, and the market moves on them. This skill reads that feed
for each code and adds the headlines around it.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py" --codes BHP CBA CSL        # new since the last check
python3 "${CLAUDE_SKILL_DIR}/news.py"                            # codes from portfolio, targets and watchlist
python3 "${CLAUDE_SKILL_DIR}/news.py" --hours 24 --all           # last 24 hours, seen or not
python3 "${CLAUDE_SKILL_DIR}/news.py" --sensitive-only           # only price-sensitive announcements
```

A watchlist is `trader/watchlist.json`: `{"codes": ["BHP", "CSL", "WES"]}`.

## What it reads and writes

- ASX announcements: the JSON behind asx.com.au's announcements pages, per
  code: headline, type, time, price-sensitive flag, PDF link.
- Headlines: Yahoo Finance RSS for `CODE.AX`.
- `trader/state/news.json`: what has been shown (30 days), so items appear once.

## The rules

- **Announcements beat headlines.** If a headline and an announcement
  disagree, the announcement is what the company told the market.
- **Open it before you summarise it.** A headline is a lead. Read the
  announcement PDF (or the story) and quote it before saying what happened.
  Never summarise a paywalled story you could not read.
- **Price sensitive (!) first.** ASX marks announcements it considers price
  sensitive; lead with those.
- **Halts matter.** A trading halt usually precedes a capital raising, a deal
  or results; nothing trades until it lifts. Say so plainly.
- **Results timing.** Most ASX companies report in February (half year to
  31 December) and August (full year to 30 June); miners also lodge
  quarterly activity reports. `/asx-alerts calendar` lists the dates.
- **No predictions.** Report what was published.

## Steps

1. Run the check for the user's codes (or the files).
2. Lead with price-sensitive announcements, then the rest, then headlines.
3. For each that matters: what it says (from the PDF), which holdings it
   touches, and the tags.
4. Director notices: hand to `/asx-directors` to parse. Results: offer
   `/asx-analyst` for the numbers.

Run it on a schedule: before the open (around 8:30 am Sydney time) and after
the close (around 5 pm).

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Nothing in this pack places an order. The user places every order themselves in CommSec.
- Data comes from free public endpoints (unofficial and delayed). Check anything that matters before acting.
