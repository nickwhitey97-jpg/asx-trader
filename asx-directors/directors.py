#!/usr/bin/env python3
"""ASX director trades: reads Appendix 3Y "Change of Director's Interest Notice"
announcements and turns each one into clean rows.

    python3 directors.py scan --codes BHP CBA WES          # new 3Ys for these codes
    python3 directors.py scan --universe                   # every code in trader/universe.json (ASX 200)
    python3 directors.py scan --universe --read            # ...and read each new notice
    python3 directors.py read 2924-03170541-3A708206       # one notice by its ASX document key
    python3 directors.py read --file notice.pdf            # or a PDF / text file you already have
    python3 directors.py summary --days 90                 # on-market buying and selling by code
    python3 directors.py summary --days 90 --merge-metrics # add the signal to trader/metrics.json

Why it matters: under ASX Listing Rule 3.19A.2 a company must lodge an
Appendix 3Y within 5 business days of any change in a director's interest.
Only ON-MARKET buys and sales are the director's own decision with their own
money; option exercises, plan issues, rights vesting and DRP shares are not
signals and are labelled as such.

Reading the PDF needs `pdftotext` (poppler). Without it, `read` prints the
PDF link so Claude can open it. The parser is a first pass: rows it is unsure
of are marked check=true, and the PDF is the record.

State: trader/state/directors.json (notices already seen and parsed rows).
--offline DIR reads asx-CODE.json and 3y-DOCKEY.txt files instead of the network.
"""

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

IS_3Y = re.compile(r"appendix\s*3y|change\s+(of|in)\s+director'?s'?\s+interest|director'?s'?\s+interest\s+notice", re.I)

FIELDS = [
    ("entity", r"Name of entity"),
    ("abn", r"\bABN\b"),
    ("director", r"Name of Director"),
    ("last_notice", r"Date of last notice"),
    ("direct_indirect", r"Direct or indirect interest"),
    ("indirect_nature", r"Nature of indirect interest"),
    ("date_of_change", r"Date of change"),
    ("held_before", r"No\.? of securities held prior"),
    ("class", r"\bClass\b"),
    ("acquired", r"Number acquired"),
    ("disposed", r"Number disposed"),
    ("consideration", r"Value\s*/\s*Consideration"),
    ("held_after", r"No\.? of securities held after"),
    ("nature", r"Nature of change"),
    ("part2", r"Part 2\s*[-–]\s*Change of director"),
]

BOILERPLATE = [
    r"\+\s*See chapter 19 for defined terms\.?",
    r"Appendix 3Y\s+Page \d+\s+\d{2}/\d{2}/\d{4}",
    r"\d{2}/\d{2}/\d{4}\s+Appendix 3Y\s+Page \d+",
    r"Change of Director[’']s Interest Notice",
    r"For personal use only",
    r"Rule 3\.19A\.2",
    r"Note: If consideration is non-cash, provide details and (an )?estimated valuation",
    r"Example: on-market trade, off-market trade, exercise of options, issue of securities under\s+dividend reinvestment plan, participation in buy-\s*back",
    r"\(including registered holder\)",
    r"\bAppendix 3Y\b",
    r"Note: Provide details of the circumstances giving rise to the relevant interest\.?",
]
WATERMARK = {"F", "or", "p", "er", "so", "na", "l u", "se", "o", "nl", "y", "u", "l"}

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


# The hint printed under "Nature of change" on every Appendix 3Y. In a two-column
# PDF (pdftotext -layout) its words are wrapped and interleaved with the
# director's own answer, so a single regex cannot remove it.
FORM_HINT = ("example on-market trade off-market trade exercise of options issue of "
             "securities under dividend reinvestment plan participation in buy-back").split()


def _hint_word(tok):
    return tok.lower().strip(",.:;").replace("‑", "-").replace("–", "-")


def strip_form_hint(text):
    """Remove the printed 'Example: on-market trade, ...' hint word by word.

    From each line that starts with 'Example:', walk the following lines and
    blank out the hint's words in order, only from the start of each line;
    the first word that does not match is the director's answer and stays."""
    lines = text.replace("\r", "").split("\n")
    i = 0
    while i < len(lines):
        toks = list(re.finditer(r"\S+", lines[i]))
        if not toks or _hint_word(toks[0].group()) != "example":
            i += 1
            continue
        k = 0
        j = i
        while j < len(lines) and j < i + 30 and k < len(FORM_HINT):
            ln = lines[j]
            if re.match(r"\s*Part\s+2\b", ln):
                break
            cut = []
            for m in re.finditer(r"\S+", ln):
                if k < len(FORM_HINT) and _hint_word(m.group()) == FORM_HINT[k]:
                    cut.append(m.span())
                    k += 1
                else:
                    break
            for a, b in reversed(cut):
                ln = ln[:a] + " " * (b - a) + ln[b:]
            lines[j] = ln
            j += 1
        i = j if j > i else i + 1
    return "\n".join(lines)


