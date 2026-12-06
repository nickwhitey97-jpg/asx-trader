#!/usr/bin/env python3
"""ASX news monitor: company announcements and headlines for the codes you hold.

    python3 news.py --codes BHP CBA CSL               # what is new since the last check
    python3 news.py                                    # codes from trader/portfolio.json, targets, watchlist
    python3 news.py --hours 24 --all                   # everything in the last 24 h, seen or not
    python3 news.py --sensitive-only                   # only ASX "price sensitive" announcements
    python3 news.py --no-headlines                     # ASX announcements only

Sources (no keys):
  * ASX company announcements: the JSON behind asx.com.au's own announcements
    pages (asx.api.markitdigital.com), each with the ASX price-sensitive flag
    and a PDF link. This is what the company told the market: it comes first.
  * Yahoo Finance headline RSS for CODE.AX. Headlines are leads, not facts.

Remembers what it has shown in trader/state/news.json (30 days) so each item
appears once. --offline DIR reads asx-CODE.json and yahoo-CODE.xml instead.
"""

import argparse
import datetime as dt
import email.utils
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

YAHOO_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%s&region=AU&lang=en-AU"

TAGS = [
    ("results", r"appendix 4[de]\b|half[- ]year|full[- ]year|annual report|results|earnings|preliminary final"),
    ("guidance", r"guidance|outlook|update to market|trading update"),
    ("halt", r"trading halt|suspension|suspended|reinstatement"),
    ("capital", r"placement|entitlement|share purchase plan|\bspp\b|capital raising|appendix (2a|3b|3g|3h)|buy-?back|cleansing"),
    ("dividend", r"dividend|distribution|\bdrp\b"),
    ("directors", r"appendix 3[xyz]|director'?s'? interest"),
    ("substantial", r"substantial holder|form 60[345]|becoming a substantial|ceasing to be"),
    ("deal", r"takeover|scheme|acquisition|acquire|merger|divest|bidder|target'?s statement|binding|offer"),
    ("people", r"\bceo\b|\bcfo\b|chair|managing director|resign|appointment|appoints|retire|board change|leadership"),
    ("quarterly", r"quarterly|appendix (4c|5b)|activities report"),
    ("asx_query", r"aware letter|price query|response to asx|asx query"),
    ("legal", r"class action|court|lawsuit|asic|accc|penalty|investigation|litigation"),
    ("risk", r"impairment|write-?down|going concern|administrat|receiver|cyber|restat"),
]


def tags_for(text):
    t = (text or "").lower()
    return [name for name, rx in TAGS if re.search(rx, t)]


def parse_rss(text, asx_code):
    out = []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return out
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or link or title).strip()
        when = item.findtext("pubDate")
        iso = None
        if when:
            try:
                iso = email.utils.parsedate_to_datetime(when).astimezone(A.UTC).isoformat()
            except (TypeError, ValueError):
                iso = None
        out.append({"code": asx_code, "id": "yh:" + guid, "date": iso, "headline": title,
                    "url": link, "source": "headline", "price_sensitive": False, "type": ""})
    return out


def fetch_code(c, offline=None, headlines=True, count=20):
    items, errors = [], []
    try:
        if offline:
            with open(os.path.join(offline, "asx-%s.json" % c), encoding="utf-8") as f:
                payload = json.load(f)
        else:
            payload = A.http_json(A.announcements_url(c, count))
        for a in A.parse_announcements(payload, c):
            a["source"] = "ASX"
            a["id"] = "asx:" + a["id"]
            items.append(a)
    except Exception as e:
        errors.append("%s ASX announcements: %s" % (c, e))
    if headlines:
        try:
            if offline:
                p = os.path.join(offline, "yahoo-%s.xml" % c)
                text = A.read_text(p) if os.path.exists(p) else ""
            else:
                text = A.http_get(YAHOO_RSS % A.yahoo_symbol(c), accept="application/rss+xml")
            items += parse_rss(text, c)
        except Exception as e:
            errors.append("%s headlines: %s" % (c, e))
    return items, errors


