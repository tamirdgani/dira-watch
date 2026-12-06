"""Reported deals from the government real-estate site (nadlan.gov.il), collected in the user's browser by
docs/deals-collect.js. This keeps the history in data/deals.json and publishes docs/deals.json (for the
dashboard) and docs/deals-known.json (what the collector should skip next time).

Usage:  python3 -m tracker.deals <collector-output.json>
"""
import json
import os
import re
import sys

from . import run as R

STATE = os.path.join(R.ROOT, "data", "deals.json")
DASH = os.path.join(R.ROOT, "docs", "deals.json")
KNOWN = os.path.join(R.ROOT, "docs", "deals-known.json")
COLS = ["address", "sqm", "date", "price", "gush", "type", "rooms", "floor_text", "trend", "nonstandard"]

ORD = {"קרקע": 0, "מרתף": -1, "ראשונה": 1, "שניה": 2, "שנייה": 2, "שלישית": 3, "רביעית": 4, "חמישית": 5,
       "שישית": 6, "שביעית": 7, "שמינית": 8, "תשיעית": 9, "עשירית": 10}
UNITS = {"אחת": 1, "אחד": 1, "שתים": 2, "שתיים": 2, "שלוש": 3, "ארבע": 4, "חמש": 5, "שש": 6, "שבע": 7,
         "שמונה": 8, "תשע": 9}
TENS = {"עשרים": 20, "שלושים": 30, "ארבעים": 40}


def floor_number(text):
    """'שישית' -> 6, 'תשע עשרה' -> 19, 'עשרים ואחת' -> 21, 'חמישית + שישית' -> 5 (the lower floor)."""
    t = re.split(r"[+,]", re.sub(r"[\u200e\u200f]", "", text or ""))[0].strip()
    if t.startswith("קומה"):
        t = t[4:].strip()
    if not t or t == "לא ידוע":
        return None
    if t in ORD:
        return ORD[t]
    words = t.replace("ו", " ", 1).split() if t.split()[0] in TENS else t.split()
    if len(words) == 2 and words[1] in ("עשרה", "עשר") and words[0] in UNITS:
        return 10 + UNITS[words[0]]
    if words and words[0] in TENS:
        return TENS[words[0]] + (UNITS.get(words[1].lstrip("ו"), 0) if len(words) > 1 else 0)
    m = re.search(r"-?\d+", t)
    return int(m.group()) if m else None


def parse_row(r):
    x = dict(zip(COLS, json.loads(r) if isinstance(r, str) else r))
    d, m, y = (x["date"] or "0/0/0").split("/")
    addr = (x["address"] or "").strip()
    mnum = re.match(r"^(.*?)\s+(\d+[א-ת]?)$", addr)
    try:
        rooms = float(x["rooms"]) if x["rooms"] not in ("", None) else None
    except ValueError:
        rooms = None
    try:
        sqm = float(x["sqm"]) if x["sqm"] not in ("", None) else None
    except ValueError:
        sqm = None
    return {
        "key": f"{x['gush']}|{x['date']}|{x['price']}",
        "address": addr, "street": mnum.group(1) if mnum else addr, "street_number": mnum.group(2) if mnum else "",
        "sqm": sqm, "date": f"{y}-{int(m):02d}-{int(d):02d}", "price": x["price"], "gush": x["gush"],
        "type": x["type"], "rooms": rooms, "floor_text": x["floor_text"], "floor": floor_number(x["floor_text"]),
        "trend": x["trend"] or "", "nonstandard": bool(x["nonstandard"]),
    }


def main(path):
    log = lambda *a: print(*a, flush=True)
    with open(path, encoding="utf-8") as f:
        got = json.load(f)
    state = R.load_json(STATE, {"deals": {}, "runs": [], "meta": {}})
    ts = R.now_iso()
    if not got.get("ok"):
        if got.get("reason") in ("no-table", "paging"):   # the table did not appear: possibly a human check
            log(f"[deals] FAILED: blocked by site (nadlan {got.get('reason')} at page {got.get('page')}) - nothing changed")
        else:
            log(f"[deals] FAILED: {got.get('error') or got.get('reason')} - nothing changed")
        state["runs"].append({"ts": ts, "ok": False, "error": got.get("reason")})
        status = 1
    else:
        baseline = not state["deals"] or bool(got.get("backfill"))   # history, not "newly reported"
        added = 0
        fresh = []
        for r in got.get("rows") or []:
            d = parse_row(r)
            if d["key"] in state["deals"]:
                continue
            d.update(first_seen=ts, baseline=baseline)
            state["deals"][d["key"]] = d
            fresh.append(d)
            added += 1
        ys = got.get("years") or {}
        if ys:
            have = state["meta"].setdefault("year_addresses", [])
            tstate = R.load_json(R.STATE, None)
            by = tstate["meta"].setdefault("building_years", {})
            for addr, (year, floors) in ys.items():
                mnum = re.match(r"^(.*?)\s+(\d+)", addr.strip())
                k = mnum and R.building_key(mnum.group(1), mnum.group(2))
                if k and isinstance(year, int) and 1900 < year <= int(ts[:4]) + 5:
                    by[k] = {"year": year, "floors": floors, "src": "gov", "ts": ts}
                if addr not in have:
                    have.append(addr)
            R.save_json(R.STATE, tstate)
            R.export_dashboard(tstate, R.load_json(R.CONFIG, None))
            log(f"[deals] construction year for {len(ys)} buildings")
        state["runs"].append({"ts": ts, "ok": True, "new": 0 if baseline else added, "total_reported": got.get("total")})
        log(f"[deals] {added} deals {'saved as the starting point' if baseline else 'newly reported'}, "
            f"{len(state['deals'])} stored, the site lists {got.get('total')} in the neighbourhood")
        status = 0
    state["runs"] = state["runs"][-300:]
    state["meta"]["last_run"] = ts
    R.save_json(STATE, state)
    deals = sorted(state["deals"].values(), key=lambda d: d["date"], reverse=True)
    R.save_json(DASH, {"generated_at": ts, "neighbourhood": "קרית פנחס איילון, חולון",
                       "source_url": "https://www.nadlan.gov.il/?view=neighborhood&id=65210428&page=deals",
                       "runs": state["runs"][-30:], "deals": deals}, compact=True)
    R.save_json(KNOWN, {"keys": [d["key"] for d in deals[:300]],
                        "haveYears": state["meta"].get("year_addresses", [])}, compact=True)
    if status == 0:
        from . import alerts
        alerts.emit(alerts.deal_alerts(fresh, R.load_json(R.CONFIG, {})), log)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