# ------------------------------------------------------------------ text helpers

def clean_text(text):
    text = strip_form_hint(text)
    lines = []
    for ln in text.replace("\r", "").split("\n"):
        s = ln.strip()
        if s in WATERMARK:
            continue
        lines.append(ln.rstrip())
    t = "\n".join(lines)
    t = t.replace("’", "'").replace("–", "-").replace(" ", " ")
    for rx in BOILERPLATE:
        t = re.sub(rx.replace("’", "'").replace(" ", r"\s+"), " ", t, flags=re.I)
    return t


def split_notices(text):
    """One PDF can carry several notices; split at each 'Name of Director'.

    One director's notice can also repeat Part 1 for a second holding (a new
    'Direct or indirect interest' block on the next page): each block becomes
    its own part, carrying the director's name."""
    idx = [m.start() for m in re.finditer(r"Name\s+of\s+Director", text)]
    if len(idx) <= 1:
        parts = [text]
    else:
        head = text[: idx[0]]
        parts = []
        for i, start in enumerate(idx):
            end = idx[i + 1] if i + 1 < len(idx) else len(text)
            parts.append(head + text[start:end])
    out = []
    for p in parts:
        blocks = [m.start() for m in re.finditer(r"Direct\s+or\s+indirect\s+interest", p)]
        # only a block with its own 'Date of change' is a second Part 1, not a table row
        blocks = [b for i, b in enumerate(blocks)
                  if i == 0 or re.search(r"Date\s+of\s+change", p[b:(blocks[i + 1] if i + 1 < len(blocks) else len(p))])]
        if len(blocks) <= 1:
            out.append(p)
            continue
        name = re.search(r"Name\s+of\s+Director[^\n]*", p)
        label = name.group(0) + "\n" if name else ""
        out.append(p[: blocks[1]])
        for i, start in enumerate(blocks[1:], 1):
            end = blocks[i + 1] if i + 1 < len(blocks) else len(p)
            out.append(label + p[start:end])
    return out


def extract_fields(text):
    """Map field name -> raw value text (the words between this label and the next)."""
    pattern = "|".join("(?P<%s>%s)" % (k, rx.replace(" ", r"\s+")) for k, rx in FIELDS)
    found = list(re.finditer(pattern, text))
    out = {}
    for i, m in enumerate(found):
        key = m.lastgroup
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        val = re.sub(r"\s+", " ", text[m.end():end]).strip(" :.-")
        if key not in out or (not out[key] and val):
            out[key] = val
    return out


DATE_WORDS = re.compile(r"(?<!\d)(?=(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([A-Za-z]{3,9})[\s\-/.]+(\d{4}|\d{2}(?!\d)))")
DATE_NUM = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4}|\d{2}(?!\d))")


def dates_in(s):
    """[(position, date)] for every date in s. Lookahead matching, so '24 and 25
    September 2026' still finds 25 September."""
    if not s:
        return []
    s = s.replace(",", " ")
    found = []
    for m in DATE_WORDS.finditer(s):
        mon = MONTHS.get(m.group(2)[:3].lower())
        if mon:
            y = int(m.group(3))
            y += 2000 if y < 100 else 0
            try:
                found.append((m.start(), dt.date(y, mon, int(m.group(1)))))
            except ValueError:
                pass
    for m in DATE_NUM.finditer(s):
        y = int(m.group(3))
        y += 2000 if y < 100 else 0
        try:
            found.append((m.start(), dt.date(y, int(m.group(2)), int(m.group(1)))))
        except ValueError:
            pass
    return sorted(found)


def parse_date_text(s):
    """Last date mentioned in s: '12 November 2026', '12/11/2026', '12-Nov-26', '12 Nov 26'."""
    found = dates_in(s)
    return found[-1][1] if found else None


