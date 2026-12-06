#!/usr/bin/env python3
"""Turn a screener shortlist, or your own picks, into trader/targets.json.

    python3 targets.py --shortlist trader/shortlist.json --top 5            # equal weights
    python3 targets.py --shortlist trader/shortlist.json --top 5 --by-score # weights follow the score
    python3 targets.py --weights BHP=30,CSL=25,WES=25,CBA=20                # your own

asx-budget sizes trader/targets.json to your money; asx-rebalance keeps you there.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asxlib as A  # noqa: E402


def from_shortlist(sl, top, by_score):
    rows = sl.get("passed", [])[:top]
    if not rows:
        raise ValueError("the shortlist has no passing companies")
    if by_score and all(r.get("score") is not None for r in rows) and sum(r["score"] for r in rows) > 0:
        raw = {A.code(r["ticker"]): max(r["score"], 0.01) for r in rows}
    else:
        raw = {A.code(r["ticker"]): 1.0 for r in rows}
    names = {A.code(r["ticker"]): r.get("name") for r in rows}
    return raw, names


def finish(raw, names=None):
    tot = sum(raw.values())
    w = {k: round(100.0 * v / tot, 2) for k, v in raw.items()}
    drift = round(100.0 - sum(w.values()), 2)
    if drift:
        k = max(w, key=w.get)
        w[k] = round(w[k] + drift, 2)
    return [{"code": k, "ticker": k, "name": (names or {}).get(k), "weight": v} for k, v in w.items()]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--shortlist")
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--by-score", action="store_true")
    p.add_argument("--weights")
    p.add_argument("--dir")
    p.add_argument("--now")
    a = p.parse_args(argv)
    if a.weights:
        raw = {}
        for part in a.weights.split(","):
            k, v = part.split("=")
            raw[A.code(k)] = float(v)
        weights, source = finish(raw), "your own weights"
    elif a.shortlist:
        sl = A.load_json(a.shortlist)
        if not sl:
            print("No shortlist at %s." % a.shortlist, file=sys.stderr)
            return 2
        raw, names = from_shortlist(sl, a.top, a.by_score)
        weights = finish(raw, names)
        source = "screen: %s (top %d, %s)" % (sl.get("name"), a.top, "score-weighted" if a.by_score else "equal weight")
    else:
        p.error("pass --shortlist or --weights")
    doc = {"source": source, "as_of": A.now_sydney(a.now).date().isoformat(), "weights": weights}
    A.save_json(A.path("targets.json", a.dir), doc)
    for w in weights:
        print("%-6s %6.2f%%  %s" % (w["code"], w["weight"], w.get("name") or ""))
    print("wrote", A.path("targets.json", a.dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
