"""One tracking run: fetch every source, diff against stored state, record events, export dashboard data.

Usage:  python -m tracker.run
"""
import json
import math
import re
import os
import random
import sys
import time
from datetime import datetime, timezone

from .dedupe import assign_groups
from .sources import SOURCES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "config.json")
STATE = os.path.join(ROOT, "data", "state.json")
DASH = os.path.join(ROOT, "docs", "data.json")

TRACKED_FIELDS = ("address", "street", "street_number", "neighbourhood", "lat", "lng", "rooms", "area",
                  "floor", "condition", "building_class", "poc", "image", "images", "url", "source_first_seen")


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def dist_m(lat1, lng1, lat2, lng2):
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def in_area(item, cfg):
    hood = item.get("neighbourhood") or ""
    if any(k in hood for k in cfg.get("neighbourhood_keywords", [])):
        return True
    if item.get("lat") is None or item.get("lng") is None:
        return False
    c = cfg["center"]
    return dist_m(c["lat"], c["lng"], item["lat"], item["lng"]) <= cfg["radius_m"]


def unit_key(item):
    """Identifies the physical apartment across different ads (used for re-list detection)."""
    street = (item.get("street") or "").replace(" ", "")
    if not street:
        return None
    area = item.get("area") or 0
    return f"{street}|{item.get('street_number') or ''}|{item.get('rooms')}|{item.get('floor')}|{round(area / 5)}"


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, obj, compact=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def find_previous_ad(item, listings, source=None):
    """An earlier ad for the same apartment on the same site (another site's copy of the ad is not a re-list)."""
    key = unit_key(item)
    if not key:
        return None
    best = None
    for other in listings.values():
        if other["id"] == item["id"] or unit_key(other) != key or (source and other.get("source") != source):
            continue
        if best is None or (other.get("last_seen") or "") > (best.get("last_seen") or ""):
            best = other
    return best


def process_source(name, fetched, state, cfg, ts, log, visited=None, new_slugs=(), core_slug=None):
    """Diffs one source's results against the stored state.

    visited:   the search pages fully read this run. A listing counts as missing only when every page that
               ever returned it was read this run (neighbourhoods are checked on rotation).
    new_slugs: pages read for the first time; listings found only there are a starting point, not "new".
    """
    listings, events = state["listings"], state["events"]
    baseline = not any(l["source"] == name for l in listings.values())
    visited = set(visited or [])
    via_of = lambda l: set(l.get("via") or ([core_slug] if core_slug else []))
    relevant = [l for l in listings.values() if l["source"] == name and l["status"] == "active"
                and (not visited or via_of(l) <= visited)]
    fetched_ids = {i["id"] for i in fetched}
    seen_relevant = sum(1 for l in relevant if l["id"] in fetched_ids)
    healthy = baseline or not relevant or seen_relevant >= cfg.get("min_healthy_ratio", 0.6) * len(relevant)
    if not healthy:
        log(f"  {name}: only {seen_relevant} of {len(relevant)} expected listings returned - skipping removals this run")

    for item in fetched:
        cur = listings.get(item["id"])
        via = item.get("via")
        if cur is None:
            hist = [{"date": h["date"], "price": h["price"], "by": "source", "event": h.get("event")}
                    for h in item.get("source_history", []) if h.get("date")]
            if not hist or hist[-1]["price"] != item["price"]:
                hist.append({"date": ts, "price": item["price"], "by": "tracker"})
            first_look = baseline or (via in new_slugs)
            rec = {k: item.get(k) for k in TRACKED_FIELDS}
            rec.update(id=item["id"], source=name, price=item["price"], status="active", first_seen=ts,
                       last_seen=ts, missed=0, price_history=hist, baseline=first_look)
            if via:
                rec["via"] = [via]
            if not first_look:
                prev = find_previous_ad(item, listings, name)
                if prev and prev.get("price") and prev["price"] != item["price"]:
                    rec["relist_of"] = prev["id"]
                    events.append(dict(ts=ts, type="relisted", id=item["id"], prev_id=prev["id"],
                                       old_price=prev["price"], new_price=item["price"]))
                else:
                    events.append(dict(ts=ts, type="new", id=item["id"], new_price=item["price"]))
            listings[item["id"]] = rec
            continue

        for k in TRACKED_FIELDS:
            if item.get(k) is not None:
                cur[k] = item[k]
        if via:
            cur["via"] = sorted(via_of(cur) | {via})
        cur["last_seen"], cur["missed"] = ts, 0
        if cur["status"] == "removed":
            cur["status"] = "active"
            cur.pop("removed_at", None)
            events.append(dict(ts=ts, type="back", id=cur["id"], new_price=item["price"]))
        if item["price"] and cur.get("price") and item["price"] != cur["price"]:
            events.append(dict(ts=ts, type="price_change", id=cur["id"],
                               old_price=cur["price"], new_price=item["price"]))
            cur["price_history"].append({"date": ts, "price": item["price"], "by": "tracker"})
        cur["price"] = item["price"] or cur.get("price")

    if healthy:
        for l in relevant:
            if l["id"] in fetched_ids:
                continue
            l["missed"] = l.get("missed", 0) + 1
            if l["missed"] >= cfg.get("removal_after_missed_runs", 2):
                l["status"], l["removed_at"] = "removed", ts
                events.append(dict(ts=ts, type="removed", id=l["id"], old_price=l.get("price")))
    return healthy