def strip_dates(s):
    """s with its dates blanked, so '12,851 purchased on 28 October 2026' counts 12,851 only."""
    s = re.sub(r"(?<!\d)\d{1,2}(?:st|nd|rd|th)?[\s\-/.]+(%s)[a-z]*[\s\-/.]+(\d{4}|\d{2}(?!\d))" % "|".join(MONTHS),
               " ", s or "", flags=re.I)
    return DATE_NUM.sub(" ", s)


NIL = re.compile(r"^\s*(nil|n/?a|none|not\s+applicable|-|0)\b", re.I)


RIGHTS = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d.])\s+(?:[a-z]+\s+){0,2}(rights|options|rsus?|units)\b"
                    r"|(?<![\d.,])\d+(?![\d.,])\s+(?:[a-z]+\s+){0,2}(rights|options|rsus?|units)\b", re.I)


def share_count(s, shares_only=False):
    """Sum the share counts in a field such as '5,949 Ordinary Shares  433 Ordinary Shares'.
    Returns (count, sure). shares_only leaves out counts of rights, options,
    RSUs and fund units (granted, not traded)."""
    if not s or NIL.match(s):
        return 0, True
    s = strip_dates(s)
    if shares_only:
        s = RIGHTS.sub(" ", s)
        if NIL.match(s.strip()) or not re.search(r"\d", s):
            return 0, True
    s2 = re.sub(r"(A\$|AUD|\$)\s*[\d,]+(\.\d+)?", " ", s)        # money is not a count
    s2 = re.sub(r"\b(19|20)\d{2}\b", " ", s2)                    # years
    s2 = re.sub(r"\d+(\.\d+)?\s*(%|cents?|c\b)", " ", s2, flags=re.I)
    s2 = re.sub(r"\b(no\.?|number|a/c|account|fund)\s*\d+\b", " ", s2, flags=re.I)
    # (no letters glued on: 'F26' and 'FY24' are plan names, not 26 or 24 shares)
    nums = [int(n.replace(",", "")) for n in re.findall(
        r"(?<![\d.A-Za-z])\d{1,3}(?:,\d{3})+(?![\d.])|(?<![\d.,A-Za-z])\d+(?![\d.,A-Za-z])", s2)]
    nums = [n for n in nums if n > 0]
    if not nums:
        return None, False
    return sum(nums), len(nums) == 1


MONEY = re.compile(r"(?:A\$|AUD\s*\$?|\$)\s*([\d,]*\d(?:\.\d+)?)", re.I)
PER_AFTER = re.compile(r"^\s*\(?\s*(?:average\s+|avg\.?\s+|ave\.?\s+)?(?:price\s+)?(per\b|each\b|/\s*(share|security|unit))"
                       r"|^\s*\(?\s*(average|avg|ave)\b\.?(?![^)]{0,15}\$)", re.I)
PER_BEFORE = re.compile(r"(\bat|@|price\s+of|price|\bave\.?|\bavg\.?|average)\s*$", re.I)
# '3,200 at $16.69', 'Sale of 15,813 Shares on 24 November 2026 (average price $119.16 per Share)'
PAIR = re.compile(r"(?<![\d.,$])(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,])\s+(?:[A-Za-z]+\s+){0,3}?"
                  r"(?:(?:shares?|securities|units)\b[^$]{0,60}?|)(?:at|@)?\s*\(?(?:average\s+price\s+)?"
                  r"(?:A\$|AUD\s*\$?|\$)\s*([\d,]*\d(?:\.\d+)?)\s*(?:per|each|\(?average|\))", re.I)


def money_in(s):
    """(total A$, per-share A$) from a consideration field."""
    if not s or NIL.match(s):
        return 0.0, None
    total, per = None, None
    for m in MONEY.finditer(s):
        v = float(m.group(1).replace(",", ""))
        if PER_AFTER.match(s[m.end():m.end() + 40]) or PER_BEFORE.search(s[max(0, m.start() - 20):m.start()]):
            per = v if per is None else per
        else:
            total = (total or 0) + v
    m = re.search(r"([\d.]+)\s*cents?\s*per", s, re.I)
    if m and per is None:
        per = float(m.group(1)) / 100
    return total, per


def trade_pairs(s):
    """[(shares, price)] for each 'N shares ... $X per share' / 'N at $X' in s."""
    out = []
    for m in PAIR.finditer(strip_dates(s or "")):
        n = int(m.group(1).replace(",", ""))
        p = float(m.group(2).replace(",", ""))
        if n > 0 and p > 0:
            out.append((n, p))
    return out


