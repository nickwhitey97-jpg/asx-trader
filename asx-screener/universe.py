#!/usr/bin/env python3
"""Build and maintain the list of ASX codes the other skills scan.

    python3 universe.py build                    # largest 200 ASX companies by market cap -> trader/universe.json
    python3 universe.py build --top 50           # a smaller list
    python3 universe.py build --exclude NEM      # leave out codes you do not want
    python3 universe.py add ELS SIQ              # apply an S&P/ASX 200 rebalance by hand
    python3 universe.py remove EVT
    python3 universe.py show

What "ASX 200" means here: S&P's official constituent file is paid data, so
`build` takes the largest companies by total market capitalisation from the
company directory behind asx.com.au. That tracks the S&P/ASX 200 closely but
not exactly (S&P uses free-float market cap and liquidity, and reviews it
quarterly: announced the first Friday of March, June, September and December).
Foreign companies quoted here as CDIs can show their whole global market cap;
check the top of the list and --exclude any you do not want. Use add/remove to
apply S&P's published changes.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402

DIRECTORY = A.ASX_API + "/companies/directory?page=%d&itemsPerPage=%d&order=descending&orderBy=marketCap&includeFilterOptions=false"


def parse_directory(payload):
    data = payload.get("data", payload)
    out = []
    for it in data.get("items", []):
        c = it.get("symbol") or it.get("code")
        if not c:
            continue
        out.append({"code": A.code(c), "name": (it.get("displayName") or "").strip(),
                    "industry": it.get("industry"), "market_cap": it.get("marketCap"),
                    "status": it.get("statusCode") or ""})
    return out


def build(top, exclude, offline=None, per_page=50):
    rows, page = [], 0
    while len(rows) < top + len(exclude) + 10 and page < 20:
        if offline:
            p = os.path.join(offline, "directory-%d.json" % page)
            if not os.path.exists(p):
                break
            payload = A.load_json(p)
        else:
            payload = A.http_json(DIRECTORY % (page, per_page))
        got = parse_directory(payload)
        if not got:
            break
        rows += got
        page += 1
    seen, out = set(), []
    for r in rows:
        if r["code"] in exclude or r["code"] in seen or not r.get("market_cap"):
            continue
        seen.add(r["code"])
        out.append(r)
        if len(out) >= top:
            break
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir")
    p.add_argument("--offline")
    p.add_argument("--now")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--top", type=int, default=200)
    b.add_argument("--exclude", nargs="*", default=[])
    ad = sub.add_parser("add")
    ad.add_argument("codes", nargs="+")
    rm = sub.add_parser("remove")
    rm.add_argument("codes", nargs="+")
    sub.add_parser("show")
    a = p.parse_args(argv)
    up = A.path("universe.json", a.dir)
    doc = A.load_json(up, {"codes": []}) or {"codes": []}
    if a.cmd == "build":
        exclude = {A.code(x) for x in a.exclude} | {A.code(x) for x in doc.get("exclude", [])}
        rows = build(a.top, exclude, a.offline)
        doc = {"name": "ASX top %d by market cap (S&P/ASX %d proxy)" % (a.top, a.top),
               "as_of": A.now_sydney(a.now).date().isoformat(),
               "source": "asx.com.au company directory, ordered by market cap",
               "exclude": sorted(exclude), "codes": rows}
        A.save_json(up, doc)
        print("wrote %s: %d codes. Largest: %s" % (up, len(rows), ", ".join(r["code"] for r in rows[:10])))
    elif a.cmd == "add":
        have = {x["code"] for x in doc["codes"]}
        for c in map(A.code, a.codes):
            if c not in have:
                doc["codes"].append({"code": c, "name": "", "added_by_hand": True})
        doc["exclude"] = [x for x in doc.get("exclude", []) if x not in map(A.code, a.codes)]
        A.save_json(up, doc)
        print("now %d codes" % len(doc["codes"]))
    elif a.cmd == "remove":
        gone = set(map(A.code, a.codes))
        doc["codes"] = [x for x in doc["codes"] if x["code"] not in gone]
        doc["exclude"] = sorted(set(doc.get("exclude", [])) | gone)
        A.save_json(up, doc)
        print("now %d codes" % len(doc["codes"]))
    else:
        print("%s (%s, %d codes)" % (doc.get("name", "universe"), doc.get("as_of", "?"), len(doc["codes"])))
        for x in doc["codes"]:
            cap = x.get("market_cap")
            print("%-6s %-40s %-28s %s" % (x["code"], (x.get("name") or "")[:40], (x.get("industry") or "")[:28],
                                          A.money(cap / 1e9, 1) + "bn" if cap else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
