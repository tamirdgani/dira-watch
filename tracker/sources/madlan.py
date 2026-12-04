"""Madlan source: reads the server-rendered search results for configured neighbourhoods."""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
IMG_BASE = "https://images2.madlan.co.il/t:nonce:v=2;resize:height=300/"


def _fetch(url, tries=3):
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
            time.sleep(10 * (i + 1))
        except Exception as e:  # transient network error
            last = e
            time.sleep(10 * (i + 1))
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
        "image": IMG_BASE + imgs[0]["imageUrl"] if imgs and imgs[0].get("imageUrl") else None,
        "source_first_seen": b.get("firstTimeSeen"),
        "source_history": history,
    }


def fetch(cfg, log=print):
    """Reads each configured neighbourhood search (a few pages each). Returns (listings, total_reported)."""
    out, seen, total = [], set(), 0
    for slug_raw in cfg["neighbourhood_slugs"]:
        slug = urllib.parse.quote(slug_raw)
        hood_total = None
        for page in range(1, cfg.get("max_pages", 6) + 1):
            if page > 1:
                time.sleep(cfg.get("delay_seconds", 8))
            url = f"https://www.madlan.co.il/for-sale/{slug}" + (f"?page={page}" if page > 1 else "")
            state = _ssr_state(_fetch(url))
            data = (((state.get("reduxInitialState") or {}).get("domainData") or {}).get("searchList") or {}).get("data") or {}
            res = data.get("searchPoiV2") or {}
            if hood_total is None:
                hood_total = res.get("total") or 0
                total += hood_total
            pois = res.get("poi") or []
            fresh = [p for p in pois if p.get("id") not in seen]
            for p in fresh:
                seen.add(p.get("id"))
                if p.get("__typename") == "Bulletin" and p.get("dealType") == "unitBuy":
                    out.append(_normalize(p))
            log(f"  madlan {slug_raw} p{page}: {len(pois)} results, {len(fresh)} unseen")
            # stop when the page is empty, repeats, or we've covered the reported total
            if not fresh or len(pois) < 50 or page * 50 >= hood_total:
                break
    return out, total