# What the director actually did, matched on the words of the answer. When a
# notice names several, the one it names first is the kind; the rest go in a
# CHECK note. "eligible to vest" (a grant's terms) is deliberately not vesting.
SPECIFIC = [
    ("drp", r"dividend reinvestment|\bdrp\b|distribution reinvestment"),
    ("exercise_or_vesting", r"\bvest(ed|ing)\b|\bexercise[ds]?\b|\bconver(ted|sion)\b|\blapsed?\b|\bforfeit"),
    ("plan_issue", r"\bgrant(ed)?\b|\ballocation\b|\ballocated\s+(to|under)\b|\bissue\s+of\b|\bissued\s+(to|under|pursuant)\b"
                   r"|\ballot(ment|ted)\b"),
    ("capital_raising", r"placement|entitlement|share purchase plan|\bspp\b|rights issue"),
    ("buy_back", r"buy[- ]?back"),
    ("off_market", r"off[- ]?market|\btransfer|\bgift|in specie"),
]
BROAD = [
    ("exercise_or_vesting", r"exercise|vest|conversion|convert|lapse|perform"),
    ("plan_issue", r"issue|grant|incentive|\blti\b|\bsti\b|equity plan|employee|remuneration|allot"),
    ("capital_raising", r"offer"),
    ("off_market", r"family"),
]
ON_SALE = re.compile(r"on[- ]?\s*market\s+(sale|disposal|sell)|\bsold\b|\bsale\b|\bdispos", re.I)
ON_BUY = re.compile(r"on[- ]?\s*market\s+(purchase|acquisition|buy)|\bpurchas|\bbought\b|\bacqui", re.I)
ON_MARKET = re.compile(r"\bon[- ]?\s*market\b", re.I)
# Pieces of the printed hint that survive when the PDF interleaves it with the
# answer mid-line: 'trade, off-market trade,' is never the director's own words.
HINT_BITS = re.compile(r"\btrade,\s*off[- ]market\s+trade,?|\boff[- ]market\s+trade,\s*exercise\s+of\s+options,?"
                       r"|example:?\s+on[- ]market\s+trade", re.I)
OWN_TRANSFER = re.compile(r"transfer(red|s)?\s+(in\s+)?between|no\s+change\s+in\s+the\s+director'?s\s+overall", re.I)
FOR_INCENTIVE = re.compile(r"satisf\w*\s+by\s+(an\s+)?on[- ]?\s*market|on[- ]?\s*market\s+(acquisition|purchase)\s+"
                           r"(as\s+part\s+of|under|pursuant\s+to)", re.I)
# How many shares the on-market trade itself was, when the notice says so in words.
OM_QTY = [
    (re.compile(r"on[- ]?\s*market\s+(sale|disposal|purchase|acquisition)\s+of\s+(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,])", re.I), 1, 2),
    (re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,])\s+(?:[A-Za-z]+\s+){0,4}?(?:shares|securities)\s+(?:were\s+)?"
                r"(acquired|purchased|bought|sold|disposed)\s+on[- ]?\s*market", re.I), 2, 1),
]


def classify_detail(nature, acquired, disposed):
    """(kind, notes). notes say what else the notice mentions."""
    n = HINT_BITS.sub(" ", (nature or "")).lower()
    if OWN_TRANSFER.search(n):
        return "off_market", ["moved between the director's own holdings"]
    if FOR_INCENTIVE.search(n):
        return "plan_issue", ["shares bought on-market to satisfy an incentive award, not with the director's own money"]
    if ON_MARKET.search(n) and not re.search(r"\boff[- ]?market\b", n):
        if acquired and not disposed:
            return "on_market_buy", []
        if disposed and not acquired:
            return "on_market_sale", []
        sale, buy = ON_SALE.search(n), ON_BUY.search(n)
        if sale and not buy:
            return "on_market_sale", ["also acquired %s shares other than on-market (plan, vesting...)"
                                      % ("{:,}".format(acquired) if acquired else "some")]
        if buy and not sale:
            return "on_market_buy", ["also disposed of %s shares other than on-market"
                                     % ("{:,}".format(disposed) if disposed else "some")]
        return "on_market_mixed", []
    hits = []
    for name, rx in SPECIFIC:
        m = re.search(rx, n)
        if m:
            hits.append((m.start(), name))
    if hits:
        hits.sort()
        kind = hits[0][1]
        others = sorted({h[1] for h in hits} - {kind})
        notes = ["also mentions: " + ", ".join(others)] if others else []
        return kind, notes
    for name, rx in BROAD:
        if re.search(rx, n):
            return name, []
    return "unknown", []