def codes_from_files(base=None):
    out = []
    for name, key in (("portfolio.json", "positions"), ("targets.json", "weights")):
        doc = A.load_json(A.path(name, base), {}) or {}
        out += [x.get("code") or x.get("ticker") for x in doc.get(key, [])]
    wl = A.load_json(A.path("watchlist.json", base), {}) or {}
    out += wl.get("codes", []) if isinstance(wl, dict) else wl
    seen, res = set(), []
    for c in out:
        if c and A.code(c) not in seen:
            seen.add(A.code(c))
            res.append(A.code(c))
    return res


def touches(item, codes, names):
    hit = {item["code"]}
    text = item["headline"].upper()
    for c in codes:
        if re.search(r"\b%s\b" % re.escape(c), text):
            hit.add(c)
    for c, n in names.items():
        if n and n.upper() in text:
            hit.add(c)
    return sorted(hit)


def run(codes, state, now, hours=None, show_all=False, sensitive_only=False, headlines=True, offline=None):
    t = A.now_sydney(now)
    cutoff = t - dt.timedelta(hours=hours) if hours else None
    seen = state.setdefault("seen", {})
    names = {}
    items, errors = [], []
    for c in codes:
        got, err = fetch_code(c, offline, headlines)
        errors += err
        for g in got:
            if g.get("company"):
                names[c] = re.sub(r"\b(LIMITED|LTD|GROUP|HOLDINGS|CORPORATION|THE)\b\.?", "", g["company"].upper()).strip()
        items += got
    fresh = []
    dedupe = set()
    for it in items:
        if it["id"] in dedupe:
            continue
        dedupe.add(it["id"])
        when = A.parse_dt(it["date"]) if it.get("date") else None
        if cutoff and when and when < cutoff:
            continue
        if sensitive_only and not it["price_sensitive"]:
            continue
        if not show_all and it["id"] in seen:
            continue
        it["tags"] = tags_for(it["headline"] + " " + it.get("type", ""))
        it["touches"] = touches(it, codes, names)
        it["sydney"] = A.now_sydney(when).strftime("%a %d %b %H:%M") if when else "?"
        fresh.append(it)
        seen[it["id"]] = t.isoformat(timespec="seconds")
    # forget anything older than 30 days
    keep_after = (t - dt.timedelta(days=30)).isoformat()
    state["seen"] = {k: v for k, v in seen.items() if v >= keep_after}
    fresh.sort(key=lambda x: x.get("date") or "", reverse=True)
    return fresh, errors


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--codes", nargs="*")
    p.add_argument("--hours", type=float)
    p.add_argument("--all", action="store_true", help="show items already seen")
    p.add_argument("--sensitive-only", action="store_true")
    p.add_argument("--no-headlines", action="store_true")
    p.add_argument("--dir")
    p.add_argument("--now")
    p.add_argument("--offline")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    codes = [A.code(c) for c in (a.codes or codes_from_files(a.dir))]
    if not codes:
        print("No codes: pass --codes BHP CBA, or create trader/portfolio.json or trader/watchlist.json.", file=sys.stderr)
        return 2
    sp = A.path(os.path.join("state", "news.json"), a.dir)
    state = A.load_json(sp, {}) or {}
    fresh, errors = run(codes, state, a.now, a.hours, a.all, a.sensitive_only, not a.no_headlines, a.offline)
    A.save_json(sp, state)
    if a.json:
        print(json.dumps({"items": fresh, "errors": errors}, indent=2))
    else:
        if not fresh:
            print("Nothing new for %s." % " ".join(codes))
        for it in fresh:
            flag = "!" if it["price_sensitive"] else " "
            src = "ASX" if it["source"] == "ASX" else "news"
            print("%s %-4s %-14s %-6s %s" % (flag, src, it["sydney"], it["code"], it["headline"]))
            extra = []
            if it["tags"]:
                extra.append("tags: " + ", ".join(it["tags"]))
            if len(it["touches"]) > 1:
                extra.append("touches: " + ", ".join(it["touches"]))
            if extra:
                print("       " + "  ".join(extra))
            if it.get("url"):
                print("       " + it["url"])
        print("\n! = ASX price-sensitive announcement.")
    for e in errors:
        print("ERROR " + e, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
