"""Madlan source: reads the server-rendered search results for configured neighbourhoods (core every run, nearby on rotation)."""
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
NAME = "madlan"
IMG_BASE = "https://images2.madlan.co.il/t:nonce:v=2;resize:height=300/"


def _fetch(url, tries=2):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "he-IL,he;q=0.9,en;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                # The site is telling us to back off: stop now, never hammer it.
                raise RuntimeError(f"blocked by site (HTTP {e.code}) - stopping this run") from None
            last = e
            time.sleep(60 * (i + 1))
        except Exception as e:  # transient network error
            last = e
            time.sleep(60 * (i + 1))
    raise RuntimeError(f"fetch failed: {url}: {last}")


def _ssr_state(html):
    i = html.find("window.__SSR_HYDRATED_CONTEXT__")
    if i < 0:
        raise RuntimeError("SSR context not found (page layout changed or blocked)")
    j = html.find("</script>", i)
    txt = html[i:j]
    txt = txt[txt.find("=") + 1:].strip().rstrip(";")
    txt = re.sub(r":undefined\b", ":null", txt)
    return json.loads(txt)


def _pois(state):
    try:
        return state["reduxInitialState"]["domainData"]["searchList"]["data"]["searchPoiV2"]["poi"] or []
    except (KeyError, TypeError):
        return []


def _normalize(b):
    addr = b.get("addressDetails") or {}
    loc = b.get("locationPoint") or {}
    imgs = b.get("images") or []
    history = []
    for ev in b.get("eventsHistory") or []:
        if ev.get("price"):
            history.append({"date": ev.get("date"), "price": ev["price"], "event": ev.get("eventType")})
    gallery = [IMG_BASE + i["imageUrl"].lstrip("/") for i in imgs if i.get("imageUrl")][:15]
    street = (addr.get("streetName") or "").strip()
    num = (addr.get("streetNumber") or "").strip()
    return {
        "id": f"madlan:{b['id']}",
        "source": "madlan",
        "url": f"https://www.madlan.co.il/listings/{b['id']}",
        "address": b.get("address") or f"{street} {num}".strip(),
        "street": street,
        "street_number": num,
        "neighbourhood": addr.get("neighbourhood") or "",
        "lat": loc.get("lat"),
        "lng": loc.get("lng"),
        "rooms": b.get("beds"),
        "area": b.get("area"),
        "floor": b.get("floor"),
        "price": b.get("price"),
        "condition": b.get("generalCondition"),
        "building_class": b.get("buildingClass"),
        "poc": (b.get("poc") or {}).get("type"),
        "image": gallery[0] if gallery else None,
        "images": gallery,
        "source_first_seen": b.get("firstTimeSeen"),
        "source_history": history,
    }


def _read_slug(slug_raw, cfg, seen, out, log, pause):
    """Reads one neighbourhood search, page by page. Returns (pages read, total reported)."""
    slug = urllib.parse.quote(slug_raw)
    hood_total, prev_ids, pages = None, None, 0
    for page in range(1, cfg.get("max_pages", 6) + 1):
        pause()
        url = f"https://www.madlan.co.il/for-sale/{slug}" + (f"?page={page}" if page > 1 else "")
        state = _ssr_state(_fetch(url))
        pages += 1
        data = (((state.get("reduxInitialState") or {}).get("domainData") or {}).get("searchList") or {}).get("data") or {}
        res = data.get("searchPoiV2") or {}
        if hood_total is None:
            hood_total = res.get("total") or 0
        pois = res.get("poi") or []
        ids = [p.get("id") for p in pois]
        fresh = 0
        for p in pois:
            if p.get("id") in seen:
                continue
            seen.add(p.get("id"))
            if p.get("__typename") == "Bulletin" and p.get("dealType") == "unitBuy":
                item = _normalize(p)
                item["via"] = slug_raw
                out.append(item)
                fresh += 1
        log(f"  madlan {slug_raw} p{page}: {len(pois)} results, {fresh} new to this run")
        # stop when the page is empty, short, repeats the previous one, or the reported total is covered
        if not pois or len(pois) < 50 or ids == prev_ids or page * 50 >= hood_total:
            break
        prev_ids = ids
    return pages, hood_total or 0


def fetch(cfg, log=print, core=None, nearby=None, budget=10):
    """Reads the core neighbourhood pages, then nearby ones in the given order until `budget` nearby pages
    have been read. Waits an irregular interval before every request. Any block (403/429) stops the run.

    Returns (listings, total_reported, pages_read) where pages_read = [{"slug", "pages"}] for every
    neighbourhood that was read completely."""
    core = list(core if core is not None else cfg.get("neighbourhood_slugs", []))
    nearby = list(nearby or [])
    delay, jitter = cfg.get("delay_seconds", 12), cfg.get("delay_jitter", 4)
    first = [True]

    def pause():
        if not first[0]:
            time.sleep(max(2.0, delay + random.uniform(-jitter, jitter)))
        first[0] = False

    out, seen, total, read, used = [], set(), 0, [], 0
    for slug in core:
        pages, t = _read_slug(slug, cfg, seen, out, log, pause)
        read.append({"slug": slug, "pages": pages})
        total += t
    for slug in nearby:
        if used >= budget:
            break
        pages, t = _read_slug(slug, cfg, seen, out, log, pause)
        read.append({"slug": slug, "pages": pages})
        used += pages
        total += t
    log(f"  madlan: {sum(r['pages'] for r in read)} pages from {len(read)} neighbourhoods")
    return out, total, read


def _amenities_record(state, listing_id):
    found = []

    def walk(o):
        if isinstance(o, dict):
            am = o.get("amenities")
            if isinstance(am, dict) and am.get("__typename") == "AmenitiesList" and o.get("id") == listing_id:
                found.append(o)
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(state)
    return found[0] if found else None


def _contact(poc):
    """Who to call. Agents: name, office and phone (business contact they publish). Private sellers: the
    first name only; their phone stays on the source site (not republished on an open dashboard)."""
    poc = poc or {}
    kind = "agent" if poc.get("type") == "agent" else ("private" if poc.get("type") == "private" else None)
    infos = []

    def walk(o, key=""):
        if isinstance(o, dict):
            if o.get("__typename") == "ContactInfo":
                infos.append((key, o))
            for k, v in o.items():
                walk(v, k)
        elif isinstance(o, list):
            for v in o:
                walk(v, key)

    walk(poc)
    person = next((o for k, o in infos if k != "officeContact" and o.get("name")), None)
    office = next((o for k, o in infos if k == "officeContact"), None) or {}
    out = {"type": kind, "name": (person or {}).get("name") or None,
           "office": poc.get("officeName") or office.get("name") or None}
    if kind == "agent":
        out["phone"] = (person or {}).get("phone") or office.get("phone") or poc.get("displayNumber") or None
    return out


def fetch_details(listing_id):
    """Reads one listing page for the facts the search results do not carry.
    Returns {"elevator", "parking", "secure_room"} (None where the ad does not say), or None if the
    listing page no longer exists. Raises on a block (403/429)."""
    try:
        html = _fetch(f"https://www.madlan.co.il/listings/{listing_id}", tries=1)
    except RuntimeError as e:
        if "blocked by site" in str(e):
            raise
        return None
    rec = _amenities_record(_ssr_state(html), listing_id)
    if rec is None:
        return None
    am = rec["amenities"]
    parking = rec.get("parking")
    return {
        "contact": _contact(rec.get("poc")),
        "elevator": am.get("elevator"),
        "parking": parking if isinstance(parking, int) else None,
        "secure_room": am.get("secureRoom"),
    }