def plan_pages(scfg, meta, log):
    """Which neighbourhood pages to read this run: the core ones always, then nearby ones on rotation,
    least recently read first, within a page budget."""
    core = list(scfg.get("neighbourhood_slugs", []))
    nearby = [n for n in scfg.get("nearby_slugs", []) if n not in core]
    visits = meta.setdefault("page_visits", {})
    order = sorted(nearby, key=lambda n: visits.get(n, {}).get("seq", -1))  # never read first, then oldest read
    return core, order


HISTORY_MERGE_HOURS = 6      # price edits this close together are one change (typo fixes, quick re-edits)
HISTORY_NEW_DAYS = 30        # a listing counts as "new" from the source's history only if published this recently


def _parse(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def history_events(rec, now):
    """Events reconstructed from the price history the source itself reports (before we started watching).

    Edits within HISTORY_MERGE_HOURS of each other collapse into one point with the last price, so an ad
    that was corrected minutes after publishing does not show as a price change."""
    pts = sorted((h for h in rec.get("price_history", []) if h.get("by") == "source" and h.get("date") and h.get("price")),
                 key=lambda h: h["date"])
    merged = []
    for h in pts:
        if merged and (_parse(h["date"]) - _parse(merged[-1]["last"])).total_seconds() <= HISTORY_MERGE_HOURS * 3600:
            merged[-1].update(price=h["price"], last=h["date"])
        else:
            merged.append({"date": h["date"], "last": h["date"], "price": h["price"], "event": h.get("event")})
    out = []
    for i, p in enumerate(merged):
        if i == 0:
            fresh = (now - _parse(p["date"])).days <= HISTORY_NEW_DAYS
            if p["event"] == "new" and fresh and rec.get("baseline"):
                out.append(dict(ts=p["date"], type="new", id=rec["id"], new_price=p["price"], by="source"))
            continue
        prev = merged[i - 1]["price"]
        if p["price"] != prev:
            out.append(dict(ts=p["last"], type="price_change", id=rec["id"], old_price=prev, new_price=p["price"], by="source"))
    return out


def backfill_from_history(state):
    """Adds history-based events that are not in the log yet. Idempotent: safe to call on every run."""
    now = datetime.now(timezone.utc)
    have = {(e["id"], e["type"], e["ts"]) for e in state["events"]}
    added = 0
    for rec in state["listings"].values():
        for e in history_events(rec, now):
            if (e["id"], e["type"], e["ts"]) not in have:
                state["events"].append(e)
                have.add((e["id"], e["type"], e["ts"]))
                added += 1
    state["events"].sort(key=lambda e: e["ts"])
    return added


def export_dashboard(state, cfg):
    listings = state["listings"]
    assign_groups(listings)   # same apartment on several sites / posted twice -> one group
    for l in listings.values():   # repair image addresses saved with a double slash (fixed in the source)
        if l.get("image") and "300//" in l["image"]:
            l["image"] = l["image"].replace("300//", "300/")
    years = state["meta"].get("building_years", {})
    by_street = {}
    for k, v in years.items():
        by_street.setdefault(k.split("|")[0], []).append(v["year"])
    for l in listings.values():
        l.pop("street_years", None)
        if not l.get("street_number") and l.get("street"):
            ys = sorted(by_street.get(norm_street(l["street"]), []))
            if len(ys) >= 2:   # no house number: the range of buildings on that street, as an estimate
                l["street_years"] = [ys[0], ys[len(ys) // 2], ys[-1], len(ys)]
        y = years.get(building_key(l.get("street"), l.get("street_number")) or "")
        if y:
            l["building_year"] = y["year"]
            if y.get("floors"):
                l["building_floors"] = y["floors"]
    out = {
        "generated_at": state["meta"].get("last_run"),
        "area_name": cfg["area_name"],
        "center": cfg["center"],
        "radius_m": cfg["radius_m"],
        "max_price": cfg.get("max_price"),
        "display": cfg.get("display", {}),
        "page_visits": state["meta"].get("page_visits", {}),
        "schedule": cfg.get("schedule", {}),
        "pages_config": {"core": cfg["sources"].get("madlan", {}).get("neighbourhood_slugs", []), "nearby": cfg["sources"].get("madlan", {}).get("nearby_slugs", [])},
        "runs": state["meta"]["runs"][-60:],
        "listings": list(listings.values()),
        "events": state["events"][-3000:],
    }
    save_json(DASH, out, compact=True)
    disp = cfg.get("display", {})
    lo, hi = disp.get("rooms_min", 0), disp.get("rooms_max", 99)
    y2 = [l for l in listings.values() if l["source"] == "yad2" and l["status"] == "active"]
    save_json(os.path.join(ROOT, "docs", "yad2-known.json"), {
        "active": {l["id"].split(":", 1)[1]: l.get("price") for l in y2},
        "needImages": [l["id"].split(":", 1)[1] for l in y2 if not l.get("images")][:20],
        "needDetails": [l["id"].split(":", 1)[1] for l in sorted(y2, key=lambda l: l.get("first_seen", ""), reverse=True)
                        if (not l.get("details") or "contact" not in l["details"]) and not group_has_details(listings, l)
                        and lo <= (l.get("rooms") or 0) <= hi][:20],
    }, compact=True)
    export_madlan_known(state, cfg)


def norm_street(street):
    s = re.sub(r'["\'׳״.]|רחוב', "", street or "")
    words = [w[1:] if w.startswith("ה") and len(w) > 3 else w for w in re.split(r"[\s\-]+", s) if w]
    words = [w for w in words if w not in ("אלוף", "שדרות", "שד")] or words   # "האלוף אהרון יריב" = "אהרון יריב"
    return "".join(sorted(words))


def building_key(street, number):
    """Same building across sources: street words (any order, no quotes, no leading ה) + house number."""
    try:
        n = int(re.match(r"\s*(\d+)", str(number)).group(1))
    except (TypeError, AttributeError):
        return None
    st = norm_street(street)
    return f"{st}|{n}" if st else None


def export_madlan_known(state, cfg):
    """What the Chrome collector (docs/madlan-collect.js) needs: tracked ids and prices, the pages to read
    this time (core + the nearby page due on rotation), the area test, and which listings need details."""
    scfg = cfg["sources"].get("madlan", {})
    meta = state["meta"]
    core, nearby = plan_pages(scfg, meta, lambda *a: None)
    slugs = core + nearby[:max(0, int(scfg.get("nearby_pages_per_run", 1)))]
    mine = [l for l in state["listings"].values() if l["source"] == "madlan"]
    ts = meta.get("last_run") or now_iso()
    save_json(os.path.join(ROOT, "docs", "madlan-known.json"), {
        "active": {l["id"].split(":", 1)[1]: l.get("price") for l in mine if l["status"] == "active"},
        "tracked": [l["id"].split(":", 1)[1] for l in mine],
        "slugs": slugs, "max_pages": scfg.get("max_pages", 6), "max_price": cfg.get("max_price") or 10 ** 12,
        "area": {"lat": cfg["center"]["lat"], "lng": cfg["center"]["lng"], "r": cfg["radius_m"],
                 "kw": cfg.get("neighbourhood_keywords", [])},
        "needDetails": [l["id"].split(":", 1)[1] for l in details_todo(state, cfg, "madlan", ts)][:10],
        "detailsPerRun": scfg.get("details_per_run", 2),
        # buildings whose construction year is still unknown (read from deal records on Madlan listing pages)
        "needYears": sorted({k for l in state["listings"].values() if l["status"] == "active"
                             for k in [building_key(l.get("street"), l.get("street_number"))]
                             if k and k not in meta.get("building_years", {})})[:80],
    }, compact=True)


def group_has_details(listings, rec):
    g = rec.get("group")
    return bool(g) and any(o is not rec and o.get("group") == g and o.get("details") for o in listings.values())


DETAILS_MAX_AGE_DAYS = 60    # elevator/parking/safe room rarely change: re-read a listing page at most this often


def details_todo(state, cfg, name, ts):
    """Active listings of one source whose details are missing or old, the ones shown on the dashboard first."""
    disp = cfg.get("display", {})
    lo, hi = disp.get("rooms_min", 0), disp.get("rooms_max", 99)
    now = _parse(ts)

    def stale(l):
        d = l.get("details")
        if not d and group_has_details(state["listings"], l):
            return False   # read already from the same apartment's ad on another site
        if not d and l.get("details_error") and (now - _parse(l["details_error"]["ts"])).days < 7:
            return False   # the page was unavailable lately: retry weekly, not every run
        return not d or "contact" not in d or (now - _parse(d["ts"])).days >= DETAILS_MAX_AGE_DAYS

    todo = [l for l in state["listings"].values() if l["status"] == "active" and l["source"] == name and stale(l)]
    todo.sort(key=lambda l: (not (lo <= (l.get("rooms") or 0) <= hi), bool(l.get("details")), l.get("first_seen", "")))
    return todo


def fill_details(state, cfg, scfg, source, ts, log):
    """Reads listing pages for active listings that have no details yet (or old ones), within a per-run
    budget, listings shown on the dashboard first. Stops at once on a block."""
    if not hasattr(source, "fetch_details"):
        return 0
    disp = cfg.get("display", {})
    lo, hi = disp.get("rooms_min", 0), disp.get("rooms_max", 99)
    now = _parse(ts)

    todo = details_todo(state, cfg, getattr(source, "NAME", "madlan"), ts)
    budget = scfg.get("details_per_run", 5)
    delay, jitter = scfg.get("delay_seconds", 12), scfg.get("delay_jitter", 4)
    done = 0
    for l in todo[:budget]:
        time.sleep(max(2.0, delay + random.uniform(-jitter, jitter)))
        d = source.fetch_details(l["id"].split(":", 1)[1])
        if d is None:
            log(f"  details: {l['address']} - listing page not available")
            l["details_error"] = {"reason": "עמוד המודעה לא זמין", "ts": ts}
            continue
        d["ts"] = ts
        l["details"] = d
        l.pop("details_error", None)
        done += 1
        log(f"  details: {l['address']} - elevator={d['elevator']} parking={d['parking']} safe_room={d['secure_room']}")
    left = len(todo) - done
    if done or left:
        log(f"details: {done} read this run, {max(left, 0)} waiting")
    return done


def prune_out_of_area(state, cfg):
    """Drops listings (and their events) that fall outside the configured area, e.g. after the radius
    shrinks, so they are not later reported as removed."""
    gone = {k for k, l in state["listings"].items() if not in_area(l, cfg)}
    for k in gone:
        del state["listings"][k]
    if gone:
        state["events"] = [e for e in state["events"] if e["id"] not in gone]
    return len(gone)


def main():
    log = lambda *a: print(*a, flush=True)
    cfg = load_json(CONFIG, None)
    state = load_json(STATE, {"listings": {}, "events": [], "meta": {"runs": []}})
    ts = now_iso()
    run = {"ts": ts, "sources": {}}
    this_run_events = []
    pruned = prune_out_of_area(state, cfg)
    if pruned:
        log(f"area: {pruned} tracked listings are outside the configured area now - removed from tracking")
    any_ok = False
    mac_sources = [n for n, sc in cfg["sources"].items() if sc.get("enabled") and n in SOURCES and sc.get("collect") != "chrome"]
    if not mac_sources:
        log("nothing to fetch from the Mac: every source is collected in Chrome")
        return 0
    for name, scfg in cfg["sources"].items():
        if not scfg.get("enabled") or name not in SOURCES or scfg.get("collect") == "chrome":
            continue
        log(f"[{name}] fetching...")
        meta = state["meta"]
        visits = meta.setdefault("page_visits", {})
        core = list(scfg.get("neighbourhood_slugs", []))
        if not visits and state["listings"]:
            # state from before rotation existed: the core pages were already being read
            visits.update({c: {"ts": meta.get("last_run", ts), "pages": 0, "found": 0} for c in core})
        core, nearby = plan_pages(scfg, meta, log)
        try:
            items, total, read = SOURCES[name].fetch(scfg, log=log, core=core, nearby=nearby,
                                                     budget=scfg.get("nearby_pages_per_run", 10))
        except Exception as e:
            log(f"[{name}] FAILED: {e}")
            run["sources"][name] = {"ok": False, "error": str(e)[:300]}
            continue
        new_slugs = {r["slug"] for r in read if r["slug"] not in visits}
        max_price = cfg.get("max_price")
        # New listings must be within the price limit; listings already tracked stay tracked even if
        # their price rises above it, so a price increase is reported as a change, not a removal.
        area_items = [i for i in items if in_area(i, cfg) and
                      (not max_price or (i.get("price") or 0) <= max_price or i["id"] in state["listings"])]
        n_events = len(state["events"])
        healthy = process_source(name, area_items, state, cfg, ts, log, visited={r["slug"] for r in read},
                                 new_slugs=new_slugs, core_slug=core[0] if core else None)
        for r in read:
            meta["visit_seq"] = meta.get("visit_seq", 0) + 1
            visits[r["slug"]] = {"ts": ts, "seq": meta["visit_seq"], "pages": r["pages"],
                                 "found": sum(1 for i in area_items if i.get("via") == r["slug"])}
        try:
            fill_details(state, cfg, scfg, SOURCES[name], ts, log)
        except Exception as e:
            log(f"[{name}] details FAILED: {e}")
        new_events = state["events"][n_events:]
        this_run_events += new_events
        run["sources"][name] = {"ok": True, "healthy": healthy, "fetched": len(items), "total_reported": total,
                                "in_area": len(area_items), "events": len(new_events),
                                "pages": [r["slug"] for r in read]}
        log(f"[{name}] {len(items)} fetched, {len(area_items)} in area, {len(new_events)} events")
        any_ok = True
    backfilled = backfill_from_history(state)
    if backfilled:
        log(f"history: {backfilled} events reconstructed from the source's own price history")
    state["meta"]["runs"].append(run)
    state["meta"]["runs"] = state["meta"]["runs"][-500:]
    state["meta"]["last_run"] = ts
    save_json(STATE, state)
    export_dashboard(state, cfg)
    from . import alerts
    alerts.emit(alerts.listing_alerts(state, cfg, this_run_events), log)
    return 0 if any_ok else 1


if __name__ == "__main__":
    sys.exit(main())
