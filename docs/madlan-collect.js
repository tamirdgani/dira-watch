// dira-watch: reads Madlan's search pages for the tracked area from inside the user's own Chrome tab
// (a page they opened on madlan.co.il), slowly, and returns only what changed since the last check.
// Read-only. If Madlan answers with a block or a human check it stops and reports it; it never tries to pass one.
(async () => {
  const KNOWN = 'https://tamirdgani.github.io/dira-watch/madlan-known.json';
  const IMG_BASE = 'https://images2.madlan.co.il/t:nonce:v=2;resize:height=300/';
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const pause = () => sleep(15000 + Math.random() * 20000);   // 15-35 s between requests, like a slow reader

  let known;
  try {
    const r = await fetch(KNOWN + '?' + Date.now(), { cache: 'no-store' });
    if (!r.ok) return { ok: false, reason: 'error', error: 'madlan-known.json HTTP ' + r.status };
    known = await r.json();
  } catch (e) { return { ok: false, reason: 'error', error: 'madlan-known.json: ' + e }; }
  const A = known.area;

  const ssr = (html) => {
    const i = html.indexOf('window.__SSR_HYDRATED_CONTEXT__');
    if (i < 0) return null;
    let t = html.slice(i, html.indexOf('</script>', i));
    t = t.slice(t.indexOf('=') + 1).trim().replace(/;$/, '').replace(/:undefined\b/g, ':null');
    try { return JSON.parse(t); } catch (e) { return null; }
  };
  let first = true;
  const get = async (url) => {
    if (!first) await pause();
    first = false;
    const r = await fetch(url, { credentials: 'include' });
    if (r.status === 403 || r.status === 429) return { blocked: r.status };
    if (r.status === 404) return { missing: true };
    const s = ssr(await r.text());
    return s ? { state: s } : { blocked: 'no-data' };
  };

  const rad = (d) => d * Math.PI / 180;
  const dist = (a, b, c, d) => {
    const x = Math.sin(rad(c - a) / 2) ** 2 + Math.cos(rad(a)) * Math.cos(rad(c)) * Math.sin(rad(d - b) / 2) ** 2;
    return 2 * 6371000 * Math.asin(Math.sqrt(x));
  };
  const inArea = (b) => {
    const hood = b.addressDetails?.neighbourhood || '';
    if (A.kw.some((k) => hood.includes(k))) return true;
    const p = b.locationPoint;
    return p && p.lat != null && dist(A.lat, A.lng, p.lat, p.lng) <= A.r;
  };

  // search pages: the core neighbourhood(s), then the nearby one due this time (the list comes from known.slugs)
  const seen = new Set(), read = [], kn = {}, fresh = [];
  for (const slug of known.slugs) {
    let pages = 0, prev = null, total = null;
    for (let p = 1; p <= (known.max_pages || 6); p++) {
      // the first page is the one already open in this tab: read it from the page itself, no extra request
      const here = p === 1 && !read.length && decodeURIComponent(location.pathname) === '/for-sale/' + slug && !location.search;
      const hs = here ? ssr(document.documentElement.outerHTML) : null;
      const g = hs ? { state: hs } : await get('https://www.madlan.co.il/for-sale/' + encodeURIComponent(slug) + (p > 1 ? '?page=' + p : ''));
      if (g.blocked) return { ok: false, reason: 'verification', page: slug + ' p' + p, status: g.blocked };
      if (g.missing) break;
      const res = g.state?.reduxInitialState?.domainData?.searchList?.data?.searchPoiV2 || {};
      if (total == null) total = res.total || 0;
      const pois = res.poi || [];
      pages++;
      for (const b of pois) {
        if (!b || seen.has(b.id)) continue;
        seen.add(b.id);
        if (b.__typename !== 'Bulletin' || b.dealType !== 'unitBuy' || !inArea(b)) continue;
        if (b.id in known.active) kn[b.id] = [b.price || null, read.length];
        else if (!b.price || b.price <= known.max_price || known.tracked.includes(b.id)) fresh.push([b, read.length]);
      }
      const ids = pois.map((b) => b.id).join();
      if (!pois.length || pois.length < 50 || ids === prev || p * 50 >= total) break;
      prev = ids;
    }
    read.push([slug, pages]);
  }

  // one short string per new listing, so the result survives tools that cut long strings
  const strip = (u) => (u || '').replace(/^\/+/, '');
  const rows = fresh.map(([b, si]) => {
    const ad = b.addressDetails || {}, lp = b.locationPoint || {};
    const hist = (b.eventsHistory || []).filter((e) => e.price).map((e) => [e.date, e.price, e.eventType || ''].join('~')).join(';');
    const imgs = (b.images || []).map((i) => strip(i.imageUrl)).filter(Boolean).slice(0, 12).join('|');
    return JSON.stringify([b.id, b.price || null, b.beds ?? null, b.area ?? null, b.floor ?? null, b.address || '',
      (ad.streetName || '').trim(), String(ad.streetNumber || '').trim(), ad.neighbourhood || '', lp.lat ?? null, lp.lng ?? null,
      b.generalCondition || null, b.buildingClass || null, b.poc?.type || null, b.firstTimeSeen || null, hist, imgs, si]);
  });

  // elevator / parking / safe room / contact from the listing page, for at most known.detailsPerRun listings
  const contact = (poc) => {
    poc = poc || {};
    const kind = poc.type === 'agent' ? 'agent' : (poc.type === 'private' ? 'private' : null);
    const infos = [];
    const walk = (o, key) => {
      if (Array.isArray(o)) o.forEach((v) => walk(v, key));
      else if (o && typeof o === 'object') {
        if (o.__typename === 'ContactInfo') infos.push([key, o]);
        for (const k in o) walk(o[k], k);
      }
    };
    walk(poc, '');
    const person = (infos.find(([k, o]) => k !== 'officeContact' && o.name) || [])[1] || {};
    const office = (infos.find(([k]) => k === 'officeContact') || [])[1] || {};
    // private sellers: first name only; their phone stays on Madlan
    const phone = kind === 'agent' ? (person.phone || office.phone || poc.displayNumber || null) : null;
    return [kind, person.name || null, poc.officeName || office.name || null, phone];
  };
  // construction years: the page lists deals in this building and on the street, each with yearBuilt.
  // Kept for the buildings the tracker still needs (known.needYears), the most common year per building.
  const normSt = (x) => String(x || '').replace(/["'׳״.]|רחוב/g, '').split(/[\s\-]+/).filter(Boolean)
    .map((w) => (w.startsWith('ה') && w.length > 3 ? w.slice(1) : w)).filter((w, i, a) => !['אלוף', 'שדרות', 'שד'].includes(w) || a.length === 1).sort().join('');
  const need = new Set(known.needYears || []), tally = {};
  const collectYears = (st) => {
    const w = (o) => {
      if (!o || typeof o !== 'object') return;
      if (Array.isArray(o)) { o.forEach(w); return; }
      const a = o.addressRecord;
      if (o.yearBuilt && a && a.stName && a.hNo != null) {
        const k = normSt(a.stName) + '|' + parseInt(a.hNo, 10);
        if (need.has(k)) { tally[k] = tally[k] || {}; tally[k][o.yearBuilt] = (tally[k][o.yearBuilt] || 0) + 1; }
      }
      for (const k in o) w(o[k]);
    };
    w(st);
  };
  const details = {}, detailsFailed = [];
  const want = (known.needDetails || []).filter((id) => seen.has(id) || fresh.some(([b]) => b.id === id));
  for (const id of want.slice(0, known.detailsPerRun || 2)) {
    const g = await get('https://www.madlan.co.il/listings/' + id);
    if (g.blocked) return { ok: false, reason: 'verification', page: 'listing ' + id, status: g.blocked, partial: true };
    let rec = null;
    const walk = (o) => {
      if (rec || !o || typeof o !== 'object') return;
      if (Array.isArray(o)) { o.forEach(walk); return; }
      if (o.id === id && o.amenities && o.amenities.__typename === 'AmenitiesList') { rec = o; return; }
      for (const k in o) walk(o[k]);
    };
    if (g.state) { walk(g.state); collectYears(g.state); }
    if (!rec) { detailsFailed.push(id); continue; }
    details[id] = { e: rec.amenities.elevator ?? null, pk: Number.isInteger(rec.parking) ? rec.parking : null,
                    s: rec.amenities.secureRoom ?? null, c: contact(rec.poc) };
  }

  const years = {};
  for (const k in tally) years[k] = +Object.entries(tally[k]).sort((a, b) => b[1] - a[1] || b[0] - a[0])[0][0];
  return { ok: true, v: 1, at: new Date().toISOString(), read, seen: seen.size, known: kn, rows, details, detailsFailed, years };
})();
