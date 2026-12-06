"""Takes in one Madlan check collected in the user's Chrome (docs/madlan-collect.js) and folds it into the
same state, history and dashboard as before.

Usage:  python3 -m tracker.madlan_inbox <collector-output.json>

The collector reads the pages listed in docs/madlan-known.json and returns, for listings inside the area:
the current price of every tracked one it saw ("known"), a compact row for every listing that is not tracked
yet ("rows"), and the details read for a few listings. This rebuilds the full list of what was seen and runs
the regular comparison on it, exactly as the old Mac fetch did.
"""
import json
import sys

from . import run as R
from .sources.madlan import IMG_BASE

NAME = "madlan"


def item_from_row(row, slugs):
    if isinstance(row, str):
        row = json.loads(row)
    (bid, price, beds, area, floor, address, street, num, hood, lat, lng, cond, bclass, poc, first, hist, imgs, si) = row
    gallery = [IMG_BASE + p for p in (imgs or "").split("|") if p]
    history = []
    for h in (hist or "").split(";"):
        if h:
            date, pr, ev = (h.split("~") + ["", "", ""])[:3]
            history.append({"date": date, "price": float(pr) if "." in pr else int(pr), "event": ev or None})
    return {
        "id": f"madlan:{bid}", "source": NAME, "url": f"https://www.madlan.co.il/listings/{bid}",
        "address": address or f"{street} {num}".strip(), "street": street, "street_number": num,
        "neighbourhood": hood, "lat": lat, "lng": lng, "rooms": beds, "area": area, "floor": floor,
        "price": price, "condition": cond, "building_class": bclass, "poc": poc,
        "image": gallery[0] if gallery else None, "images": gallery,
        "source_first_seen": first, "source_history": history, "via": slugs[si] if si is not None else None,
    }


def item_from_record(rec, price, via):
    it = {k: rec.get(k) for k in R.TRACKED_FIELDS}
    it.update(id=rec["id"], source=NAME, price=price if price is not None else rec.get("price"),
              source_history=[], via=via)
    return it


def main(path):
    log = lambda *a: print(*a, flush=True)
    cfg = R.load_json(R.CONFIG, None)
    state = R.load_json(R.STATE, {"listings": {}, "events": [], "meta": {"runs": []}})
    with open(path, encoding="utf-8") as f:
        got = json.load(f)
    ts = R.now_iso()
    run = {"ts": ts, "sources": {}}
    new_events = []

    if not got.get("ok"):
        reason = got.get("reason") or "unknown"
        if reason == "verification":   # Madlan answered with a block / human check
            log(f"[madlan] FAILED: blocked by site (madlan {got.get('status')} at {got.get('page')}) - nothing changed")
        else:
            log(f"[madlan] FAILED: {got.get('error') or reason} - nothing changed")
        run["sources"][NAME] = {"ok": False, "error": f"madlan {reason}"}
        status = 1
    else:
        R.prune_out_of_area(state, cfg)
        meta = state["meta"]
        visits = meta.setdefault("page_visits", {})
        read = [{"slug": s, "pages": n} for s, n in got.get("read") or []]
        slugs = [r["slug"] for r in read]
        items = []
        for bid, (price, si) in (got.get("known") or {}).items():
            rec = state["listings"].get(f"madlan:{bid}")
            if rec is not None:
                items.append(item_from_record(rec, price, slugs[si] if si is not None and si < len(slugs) else None))
        have = {i["id"] for i in items}
        for row in got.get("rows") or []:
            it = item_from_row(row, slugs)
            if it["id"] not in have:
                items.append(it)
                have.add(it["id"])
        area_items = [i for i in items if R.in_area(i, cfg)]
        core = list(cfg["sources"][NAME].get("neighbourhood_slugs", []))
        new_slugs = {s for s in slugs if s not in visits}
        n_events = len(state["events"])
        healthy = R.process_source(NAME, area_items, state, cfg, ts, log, visited=set(slugs),
                                   new_slugs=new_slugs, core_slug=core[0] if core else None)
        for r in read:
            meta["visit_seq"] = meta.get("visit_seq", 0) + 1
            visits[r["slug"]] = {"ts": ts, "seq": meta["visit_seq"], "pages": r["pages"],
                                 "found": sum(1 for i in area_items if i.get("via") == r["slug"])}
        for bid, d in (got.get("details") or {}).items():
            rec = state["listings"].get(f"madlan:{bid}")
            if rec is None:
                continue
            kind, name, office, phone = (list(d.get("c") or []) + [None] * 4)[:4]
            contact = {"type": kind, "name": name, "office": office}
            if kind == "agent":
                contact["phone"] = phone
            rec["details"] = {"contact": contact, "elevator": d.get("e"), "parking": d.get("pk"),
                              "secure_room": d.get("s"), "ts": ts}
            rec.pop("details_error", None)
            log(f"  details: {rec['address']} - elevator={d.get('e')} parking={d.get('pk')} safe_room={d.get('s')}")
        by = state["meta"].setdefault("building_years", {})
        for key, year in (got.get("years") or {}).items():
            st, _, num = key.rpartition("|")
            k = R.building_key(st, num)
            if k and isinstance(year, int) and 1900 < year <= int(ts[:4]) + 3 and (by.get(k) or {}).get("src") != "gov":
                by[k] = {"year": year, "src": "madlan", "ts": ts}
        if got.get("years"):
            log(f"  building years: {len(got['years'])} buildings")
        for bid in got.get("detailsFailed") or []:
            rec = state["listings"].get(f"madlan:{bid}")
            if rec is not None:
                rec["details_error"] = {"reason": "עמוד המודעה לא זמין", "ts": ts}
        new_events = state["events"][n_events:]
        pages = sum(r["pages"] for r in read)
        run["sources"][NAME] = {"ok": True, "healthy": healthy, "fetched": got.get("seen"), "in_area": len(area_items),
                                "events": len(new_events), "pages": slugs, "via": "chrome"}
        log(f"[madlan] {pages} pages, {got.get('seen')} listings seen, {len(area_items)} in area, "
            f"{len(new_events)} events, {len(got.get('details') or {})} details read")
        status = 0

    added = R.backfill_from_history(state)
    if added:
        log(f"history: {added} events reconstructed from the source's own price history")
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