def classify(nature, acquired, disposed):
    return classify_detail(nature, acquired, disposed)[0]


SIGNAL = {"on_market_buy": "BUY", "on_market_sale": "SELL"}


def same_number(s, default):
    """'141,000 Ordinary Shares 141,000 Ordinary Shares at $5.25': a PDF that prints
    the same count twice traded it once."""
    nums = re.findall(r"(?<![\d.,$])\d{1,3}(?:,\d{3})+(?![\d.,])", RIGHTS.sub(" ", strip_dates(s or "")))
    return int(nums[0].replace(",", "")) if nums and len(set(nums)) == 1 else default


def held_total(s):
    """'2,485,576 Ordinary Shares, being: 65,073 (direct); 2,420,503 (indirect)': the
    total before 'being' / 'consisting of' / 'comprising', not total + breakdown."""
    m = re.match(r"\s*(?:[A-Za-z]+\s+){0,4}?(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,])[^\d]{0,60}?"
                 r"\b(being|consisting\s+of|comprising)\b", s or "", re.I)
    return int(m.group(1).replace(",", "")) if m else None


def settle_on_market(kind, f, acq, dis, notes, asx_code=None):
    """Work out what an on-market notice actually traded.

    Two-column PDFs shuffle the boxes, so the raw 'Number acquired / disposed'
    can be swapped, include granted rights, or pick up dates. In order of
    trust: the trade described in words ('on-market disposal of 150,000'),
    then the change in shares held, then the boxes themselves (counting shares
    only, not rights or options). Returns (kind, acquired, disposed, notes, sure)."""
    words = " ".join(f.get(k) or "" for k in ("nature", "consideration", "acquired", "disposed", "held_after"))
    boxes = " ".join(f.get(k) or "" for k in ("nature", "consideration", "acquired", "disposed"))
    codes = set(re.findall(r"\(ASX:\s*([A-Z0-9]{3,6})\)", boxes))
    other = None
    if codes and asx_code and A.code(asx_code) not in codes:
        other = sorted(codes)
    # a numbered list: '3. On-market sale' is about item 3, '3. 95,844 units in ... (ASX: OPPT)'
    item = re.search(r"(?<![\d,.])(\d)\.\s*on[- ]?\s*market\s+(sale|disposal|purchase|acquisition|trade)", boxes, re.I)
    if item and asx_code:
        what = re.search(r"(?<![\d,.])%s\.\s*[\d,.]+\s+(?:units|shares|securities)\s+in\s+[^()]{0,80}\(ASX:\s*([A-Z0-9]{3,6})\)"
                         % item.group(1), boxes, re.I)
        if what and what.group(1) != A.code(asx_code):
            other = [what.group(1)]
    if other:
        return "other_security", acq, dis, notes + ["the on-market trade is in %s, not this company"
                                                    % ", ".join(other)], False
    for rx, gi, gn in OM_QTY:
        m = rx.search(words)
        if m:
            n = int(m.group(gn).replace(",", ""))
            sale = m.group(gi).lower() in ("sale", "disposal", "sold", "disposed")
            notes = [x for x in notes if not x.startswith("also ")]   # those came from the shuffled boxes
            return ("on_market_sale", 0, n, notes, True) if sale else ("on_market_buy", n, 0, notes, True)
    a, sa = share_count(f.get("acquired"), shares_only=True)
    d, sd = share_count(f.get("disposed"), shares_only=True)
    before, sb = share_count(f.get("held_before"), shares_only=True)
    after, sf = share_count(f.get("held_after"), shares_only=True)
    a, d = a or 0, d or 0
    sure = sa and sd
    if not sd:
        d = same_number(f.get("disposed"), d)
    if not sa:
        a = same_number(f.get("acquired"), a)
    hb, hf = held_total(f.get("held_before")), held_total(f.get("held_after"))
    if hb is not None and hf is not None:
        before, after, sb, sf = hb, hf, True, True
    if sb and sf and before is not None and after is not None and after != before:
        delta = after - before
        if delta > 0 and (a == 0 and d == delta or a + d == delta or (a == 0 and d == 0)):
            a, d, sure = delta, 0, True
        elif delta < 0 and (d == 0 and a == -delta or a + d == -delta or (a == 0 and d == 0)):
            a, d, sure = 0, -delta, True
    if a and not d:
        kind = "on_market_buy"
    elif d and not a:
        kind = "on_market_sale"
    else:
        a, d = (acq if acq is not None else a), (dis if dis is not None else d)
    return kind, a, d, notes, sure


