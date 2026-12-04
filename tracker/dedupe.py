"""Finds listings that are the same apartment (on two sites, or posted twice on one site) and gives them a
shared group id, so the dashboard shows each apartment once with every site it appears on.

Rule (all must hold): same rooms, same floor, area within max(3 m², 4%), and
  - both have a street: same street (ignoring spaces, quotes and a leading ה) and the same house number when
    both give one; on the same site the price must also match (two equal units in one building do exist);
  - otherwise (Yad2 often omits the address and its coordinates are then approximate): price within 1.5%
    and no more than 500 m apart.
"""
import math
import re


def _street(l):
    s = re.sub(r'[\s"\'׳״\-.]|רחוב', "", l.get("street") or "")
    return s[1:] if s.startswith("ה") and len(s) > 3 else s


def _floor(l):
    f = l.get("floor")
    try:
        return str(int(float(f)))
    except (TypeError, ValueError):
        return None if f in (None, "") else str(f)


def _dist(a, b):
    if None in (a.get("lat"), a.get("lng"), b.get("lat"), b.get("lng")):
        return None
    r = 6371000
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dl = math.radians(b["lng"] - a["lng"])
    return 2 * r * math.asin(math.sqrt(math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2))


def _close_price(a, b):
    pa, pb = a.get("price"), b.get("price")
    return bool(pa and pb) and abs(pa - pb) <= 0.015 * max(pa, pb)


def same_apartment(a, b):
    if a.get("rooms") is None or a.get("rooms") != b.get("rooms"):
        return False
    if _floor(a) is None or _floor(a) != _floor(b):
        return False
    if not a.get("area") or not b.get("area") or abs(a["area"] - b["area"]) > max(3, 0.04 * max(a["area"], b["area"])):
        return False
    sa, sb = _street(a), _street(b)
    if sa and sb:
        if sa != sb:
            return False
        na, nb = str(a.get("street_number") or ""), str(b.get("street_number") or "")
        if na and nb and na != nb:
            return False
        return a.get("source") != b.get("source") or _close_price(a, b)
    d = _dist(a, b)
    return _close_price(a, b) and d is not None and d <= 500


def assign_groups(listings):
    """listings: dict id -> record. Sets rec["group"] (the smallest member id) on every record."""
    recs = list(listings.values())
    parent = {r["id"]: r["id"] for r in recs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(recs):
        for b in recs[i + 1:]:
            if same_apartment(a, b):
                ra, rb = find(a["id"]), find(b["id"])
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
    for r in recs:
        r["group"] = find(r["id"])
    return sum(1 for r in recs if r["group"] != r["id"])
