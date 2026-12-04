"""Which of this run's changes deserve a macOS notification.

A run prints one line per alert:  ALERT<TAB>subtitle<TAB>message
and the shell scripts in mac/ turn those lines into notifications.

An apartment "matches" when it passes the dashboard's filters (config.json -> display): room range, the
price limit, and the required features (elevator / parking / safe room) when they are known. Unknown
features do not block an alert; the message says they were not checked yet.
"""
from datetime import timedelta

from . import run as R

FEATURES = {"elevator": ("מעלית", lambda d: d.get("elevator") is True),
            "parking": ("חניה", lambda d: (d.get("parking") or 0) >= 1),
            "secure_room": ("ממ״ד", lambda d: d.get("secure_room") is True)}
SITE = {"madlan": "מדלן", "yad2": "יד2"}
MAX_SINGLE = 3   # more than this in one run -> one summary notification


def _ils(n):
    return f"₪{n:,.0f}" if n else "ללא מחיר"


def _group(listings, rec):
    g = rec.get("group") or rec["id"]
    return [o for o in listings.values() if (o.get("group") or o["id"]) == g]


def matches(rec, listings, cfg):
    """(matches, note). Details come from any ad of the same apartment."""
    disp = cfg.get("display", {})
    lo, hi = disp.get("rooms_min", 0), disp.get("rooms_max", 99)
    if not (lo <= (rec.get("rooms") or 0) <= hi):
        return False, ""
    mp = cfg.get("max_price")
    if mp and rec.get("price") and rec["price"] > mp:
        return False, ""
    req = disp.get("require") or []
    if not req:
        return True, ""
    details = next((o["details"] for o in _group(listings, rec) if o.get("details")), None)
    if not details:
        return True, "מעלית/חניה/ממ״ד טרם נבדקו"
    return all(FEATURES[k][1](details) for k in req if k in FEATURES), ""


def _describe(rec):
    bits = [rec.get("address") or "", f"{rec['rooms']:g} חד׳" if rec.get("rooms") else "",
            f"{rec['area']:g} מ״ר" if rec.get("area") else "", f"קומה {rec['floor']}" if rec.get("floor") not in (None, "") else ""]
    return " · ".join(b for b in bits if b)


def listing_alerts(state, cfg, events):
    """Alerts for listing events produced by this run (events = the new tail of state['events'])."""
    listings = state["listings"]
    R.assign_groups(listings)
    out = []
    for e in events:
        if e.get("by") == "source":
            continue  # history from before tracking: not news
        rec = listings.get(e["id"])
        if not rec:
            continue
        ok, note = matches(rec, listings, cfg)
        if not ok:
            continue
        site = SITE.get(rec.get("source"), "")
        if e["type"] == "new":
            # already known from another site's ad -> not a new apartment
            ts = R._parse(e["ts"])
            if any(o is not rec and o.get("first_seen") and R._parse(o["first_seen"]) < ts - timedelta(hours=1)
                   for o in _group(listings, rec)):
                continue
            out.append((f"דירה חדשה מתאימה · {site}", f"{_describe(rec)} · {_ils(e.get('new_price'))}" + (f" ({note})" if note else "")))
        elif e["type"] in ("price_change", "relisted") and e.get("old_price") and e.get("new_price") and e["new_price"] < e["old_price"]:
            pct = (e["old_price"] - e["new_price"]) / e["old_price"] * 100
            what = "ירידת מחיר" if e["type"] == "price_change" else "פורסמה מחדש בזול יותר"
            out.append((f"{what} {pct:.1f}% · {site}", f"{_describe(rec)} · מ-{_ils(e['old_price'])} ל-{_ils(e['new_price'])}"))
    return out


def deal_alerts(deals, cfg):
    """Alerts for newly reported deals (not the starting batch) in the room range."""
    disp = cfg.get("display", {})
    lo, hi = disp.get("rooms_min", 0), disp.get("rooms_max", 99)
    out = []
    for d in deals:
        if d.get("baseline") or not (lo <= (d.get("rooms") or 0) <= hi):
            continue
        ppm = f" · ₪{d['price'] / d['sqm']:,.0f} למ״ר" if d.get("price") and d.get("sqm") else ""
        where = d.get("address") or f"בניין חדש (גוש {d.get('gush')})"
        out.append(("עסקה חדשה דווחה בשכונה", f"{where} · {d['rooms']:g} חד׳ · {_ils(d.get('price'))}{ppm} · {d['date'][8:10]}/{d['date'][5:7]}"))
    return out


def emit(alerts, log=print):
    if len(alerts) > MAX_SINGLE:
        heads = {}
        for sub, _ in alerts:
            key = sub.split(" · ")[0]
            heads[key] = heads.get(key, 0) + 1
        summary = ", ".join(f"{n} × {k}" for k, n in heads.items())
        alerts = [("כמה שינויים בבת אחת", summary + ". פרטים בדשבורד.")]
    for sub, msg in alerts:
        log(f"ALERT\t{sub}\t{msg}")