def change_date(f, lodged=None):
    """The date the trade happened.

    The latest date in 'Date of change' (or, when the PDF floated it, in the
    box just above), the boxes for the numbers traded, and 'on-market sale on
    <date>' in the nature; never after the notice was lodged."""
    on = re.search(r"on[- ]?\s*market\s+\w+\s+on\s+(.{6,20}?\d{4})", f.get("nature") or "", re.I)
    if on:
        d = parse_date_text(on.group(1))
        if d and (not lodged or d <= lodged):
            return d
    found = [d for _, d in dates_in(f.get("date_of_change"))]
    if not found:
        for k in ("indirect_nature", "direct_indirect"):
            near = dates_in(f.get(k))
            if near:
                found = [near[-1][1]]
                break
    for k in ("acquired", "disposed"):
        found += [d for _, d in dates_in(f.get(k))]
    if lodged:
        found = [d for d in found if d <= lodged]
    return max(found) if found else None


def parse_notice(text, lodged=None, asx_code=None, doc_id=None):
    """Parse one or more Appendix 3Y notices from pdftotext output."""
    text = clean_text(text)
    rows = []
    for part in split_notices(text):
        f = extract_fields(part)
        if not f.get("director"):
            continue
        for k in ("held_before", "held_after"):
            f[k] = re.sub(r"^(to\s+)?change\b\s*", "", f.get(k) or "", flags=re.I)
        acq, s1 = share_count(f.get("acquired"))
        dis, s2 = share_count(f.get("disposed"))
        total, per = money_in(f.get("consideration"))
        if not total and per is None:
            # the amount can float into the box beside it in a two-column PDF
            total, per = money_in("in " + " ".join(f.get(k) or "" for k in ("acquired", "disposed")))
        kind, notes = classify_detail(f.get("nature"), acq, dis)
        if kind == "unknown":
            # 'On-market purchase' can land outside the Nature of change box too
            around = " ".join(f.get(k) or "" for k in ("consideration", "held_after", "acquired", "disposed"))
            if ON_MARKET.search(HINT_BITS.sub(" ", around)):
                kind, notes = classify_detail(around, acq, dis)
        if kind.startswith("on_market"):
            kind, acq, dis, notes, sure = settle_on_market(kind, f, acq, dis, notes, asx_code)
            if sure:
                s1 = s2 = True
        changed = change_date(f, lodged)
        if kind == "on_market_sale" and acq:
            qty = dis or 0          # the value is for the shares sold, not the plan shares
        elif kind == "on_market_buy" and dis:
            qty = acq or 0
        else:
            qty = (acq or 0) + (dis or 0)
        pairs = trade_pairs(f.get("consideration"))
        if kind.startswith("on_market") and pairs and (len(pairs) > 1 or total is None) \
                and (not qty or sum(n for n, _ in pairs) == qty):
            total = round(sum(n * p for n, p in pairs), 2)
        elif total is None and per is not None and qty:
            total = round(per * qty, 2)
        avg = round(total / qty, 4) if (total and qty) else per
        row = {
            "code": asx_code,
            "doc_id": doc_id,
            "director": re.sub(r"\s+", " ", f.get("director", "")).strip().title(),
            "date_of_change": changed.isoformat() if changed else None,
            "date_text": f.get("date_of_change"),
            "lodged": lodged.isoformat() if lodged else None,
            "kind": kind,
            "signal": SIGNAL.get(kind, "-"),
            "acquired": acq,
            "disposed": dis,
            "value_aud": total,
            "avg_price": avg,
            "held_after_text": f.get("held_after"),
            "direct_indirect": f.get("direct_indirect"),
            "nature_text": f.get("nature"),
            "check": False,
        }
        reasons = list(notes)
        if not (s1 and s2):
            reasons.append("several holders or numbers: check the counts")
        if acq is None or dis is None:
            reasons.append("could not read the number acquired / disposed")
        if kind == "unknown":
            reasons.append("nature of change not recognised")
        if not changed:
            reasons.append("no date of change")
        if lodged and changed:
            try:
                lag = A.business_days_between(changed, lodged)
                row["lag_business_days"] = lag
                if lag > 5:
                    reasons.append("lodged %d business days after the change (rule: 5)" % lag)
                    row["late"] = True
            except A.CalendarError:
                pass
        if reasons:
            row["check"] = True
            row["check_why"] = reasons
        rows.append(row)
    return rows


