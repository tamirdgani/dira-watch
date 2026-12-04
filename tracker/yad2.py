"""Takes in one Yad2 check collected in the user's Chrome (docs/yad2-collect.js) and folds it into the
same state, history and dashboard as the other sources.

Usage:  python3 -m tracker.yad2 <collector-output.json>

The collector returns only what changed since the last check (new listings within the price limit, price
changes, and tracked listings that are gone), measured against docs/yad2-known.json. This rebuilds the full
current list from the stored state plus that delta, and runs the regular comparison on it.
"""
import json
import sys

from . import run as R

NAME = "yad2"
KEYS = ["t", "pr", "r", "m", "f", "st", "h", "n", "la", "lo", "img", "ad", "at", "tg", "imgs"]   # order of a v2 row
IMG = "https://img.yad2.co.il/Pic/"


def rows_of(got):
    """Collector output -> list of listing dicts. v2: compact rows (arrays or JSON strings); v1: dicts."""
    out = []
    for r in got.get("rows") or []:
        if isinstance(r, str):
            r = json.loads(r)
        x = dict(zip(KEYS, r))
        if x.get("img") and not str(x["img"]).startswith("http"):
            x["img"] = IMG + x["img"]
        if isinstance(x.get("imgs"), str):
            x["imgs"] = [IMG + p if not p.startswith("http") else p for p in x["imgs"].split("|") if p]
        if isinstance(x.get("tg"), str):
            x["tg"] = [t for t in x["tg"].split(",") if t]
        out.append(x)
    return out + list(got.get("new") or [])


def item_from(x, hood=""):
    t = x["t"]
    street, num = (x.get("st") or "").strip(), str(x.get("h") or "").strip()
    return {
        "id": f"yad2:{t}", "source": NAME,
        "url": f"https://www.yad2.co.il/realestate/item/{t}",
        "address": (f"{street} {num}".strip() + ", חולון") if street else "חולון",
        "street": street, "street_number": num, "neighbourhood": x.get("n") or hood,
        "lat": x.get("la"), "lng": x.get("lo"), "rooms": x.get("r"), "area": x.get("m"),
        "floor": None if x.get("f") is None else str(x["f"]), "price": x.get("pr") or None,
        "condition": None, "building_class": None,
        "poc": "private" if x.get("ad") == "private" else ("agent" if x.get("ad") else None),
        "image": x.get("img"), "images": x.get("imgs") or ([x["img"]] if x.get("img") else []),
        "source_first_seen": x.get("at"), "source_history": [],
        "tags": x.get("tg") or [],
    }


def item_from_record(rec, price=None):
    it = {k: rec.get(k) for k in R.TRACKED_FIELDS}
    it.update(id=rec["id"], source=NAME, price=price if price is not None else rec.get("price"), source_history=[])
    return it


def main(path):
    log = lambda *a: print(*a, flush=True)
    cfg = R.load_json(R.CONFIG, None)
    state = R.load_json(R.STATE, {"listings": {}, "events": [], "meta": {"runs": []}})
    with open(path, encoding="utf-8") as f:
        got = json.load(f)
    ts = R.now_iso()
    run = {"ts": ts, "sources": {}}

    if not got.get("ok"):
        reason = got.get("reason") or "unknown"
        if reason == "verification":   # Yad2 answered with a human check
            log(f"[yad2] FAILED: blocked by site (yad2 verification at page {got.get('page')}) - nothing changed")
        else:                           # the run itself failed (permission, timeout, script error)
            log(f"[yad2] FAILED: {got.get('error') or reason} - nothing changed")
        run["sources"][NAME] = {"ok": False, "error": f"yad2 {reason}"}
        status = 1
    else:
        R.prune_out_of_area(state, cfg)
        gone = set(got.get("gone") or [])
        prices = got.get("prices") or {}
        current = []
        for rec in state["listings"].values():
            if rec["source"] != NAME or rec["status"] != "active":
                continue
            t = rec["id"].split(":", 1)[1]
            if t in gone:
                continue
            current.append(item_from_record(rec, prices.get(t)))
        have = {i["id"] for i in current}
        hood = cfg.get("sources", {}).get(NAME, {}).get("neighbourhood_name", "")
        fresh = rows_of(got)
        for x in fresh:
            it = item_from(x, hood)
            if it["id"] not in have:
                current.append(it)
                have.add(it["id"])
        area_items = [i for i in current if R.in_area(i, cfg)]
        n_events = len(state["events"])
        healthy = R.process_source(NAME, area_items, state, cfg, ts, log)
        for t, d in (got.get("details") or {}).items():
            rec = state["listings"].get(f"yad2:{t}")
            if rec is None:
                continue
            p = d.get("p")
            if d.get("pd") and not rec.get("source_first_seen"):
                rec["source_first_seen"] = d["pd"]
            rec["details"] = {"elevator": d.get("e"), "parking": 1 if p else (0 if p is False else None),
                              "secure_room": d.get("s"), "renovated": d.get("rn"), "ts": ts,
                              "contact": {"type": rec.get("poc") and ("agent" if rec["poc"] == "agent" else "private"),
                                          "name": d.get("cn"), "office": d.get("ca")}}
        for t, paths in (got.get("imgs") or {}).items():
            rec = state["listings"].get(f"yad2:{t}")
            if rec is not None and paths:
                rec["images"] = [IMG + p if not p.startswith("http") else p for p in paths.split("|") if p]
        for t in got.get("detailsFailed") or []:
            rec = state["listings"].get(f"yad2:{t}")
            if rec is not None and not rec.get("details"):
                rec["details_error"] = {"reason": "עמוד המודעה ביד2 לא נטען", "ts": ts}
        for x in fresh:  # keep Yad2's own highlight tags on the record
            rec = state["listings"].get(f"yad2:{x['t']}")
            if rec is not None and x.get("tg"):
                rec["tags"] = x["tg"]
        new_events = state["events"][n_events:]
        run["sources"][NAME] = {"ok": True, "healthy": healthy, "fetched": got.get("seen"),
                                "total_reported": got.get("total"), "in_area": len(area_items),
                                "events": len(new_events), "details": len(got.get("details") or {})}
        log(f"[yad2] {got.get('seen')} listings seen on Yad2, {len(area_items)} tracked, {len(new_events)} events, "
            f"{len(got.get('details') or {})} details read")
        status = 0

    state["meta"]["runs"].append(run)
    state["meta"]["runs"] = state["meta"]["runs"][-500:]
    state["meta"]["last_run"] = ts
    R.save_json(R.STATE, state)
    R.export_dashboard(state, cfg)
    if status == 0:
        from . import alerts
        alerts.emit(alerts.listing_alerts(state, cfg, new_events), log)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
