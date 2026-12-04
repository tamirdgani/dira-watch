// dira-watch: reads the Yad2 search for the tracked area from inside the user's own Chrome tab
// (a page they opened on yad2.co.il), and returns only what changed since the last check.
// Read-only. If Yad2 answers with a verification/CAPTCHA page it stops and reports it; it never tries to pass one.
(async () => {
  const MAX_PRICE = 3100000;
  const ROOMS = [4, 5];                     // listings in this range get their details (elevator etc.) read
  const SEARCH = 'https://www.yad2.co.il/realestate/forsale/tel-aviv-area?area=11&city=6600&neighborhood=820';
  const KNOWN = 'https://tamirdgani.github.io/dira-watch/yad2-known.json';
  const MAX_PAGES = 10, MAX_DETAILS = 6;
  const GROUPS = ['platinum', 'kingOfTheHar', 'leadingBroker', 'trio', 'booster', 'yad2', 'private', 'agency'];
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const pause = () => sleep(2500 + Math.random() * 3000);

  const nextData = (html) => {
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const n = doc.getElementById('__NEXT_DATA__');
    return n ? JSON.parse(n.textContent) : null;
  };
  const query = (d, match) =>
    (d?.props?.pageProps?.dehydratedState?.queries || []).find((q) => JSON.stringify(q.queryKey).includes(match))?.state?.data;

  let known = { active: {}, needDetails: [] }, knownOk = true;
  try {
    const r = await fetch(KNOWN + '?' + Date.now(), { cache: 'no-store' });
    if (r.ok) known = await r.json(); else knownOk = r.status === 404; // 404 = first ever run
  } catch (e) { knownOk = false; }

  const items = new Map();
  let total = null, pages = 0, totalPages = 1;
  for (let p = 1; p <= Math.min(totalPages, MAX_PAGES); p++) {
    if (p > 1) await pause();
    const html = await fetch(SEARCH + (p > 1 ? '&page=' + p : ''), { credentials: 'include' }).then((r) => r.text());
    const d = nextData(html);
    const feed = d && query(d, 'realestate-forsale-feed');
    if (!feed) return { ok: false, reason: 'verification', page: p };
    totalPages = feed.pagination?.totalPages || 1;
    total = feed.pagination?.total ?? total;
    pages++;
    for (const g of GROUPS) for (const it of feed[g] || []) if (it?.token && !items.has(it.token)) items.set(it.token, it);
  }

  const slim = (it) => ({
    t: it.token, pr: it.price || null,
    r: it.additionalDetails?.roomsCount ?? null, m: it.additionalDetails?.squareMeter ?? null,
    f: it.address?.house?.floor ?? null, st: it.address?.street?.text || '', h: it.address?.house?.number ?? '',
    n: it.address?.neighborhood?.text || '', la: it.address?.coords?.lat ?? null, lo: it.address?.coords?.lon ?? null,
    img: it.metaData?.coverImage || null, ad: it.adType || null, at: it.dates?.approvedAt || null,
    imgs: (it.metaData?.images || []).slice(0, 12),
    tg: (it.tags || []).map((x) => x.name),
  });

  const fresh = [], prices = {};
  for (const [t, it] of items) {
    if (t in known.active) {
      const pr = it.price || null;                       // Yad2 sends 0 for "no price"
      if (pr !== (known.active[t] || null)) prices[t] = pr;
    } else if (!it.price || it.price <= MAX_PRICE) {
      fresh.push(slim(it));
    }
  }
  const gone = knownOk ? Object.keys(known.active).filter((t) => !items.has(t)) : [];

  // details (elevator / parking / safe room / renovated) from the listing page, a few per check
  const want = [...(known.needDetails || []), ...fresh.filter((x) => ROOMS[0] <= x.r && x.r <= ROOMS[1]).map((x) => x.t)];
  const details = {}, detailsFailed = [];
  for (const t of [...new Set(want)].filter((t) => items.has(t)).slice(0, MAX_DETAILS)) {
    await pause();
    const d = nextData(await fetch('https://www.yad2.co.il/realestate/item/' + t, { credentials: 'include' }).then((r) => r.text()));
    const it = d && query(d, '"item"');
    if (!it) { if (!d) return { ok: false, reason: 'verification', page: 'item ' + t, partial: true }; detailsFailed.push(t); continue; }
    const ip = it.inProperty || {};
    const cu = it.customer || {};   // first name / agency only: the phone stays behind Yad2's "show number"
    details[t] = { e: ip.includeElevator ?? null, p: ip.includeParking ?? null, s: ip.includeSecurityRoom ?? null, rn: ip.isRenovated ?? null,
                   cn: cu.name || null, ca: cu.agencyName || cu.brokerName || null,
                   pd: it.dates?.createdAt || it.dates?.approvedAt || null };   // first publication, for days on market
  }

  // compact rows (one short string per listing) so the result survives tools that cut long strings
  const KEYS = ['t', 'pr', 'r', 'm', 'f', 'st', 'h', 'n', 'la', 'lo', 'img', 'ad', 'at', 'tg', 'imgs'];
  const short = (u) => (u || '').replace('https://img.yad2.co.il/Pic/', '');
  const rows = fresh.map((x) => JSON.stringify(KEYS.map((k) =>
    k === 'img' ? short(x.img) : k === 'tg' ? x.tg.join(',') : k === 'imgs' ? x.imgs.map(short).join('|') : x[k])));
  // galleries for listings tracked before galleries were collected (one short string each)
  const imgs = {};
  for (const t of (known.needImages || []).slice(0, 20)) {
    const it = items.get(t);
    if (it) imgs[t] = (it.metaData?.images || []).slice(0, 12).map(short).join('|');
  }
  return { ok: true, v: 2, at: new Date().toISOString(), total, pages, seen: items.size, knownOk,
           prices, gone, details, detailsFailed, imgs, rows };
})();