# ------------------------------------------------------------------ network / files

def read_text(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def read_bytes(p):
    with open(p, "rb") as f:
        return f.read()


def pdf_to_text(pdf_bytes):
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "n.pdf")
        with open(p, "wb") as f:
            f.write(pdf_bytes)
        try:
            out = subprocess.run([exe, "-layout", p, "-"], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


def notice_text(doc_id, offline=None):
    if offline:
        p = os.path.join(offline, "3y-%s.txt" % doc_id)
        return read_text(p) if os.path.exists(p) else None
    data = A.http_get(A.announcement_pdf_url(doc_id), accept="application/pdf", binary=True)
    return pdf_to_text(data)


def universe_codes(base=None):
    u = A.load_json(A.path("universe.json", base), {}) or {}
    return [A.code(x["code"] if isinstance(x, dict) else x) for x in u.get("codes", [])]


def scan(codes, state, offline=None, days=None, now=None, count=20):
    t = A.now_sydney(now)
    seen = state.setdefault("seen", {})
    new, errors = [], []
    for c in codes:
        try:
            if offline:
                p = os.path.join(offline, "asx-%s.json" % c)
                if not os.path.exists(p):
                    continue
                payload = A.load_json(p)
            else:
                payload = A.http_json(A.announcements_url(c, count))
        except Exception as e:
            errors.append("%s: %s" % (c, e))
            continue
        for a in A.parse_announcements(payload, c):
            if not IS_3Y.search(a["headline"] + " " + a["type"]):
                continue
            when = A.parse_dt(a["date"]) if a.get("date") else None
            if days and when and when < t - dt.timedelta(days=days):
                continue
            if a["id"] in seen:
                continue
            a["lodged_sydney"] = A.now_sydney(when).date().isoformat() if when else None
            new.append(a)
    return new, errors


# ------------------------------------------------------------------ commands

def state_path(base=None):
    return A.path(os.path.join("state", "directors.json"), base)


def print_rows(rows):
    for r in rows:
        val = A.money(r["value_aud"], 0) if r.get("value_aud") else "-"
        qty = r["acquired"] if r["kind"] != "on_market_sale" else r["disposed"]
        print("%-5s %-6s %-24s %-20s %10s sh  %10s  changed %s  lodged %s%s" % (
            r["signal"], r.get("code") or "", (r["director"] or "?")[:24], r["kind"],
            "{:,}".format(qty) if isinstance(qty, int) else "?", val,
            r.get("date_of_change") or "?", r.get("lodged") or "?",
            "  CHECK: " + "; ".join(r.get("check_why", [])) if r.get("check") else ""))


def cmd_scan(a):
    codes = [A.code(c) for c in (a.codes or [])] or (universe_codes(a.dir) if a.universe else [])
    if not codes:
        print("Pass --codes BHP CBA, or --universe after building trader/universe.json "
              "(asx-screener: universe.py build).", file=sys.stderr)
        return 2
    sp = state_path(a.dir)
    state = A.load_json(sp, {}) or {}
    new, errors = scan(codes, state, a.offline, a.days, a.now)
    rows_all = []
    for n in new:
        print("NEW 3Y  %-6s %s  %s" % (n["code"], n.get("lodged_sydney"), n["headline"]))
        print("        " + n["url"])
        rows = []
        if a.read:
            try:
                text = notice_text(n["id"], a.offline)
            except Exception as e:
                text = None
                errors.append("%s %s: %s" % (n["code"], n["id"], e))
            if text:
                rows = parse_notice(text, A.parse_date(n["lodged_sydney"]) if n.get("lodged_sydney") else None,
                                    n["code"], n["id"])
                print_rows(rows)
            else:
                print("        (not read: open the PDF above)")
        state["seen"][n["id"]] = {"code": n["code"], "lodged": n.get("lodged_sydney"),
                                  "headline": n["headline"], "read": bool(rows)}
        rows_all += rows
    if rows_all:
        state.setdefault("rows", [])
        known = {(r.get("doc_id"), r.get("director"), r.get("date_of_change")) for r in state["rows"]}
        state["rows"] += [r for r in rows_all if (r.get("doc_id"), r.get("director"), r.get("date_of_change")) not in known]
    A.save_json(sp, state)
    if not new:
        print("No new director notices for %d code(s)." % len(codes))
    for e in errors:
        print("ERROR " + e, file=sys.stderr)
    return 0


def cmd_read(a):
    if a.file:
        if a.file.lower().endswith(".pdf"):
            text = pdf_to_text(read_bytes(a.file))
        else:
            text = read_text(a.file)
        doc_id = os.path.basename(a.file)
    else:
        doc_id = a.doc_id
        text = notice_text(doc_id, a.offline)
    if not text:
        print("Could not read the text (is pdftotext installed?). Open: %s" % A.announcement_pdf_url(a.doc_id or ""))
        return 1
    rows = parse_notice(text, A.parse_date(a.lodged) if a.lodged else None, A.code(a.code) if a.code else None, doc_id)
    if a.json:
        print(json.dumps(rows, indent=2))
    else:
        print_rows(rows)
    if a.save and rows:
        sp = state_path(a.dir)
        state = A.load_json(sp, {}) or {}
        state.setdefault("rows", []).extend(rows)
        A.save_json(sp, state)
    return 0 if rows else 1


def summarise(rows, days, now=None):
    t = A.now_sydney(now).date()
    since = t - dt.timedelta(days=days)
    by = {}
    for r in rows:
        if r["kind"] not in ("on_market_buy", "on_market_sale") or not r.get("date_of_change"):
            continue
        if A.parse_date(r["date_of_change"]) < since:
            continue
        s = by.setdefault(r["code"], {"code": r["code"], "buy_aud": 0.0, "sell_aud": 0.0,
                                       "buyers": set(), "sellers": set(), "unvalued": 0})
        v = r.get("value_aud")
        if not v:
            s["unvalued"] += 1
            v = 0.0
        if r["kind"] == "on_market_buy":
            s["buy_aud"] += v
            s["buyers"].add(r["director"])
        else:
            s["sell_aud"] += v
            s["sellers"].add(r["director"])
    out = []
    for s in by.values():
        out.append({"code": s["code"], "buy_aud": round(s["buy_aud"], 2), "sell_aud": round(s["sell_aud"], 2),
                    "net_aud": round(s["buy_aud"] - s["sell_aud"], 2), "directors_buying": len(s["buyers"]),
                    "directors_selling": len(s["sellers"]), "unvalued_rows": s["unvalued"],
                    "cluster": len(s["buyers"]) >= 2})
    return sorted(out, key=lambda x: (-x["directors_buying"], -x["net_aud"]))


def cmd_summary(a):
    state = A.load_json(state_path(a.dir), {}) or {}
    rows = state.get("rows", [])
    out = summarise(rows, a.days, a.now)
    if a.json:
        print(json.dumps(out, indent=2))
    else:
        if not out:
            print("No on-market director trades in the last %d days in trader/state/directors.json." % a.days)
        for s in out:
            print("%-6s buys %-10s sells %-10s net %-11s buyers %d sellers %d%s" % (
                s["code"], A.money(s["buy_aud"], 0), A.money(s["sell_aud"], 0), A.money(s["net_aud"], 0),
                s["directors_buying"], s["directors_selling"], "  CLUSTER" if s["cluster"] else ""))
    if a.merge_metrics:
        mp = A.path("metrics.json", a.dir)
        doc = A.load_json(mp, {"companies": []}) or {"companies": []}
        idx = {A.code(c.get("code") or c.get("ticker")): c for c in doc.get("companies", [])}
        for s in out:
            c = idx.get(s["code"])
            if c is None:
                c = {"code": s["code"], "ticker": s["code"]}
                doc["companies"].append(c)
            c["director_net_buy_aud_%dd" % a.days] = s["net_aud"]
            c["directors_buying_%dd" % a.days] = s["directors_buying"]
        A.save_json(mp, doc)
        print("merged into", mp)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir")
    p.add_argument("--now")
    p.add_argument("--offline")
    p.add_argument("--json", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--codes", nargs="*")
    s.add_argument("--universe", action="store_true")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--read", action="store_true")
    r = sub.add_parser("read")
    r.add_argument("doc_id", nargs="?")
    r.add_argument("--file")
    r.add_argument("--code")
    r.add_argument("--lodged", help="lodgement date YYYY-MM-DD, for the 5-business-day check")
    r.add_argument("--save", action="store_true")
    m = sub.add_parser("summary")
    m.add_argument("--days", type=int, default=90)
    m.add_argument("--merge-metrics", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "read" and not (a.doc_id or a.file):
        p.error("read needs a document key or --file")
    return {"scan": cmd_scan, "read": cmd_read, "summary": cmd_summary}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
