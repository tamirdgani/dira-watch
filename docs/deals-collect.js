// dira-watch: reads the newest reported deals from the government real-estate site (nadlan.gov.il), from a
// neighbourhood deals page the user's own browser has open, and returns only deals not seen before.
// Read-only. It reads the table the page shows and pages with the page's own "next" button. If the table does
// not load (for example the site asks for a human check), it stops and reports it; it never tries to pass one.
(async () => {
  // 10 deals a page, newest deal date first. Daily: 3 pages. A one-time backfill sets window.__ddUntil
  // ('YYYY-MM-DD') and pages on until the deals are older than that (at most 80 pages).
  // window.__ddYears = N: a one-time pass over N pages only to learn construction years of buildings.
  const UNTIL = window.__ddUntil || null;
  const PAGES = window.__ddYears || (UNTIL ? 80 : 3);
  const iso = (d) => { const [dd, mm, yy] = (d || '').split('/'); return yy ? `${yy}-${mm}-${dd}` : ''; };
  const KNOWN = 'https://tamirdgani.github.io/dira-watch/deals-known.json';
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();

  let known = [], knownOk = true, haveYears = [];
  try {
    const r = await fetch(KNOWN + '?' + Date.now(), { cache: 'no-store' });
    if (r.ok) { const k = await r.json(); known = k.keys || []; haveYears = k.haveYears || []; } else knownOk = r.status === 404;
  } catch (e) { knownOk = false; }
  // construction year and building floors: shown when a deal row is opened (the page already has them; no request)
  const years = {}, gotYear = new Set(haveYears);
  const readYears = async () => {
    for (const tr of [...document.querySelectorAll('table tbody tr')]) {
      const c = [...tr.querySelectorAll('td')].map((td) => clean(td.innerText));
      const addr = c[1];
      if (!(c.length >= 9 && /^\d+$/.test(c[0])) || !addr || !/\d/.test(addr) || gotYear.has(addr)) continue;
      tr.click();
      let txt = '';
      for (let i = 0; i < 10 && !/שנת בנייה/.test(txt); i++) { await sleep(150); txt = clean(tr.nextElementSibling?.innerText); }
      const m = txt.match(/שנת בנייה.*?קומות\s*(\d{4}|-)?\s*(?:[\d,]+\s*₪|-)?\s*(\d{1,3})?/);
      if (m && m[1] && m[1] !== '-') { years[addr] = [+m[1], m[2] ? +m[2] : null]; gotYear.add(addr); }
      if (/שנת בנייה/.test(txt)) { tr.click(); await sleep(80); }   // close it again
    }
  };
  const seen = new Set(known);

  const readRows = () => [...document.querySelectorAll('table tr')].slice(1)
    .map((tr) => [...tr.querySelectorAll('td')].map((td) => clean(td.innerText)))
    .filter((c) => c.length >= 9 && /^\d+$/.test(c[0]));
  const waitRows = async (notFirst) => {
    for (let i = 0; i < 40; i++) {
      const rows = readRows();
      if (rows.length && rows[0][0] !== notFirst) return rows;
      await sleep(500);
    }
    return null;
  };

  const total = (document.body.innerText.match(/נמצאו\s+([\d,]+)\s+עסקאות/) || [])[1] || null;
  const fresh = [];
  let pages = 0, firstSerial = null;
  for (let p = 1; p <= PAGES; p++) {
    const rows = await waitRows(firstSerial);
    if (!rows && pages && window.__ddYears) break;   // the site stops paging at some point: keep what was read
    if (!rows) return { ok: false, reason: pages ? 'paging' : 'no-table', page: p, total };
    pages++;
    firstSerial = rows[0][0];
    await readYears();
    for (const c of rows) {
      // c: serial, address, sqm, date, price, gush-helka-sub, type, rooms, floor, trend
      const price = parseInt((c[4] || '').replace(/[^\d]/g, ''), 10) || null;
      const key = [c[5], c[3], price].join('|');
      if (seen.has(key)) continue;
      seen.add(key);
      fresh.push(JSON.stringify([c[1], c[2], c[3], price, c[5], c[6], c[7], c[8], c[9] || '', /לא סטנדרטי/.test(c[4]) ? 1 : 0]));
    }
    if (UNTIL && rows.every((c) => iso(c[3]) && iso(c[3]) < UNTIL)) break;
    if (p < PAGES) {
      const next = [...document.querySelectorAll('button, a')].find((b) => clean(b.innerText) === 'הבא');
      if (!next || next.disabled) break;
      next.click();
      await sleep(1500 + Math.random() * 1500);
    }
  }
  return { ok: true, v: 1, at: new Date().toISOString(), total, pages, knownOk, backfill: !!UNTIL, rows: window.__ddYears ? [] : fresh, years };
})();
