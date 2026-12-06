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
    r"Example: on-market trade, off-market trade, exercise of options, issue of securities under\s+dividend reinvestment plan, participation in buy-back",
    r"\(including registered holder\)",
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
    """One PDF can carry several notices; split at each 'Name of Director'."""
    idx = [m.start() for m in re.finditer(r"Name\s+of\s+Director", text)]
    if len(idx) <= 1:
        return [text]
    head = text[: idx[0]]
    parts = []
    for i, start in enumerate(idx):
        end = idx[i + 1] if i + 1 < len(idx) else len(text)
        parts.append(head + text[start:end])
    return parts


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


def parse_date_text(s):
    """Last date mentioned in s: '12 November 2026', '12/11/2026', '12-Nov-26', '12 Nov 26'."""
    if not s:
        return None
    s = s.replace(",", " ")
    found = []
    for m in re.finditer(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([A-Za-z]{3,9})[\s\-/.]+(\d{2,4})", s):
        mon = MONTHS.get(m.group(2)[:3].lower())
        if mon:
            y = int(m.group(3))
            y += 2000 if y < 100 else 0
            try:
                found.append((m.start(), dt.date(y, mon, int(m.group(1)))))
            except ValueError:
                pass
    for m in re.finditer(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", s):
        y = int(m.group(3))
        y += 2000 if y < 100 else 0
        try:
            found.append((m.start(), dt.date(y, int(m.group(2)), int(m.group(1)))))
        except ValueError:
            pass
    if not found:
        return None
    return sorted(found)[-1][1]


NIL = re.compile(r"^\s*(nil|n/?a|none|not\s+applicable|-|0)\b", re.I)


def share_count(s):
    """Sum the share counts in a field such as '5,949 Ordinary Shares  433 Ordinary Shares'.
    Returns (count, sure)."""
    if not s or NIL.match(s):
        return 0, True
    s2 = re.sub(r"\$\s*[\d,]+(\.\d+)?", " ", s)                 # money is not a count
    s2 = re.sub(r"\b(19|20)\d{2}\b", " ", s2)                    # years
    s2 = re.sub(r"\d+(\.\d+)?\s*(%|cents?|c\b)", " ", s2, flags=re.I)
    s2 = re.sub(r"\b(no\.?|number|a/c|account|fund)\s*\d+\b", " ", s2, flags=re.I)
    nums = [int(n.replace(",", "")) for n in re.findall(r"(?<![\d.])\d{1,3}(?:,\d{3})+(?![\d.])|(?<![\d.,])\d+(?![\d.,])", s2)]
    nums = [n for n in nums if n > 0]
    if not nums:
        return None, False
    return sum(nums), len(nums) == 1


def money_in(s):
    """(total A$, per-share A$) from a consideration field."""
    if not s or NIL.match(s):
        return 0.0, None
    total, per = None, None
    for m in re.finditer(r"\$\s*([\d,]+(?:\.\d+)?)\s*(per\s+(share|security|unit)|each|/\s*share)?", s, re.I):
        v = float(m.group(1).replace(",", ""))
        if m.group(2):
            per = v if per is None else per
        else:
            total = (total or 0) + v
    m = re.search(r"([\d.]+)\s*cents?\s*per", s, re.I)
    if m and per is None:
        per = float(m.group(1)) / 100
    return total, per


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
ON_SALE = re.compile(r"on[- ]?market\s+(sale|disposal|sell)|\bsold\b|\bsale\b|\bdispos", re.I)
ON_BUY = re.compile(r"on[- ]?market\s+(purchase|acquisition|buy)|\bpurchas|\bbought\b", re.I)


def classify_detail(nature, acquired, disposed):
    """(kind, notes). notes say what else the notice mentions."""
    n = (nature or "").lower()
    if re.search(r"\bon[- ]?market\b", n) and not re.search(r"\boff[- ]?market\b", n):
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


def parse_notice(text, lodged=None, asx_code=None, doc_id=None):
    """Parse one or more Appendix 3Y notices from pdftotext output."""
    text = clean_text(text)
    rows = []
    for part in split_notices(text):
        f = extract_fields(part)
        if not f.get("director"):
            continue
        acq, s1 = share_count(f.get("acquired"))
        dis, s2 = share_count(f.get("disposed"))
        total, per = money_in(f.get("consideration"))
        changed = parse_date_text(f.get("date_of_change"))
        kind, notes = classify_detail(f.get("nature"), acq, dis)
        if kind == "on_market_sale" and acq:
            qty = dis or 0          # the value is for the shares sold, not the plan shares
        elif kind == "on_market_buy" and dis:
            qty = acq or 0
        else:
            qty = (acq or 0) + (dis or 0)
        if total is None and per is not None and qty:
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
