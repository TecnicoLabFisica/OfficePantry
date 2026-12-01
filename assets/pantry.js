/* Office Pantry — reads the CSV ledger and renders it.
 *
 * Money rule: every amount becomes an integer number of cents the moment it is
 * parsed, and stays an integer until it is formatted for display. Summing
 * float dollars drifts, and this page exists to be trusted about money.
 */

const Pantry = (() => {
  'use strict';

  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December'];

  /* ---------- parsing ---------- */

  // Minimal RFC-4180-ish parser: handles quoted fields, embedded commas,
  // escaped quotes and CRLF. Descriptions like "Water, snacks" need this.
  function parseCSV(text) {
    const rows = [];
    let row = [], field = '', quoted = false;

    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (quoted) {
        if (c === '"') {
          if (text[i + 1] === '"') { field += '"'; i++; }
          else quoted = false;
        } else field += c;
      } else if (c === '"') {
        quoted = true;
      } else if (c === ',') {
        row.push(field); field = '';
      } else if (c === '\n' || c === '\r') {
        if (c === '\r' && text[i + 1] === '\n') i++;
        row.push(field); rows.push(row); row = []; field = '';
      } else field += c;
    }
    if (field !== '' || row.length) { row.push(field); rows.push(row); }

    const clean = rows.filter(r =>
      r.some(v => v.trim() !== '') && !r[0].trim().startsWith('#'));
    if (!clean.length) return [];

    const header = clean[0].map(h => h.trim());
    return clean.slice(1).map(r => {
      const o = {};
      header.forEach((h, i) => { o[h] = (r[i] ?? '').trim(); });
      return o;
    });
  }

  function toCents(value) {
    const n = parseFloat(String(value).replace(/[^0-9.\-]/g, ''));
    return Number.isFinite(n) ? Math.round(n * 100) : 0;
  }

  /* ---------- formatting ---------- */

  let symbol = '$';

  function money(cents) {
    const sign = cents < 0 ? '-' : '';
    const abs = Math.abs(cents);
    return `${sign}${symbol}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`;
  }

  function monthLabel(key) {           // "2026-09" -> "September 2026"
    const [y, m] = String(key).split('-');
    return `${MONTHS[parseInt(m, 10) - 1] ?? m} ${y}`;
  }

  function dayLabel(iso) {             // "2026-09-03" -> "September 3"
    const [y, m, d] = String(iso).split('-');
    return `${MONTHS[parseInt(m, 10) - 1] ?? m} ${parseInt(d, 10) || d}`;
  }

  function currentMonthKey() {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, c =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  // Must match doctor.normalize_name in tools/doctor.py.
  function normalizeName(s) {
    return String(s ?? '').normalize('NFD').replace(/\p{M}/gu, '')
      .toLowerCase().trim().replace(/\s+/g, ' ');
  }

  /* ---------- loading ---------- */

  async function fetchText(url) {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) throw new Error(`${res.status} fetching ${url}`);
    return res.text();
  }

  let configPromise = null;
  function loadConfig() {
    if (!configPromise) {
      configPromise = fetchText('data/config.json')
        .then(t => JSON.parse(t))
        .then(cfg => { symbol = cfg.currencySymbol || '$'; return cfg; });
    }
    return configPromise;
  }

  // The catalog only tidies names; a page must work without it.
  async function loadCatalog() {
    try {
      const catalog = JSON.parse(await fetchText('data/catalog.json'));
      if (catalog && Array.isArray(catalog.items)) return catalog;
    } catch (err) { console.error(err); }
    return { items: [] };
  }

  async function loadLedger() {
    const [cText, eText] = await Promise.all([
      fetchText('data/contributions.csv'),
      fetchText('data/expenses.csv'),
    ]);

    const contributions = parseCSV(cText).map(r => ({
      date: r.date,
      name: r.name,
      month: r.month || String(r.date).slice(0, 7),
      cents: toCents(r.amount),
    }));

    const expenses = parseCSV(eText).map(r => ({
      date: r.date,
      description: r.description,
      category: r.category || 'other',
      month: String(r.date).slice(0, 7),
      cents: toCents(r.amount),
    }));

    return { contributions, expenses };
  }

  /* ---------- derivations (never a stored balance) ---------- */

  const sum = rows => rows.reduce((t, r) => t + r.cents, 0);

  function balance(ledger) {
    return sum(ledger.contributions) - sum(ledger.expenses);
  }

  function byCategory(expenses) {
    const totals = new Map();
    for (const e of expenses) {
      totals.set(e.category, (totals.get(e.category) || 0) + e.cents);
    }
    return [...totals.entries()]
      .map(([category, cents]) => ({ category, cents }))
      .sort((a, b) => b.cents - a.cents);
  }

  const catalogIndexes = new WeakMap();

  // normalized name or alias -> catalog item (a name beats an alias)
  function catalogIndex(catalog) {
    let index = catalogIndexes.get(catalog);
    if (!index) {
      index = new Map();
      const items = (catalog && catalog.items) || [];
      for (const item of items) {
        for (const alias of item.aliases || []) index.set(normalizeName(alias), item);
      }
      for (const item of items) index.set(normalizeName(item.name), item);
      if (catalog) catalogIndexes.set(catalog, index);
    }
    return index;
  }

  function canonicalName(description, catalog) {
    const item = catalogIndex(catalog).get(normalizeName(description));
    return item ? item.name : description;
  }

  // A correcting row: the name of the contribution that offsets an overstated
  // expense, and the description prefix of the expense that tops up an
  // understated one. Neither is a person nor a product.
  const CORRECTION = 'Correction';
  // A contribution named Correction offsets an overstated expense: it is not
  // money paid in. Displays leave it out of "in" and take it off "spent"; the
  // net, and so the balance, come out the same.
  const isCorrection = c => c.name === CORRECTION;
  const paidIn = rows => sum(rows.filter(c => !isCorrection(c)));
  const corrected = rows => sum(rows.filter(isCorrection));
  function isCorrectionExpense(e) {
    return String(e.description).startsWith(`${CORRECTION}:`);
  }

  // Items by number of rows, ties by spend: [{name, count, cents}]
  function topItems(expenses, catalog, limit) {
    const items = new Map();
    for (const e of expenses) {
      // "Correction: ..." rows offset a mistake; they are not a product.
      if (isCorrectionExpense(e)) continue;
      const name = canonicalName(e.description, catalog);
      const key = normalizeName(name);
      const item = items.get(key) || { name, count: 0, cents: 0 };
      item.count++;
      item.cents += e.cents;
      items.set(key, item);
    }
    return [...items.values()]
      .sort((a, b) => b.count - a.count || b.cents - a.cents)
      .slice(0, limit);
  }

  function prevMonthKey(key) {
    const [y, m] = key.split('-').map(Number);
    return m === 1 ? `${y - 1}-12` : `${y}-${String(m - 1).padStart(2, '0')}`;
  }

  // Whole weeks the balance lasts at the average of the last (up to) 3 complete
  // months since the first expense; null when there is nothing to average.
  function runway(ledger, monthKey) {
    if (!ledger.expenses.length) return null;
    const first = ledger.expenses.reduce((m, e) => (e.month < m ? e.month : m),
      ledger.expenses[0].month);
    let key = monthKey, months = 0, total = 0;
    for (let i = 0; i < 3; i++) {
      key = prevMonthKey(key);
      if (key < first) break;
      months++;
      total += sum(ledger.expenses.filter(e => e.month === key));
    }
    if (!months || total <= 0) return null;
    // balance / (total / months) monthly, times 12 / 52 months per week
    return Math.max(0, Math.floor(balance(ledger) * 52 * months / (total * 12)));
  }

  function runwayMessage(cents, weeks) {
    if (cents <= 0) return 'The fund is empty';
    if (weeks === null) return '';
    if (weeks === 0) return 'At the recent pace this lasts less than a week';
    return `At the recent pace this lasts about ${weeks === 1 ? 'a week' : `${weeks} weeks`}`;
  }

  /* ---------- rendering ---------- */

  function categoryRows(cats, cfg) {
    const max = cats.length ? cats[0].cents : 0;
    return cats.map(({ category, cents }) => {
      const meta = (cfg.categories || {})[category] || {};
      const width = max ? Math.max(2, Math.round((cents / max) * 100)) : 0;
      return `
          <div class="row">
            <div class="row-main">
              <span class="row-title">${escapeHtml(meta.emoji || '•')} ${escapeHtml(meta.label || category)}</span>
              <div class="bar-track"><div class="bar-fill" style="width:${width}%"></div></div>
            </div>
            <span class="amount">${money(cents)}</span>
          </div>`;
    }).join('');
  }

  function itemRows(items) {
    return items.map(i => `
          <div class="row">
            <div class="row-main">
              <span class="row-title">${escapeHtml(i.name)} <span class="tag">×${i.count}</span></span>
            </div>
            <span class="amount">${money(i.cents)}</span>
          </div>`).join('');
  }

  function setPeriod(text) {
    const el = document.querySelector('[data-period]');
    if (el) el.textContent = text;
  }

  function showBalance(el, cents, note) {
    el.textContent = money(cents);
    el.classList.toggle('is-negative', cents < 0);
    const noteEl = document.querySelector('[data-balance-note]');
    if (noteEl && note) noteEl.textContent = note;
  }

  function fail(el, message) {
    el.innerHTML = `<p class="state is-error">${escapeHtml(message)}</p>`;
  }

  async function initIndex() {
    setPeriod(monthLabel(currentMonthKey()));
    const amountEl = document.querySelector('[data-balance]');
    if (!amountEl) return;

    try {
      const cfg = await loadConfig();
      const monthlyEl = document.querySelector('[data-monthly]');
      if (monthlyEl && cfg.monthlyContribution !== undefined) {
        monthlyEl.textContent = money(toCents(cfg.monthlyContribution));
      }
      const ledger = await loadLedger();
      const monthKey = currentMonthKey();
      const spent = sum(ledger.expenses.filter(e => e.month === monthKey))
        - corrected(ledger.contributions.filter(c => c.month === monthKey));
      const cents = balance(ledger);
      showBalance(amountEl, cents,
        spent ? `${money(spent)} spent this month` : 'Nothing spent yet this month');
      const weeks = runway(ledger, monthKey);
      const restockEl = document.querySelector('[data-restock]');
      if (restockEl && (cents <= 0 || (weeks !== null && weeks < 2))) {
        restockEl.textContent = 'Time to restock the fund';
        restockEl.hidden = false;
      }
    } catch (err) {
      amountEl.textContent = '—';
      const noteEl = document.querySelector('[data-balance-note]');
      if (noteEl) noteEl.textContent = "Couldn't load the ledger.";
      console.error(err);
    }
  }

  async function initBudget() {
    const amountEl = document.querySelector('[data-balance]');
    const monthEl = document.querySelector('[data-month-summary]');
    const catEl = document.querySelector('[data-breakdown]');
    const histEl = document.querySelector('[data-history]');
    const topEl = document.querySelector('[data-most-bought]');
    const runwayEl = document.querySelector('[data-runway]');
    const yearEl = document.querySelector('[data-year-link-title]');
    setPeriod(monthLabel(currentMonthKey()));
    if (yearEl) yearEl.textContent = `${currentMonthKey().slice(0, 4)} in review`;

    let cfg = {};
    try { cfg = await loadConfig(); } catch (e) { console.error(e); }

    // The commit history of data/ is the audit trail the whole design leans on,
    // so the link to it follows the repository rather than being pinned to the
    // one this page was written for. The markup keeps a working fallback.
    const repoLink = document.querySelector('[data-repo-link]');
    if (repoLink && cfg.repoUrl) {
      repoLink.href = `${String(cfg.repoUrl).replace(/\/+$/, '')}/commits/main/data`;
    }

    let ledger;
    try {
      ledger = await loadLedger();
    } catch (err) {
      console.error(err);
      if (amountEl) amountEl.textContent = '—';
      [monthEl, catEl, histEl, topEl].forEach(el =>
        el && fail(el, 'Could not load the ledger files.'));
      return;
    }

    const monthKey = currentMonthKey();
    const thisMonth = ledger.contributions.filter(c => c.month === monthKey);
    const inThisMonth = paidIn(thisMonth);
    const outThisMonth = sum(ledger.expenses.filter(e => e.month === monthKey))
      - corrected(thisMonth);
    // Paid in advance: already in the balance, counted toward its own month
    // when that month comes, so it stays out of this month's net.
    const inAhead = paidIn(ledger.contributions.filter(c => c.month > monthKey));
    // Paid late: received this month for months already gone. Also in the
    // balance, and already counted in the month it was paid for.
    const inLate = paidIn(ledger.contributions.filter(c =>
      String(c.date).slice(0, 7) === monthKey && c.month < monthKey));

    if (amountEl) showBalance(amountEl, balance(ledger), 'Carried across every month');
    if (runwayEl) runwayEl.textContent = runwayMessage(balance(ledger), runway(ledger, monthKey));

    if (monthEl) {
      monthEl.innerHTML = `
        <div class="row">
          <div class="row-main"><span class="row-title">Contributions in</span></div>
          <span class="amount is-in">+${money(inThisMonth)}</span>
        </div>
        <div class="row">
          <div class="row-main"><span class="row-title">Spent</span></div>
          <span class="amount is-out">-${money(outThisMonth)}</span>
        </div>
        <div class="row is-total">
          <div class="row-main"><span class="row-title">Net this month</span></div>
          <span class="amount">${money(inThisMonth - outThisMonth)}</span>
        </div>${inAhead ? `
        <div class="row is-note">
          <div class="row-main">
            <span class="row-title">Paid ahead</span>
            <span class="row-meta">Already in the balance, for months still to come</span>
          </div>
          <span class="amount">${money(inAhead)}</span>
        </div>` : ''}${inLate ? `
        <div class="row is-note">
          <div class="row-main">
            <span class="row-title">Paid late</span>
            <span class="row-meta">Received this month for earlier months</span>
          </div>
          <span class="amount">${money(inLate)}</span>
        </div>` : ''}`;
    }

    if (catEl) {
      const cats = byCategory(ledger.expenses);
      catEl.innerHTML = cats.length ? categoryRows(cats, cfg)
        : '<p class="state">No spending recorded yet.</p>';
    }

    if (topEl) {
      const top = topItems(ledger.expenses, await loadCatalog(), 5);
      topEl.innerHTML = top.length ? itemRows(top)
        : '<p class="state">Nothing bought yet.</p>';
    }

    if (histEl) {
      const entries = [
        ...ledger.contributions.map(c => {
          const dated = String(c.date).slice(0, 7);
          const ahead = c.month > dated, late = c.month < dated;
          return {
            date: c.date,
            title: c.name === CORRECTION ? CORRECTION : `${c.name} paid in`,
            meta: ahead || late ? `for ${monthLabel(c.month)}` : monthLabel(c.month),
            tag: ahead ? 'In advance' : late ? 'Late' : '', cents: c.cents, dir: 'in',
            correction: isCorrection(c),
          };
        }),
        ...ledger.expenses.map(e => {
          const meta = (cfg.categories || {})[e.category] || {};
          return {
            date: e.date, title: e.description,
            meta: `${meta.emoji || ''} ${meta.label || e.category}`.trim(),
            cents: e.cents, dir: 'out',
          };
        }),
      ].sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0));

      // One collapsible group per calendar month of the row's date, newest
      // first; entries are already sorted, so Map order is newest month first.
      const groups = new Map();
      for (const e of entries) {
        const key = String(e.date).slice(0, 7);
        const g = groups.get(key) || { key, inC: 0, outC: 0, rows: [] };
        if (e.dir === 'out') g.outC += e.cents;
        else if (e.correction) g.outC -= e.cents;
        else g.inC += e.cents;
        g.rows.push(e);
        groups.set(key, g);
      }
      const openKey = groups.has(monthKey) ? monthKey : [...groups.keys()][0];

      histEl.innerHTML = entries.length ? [...groups.values()].map(g => `
        <details class="month-group"${g.key === openKey ? ' open' : ''}>
          <summary>
            <span class="month-head">
              <span class="month-name">${escapeHtml(monthLabel(g.key))}</span>
              <span class="month-totals">
                <span class="is-in">+${money(g.inC)}</span>
                <span class="is-out">-${money(g.outC)}</span>
                <span class="month-net">${money(g.inC - g.outC)} net</span>
              </span>
            </span>
          </summary>${g.rows.map(e => `
          <div class="row">
            <div class="row-main">
              <span class="row-title">${escapeHtml(e.title)}${e.tag ? ` <span class="tag">${escapeHtml(e.tag)}</span>` : ''}</span>
              <span class="row-meta">${escapeHtml(dayLabel(e.date))} · ${escapeHtml(e.meta)}</span>
            </div>
            <span class="amount is-${e.dir}">${e.dir === 'in' ? '+' : '-'}${money(e.cents)}</span>
          </div>`).join('')}
        </details>`).join('') : '<p class="state">Nothing recorded yet.</p>';
    }
  }

  async function initYear() {
    const monthKey = currentMonthKey();
    const asked = /[?&]y=(\d{4})(?:[&#]|$)/.exec(location.search || '');
    const year = asked && asked[1] >= '2000' ? asked[1] : monthKey.slice(0, 4);
    const title = `${year} in review`;
    document.title = `${title} — Office Pantry`;
    setPeriod('Money in, money out, what got bought');
    const titleEl = document.querySelector('[data-year-title]');
    if (titleEl) titleEl.textContent = `📅 ${title}`;

    const summaryEl = document.querySelector('[data-year-summary]');
    const monthsEl = document.querySelector('[data-year-months]');
    const catEl = document.querySelector('[data-year-categories]');
    const itemsEl = document.querySelector('[data-year-items]');
    const panels = [summaryEl, monthsEl, catEl, itemsEl].filter(Boolean);

    let cfg = {}, ledger;
    try { cfg = await loadConfig(); } catch (e) { console.error(e); }
    try {
      ledger = await loadLedger();
    } catch (err) {
      console.error(err);
      panels.forEach(el => fail(el, 'Could not load the ledger files.'));
      return;
    }

    const contributions = ledger.contributions.filter(c => String(c.date).slice(0, 4) === year);
    const expenses = ledger.expenses.filter(e => String(e.date).slice(0, 4) === year);
    if (!contributions.length && !expenses.length) {
      panels.forEach(el => { el.innerHTML = `<p class="state">Nothing recorded in ${year}.</p>`; });
      return;
    }

    const inC = paidIn(contributions), outC = sum(expenses) - corrected(contributions);
    const people = new Set(contributions.filter(c => c.name !== CORRECTION)
      .map(c => normalizeName(c.name)).filter(Boolean)).size;
    if (summaryEl) {
      summaryEl.innerHTML = `
        <div class="row">
          <div class="row-main"><span class="row-title">Contributions in</span></div>
          <span class="amount is-in">+${money(inC)}</span>
        </div>
        <div class="row">
          <div class="row-main"><span class="row-title">Spent</span></div>
          <span class="amount is-out">-${money(outC)}</span>
        </div>
        <div class="row is-total">
          <div class="row-main"><span class="row-title">Net for ${year}</span></div>
          <span class="amount">${money(inC - outC)}</span>
        </div>
        <div class="row is-note">
          <div class="row-main"><span class="row-title">${people === 1 ? '1 person chipped in' : `${people} people chipped in`}</span></div>
        </div>`;
    }

    if (monthsEl) {
      // From the first month with any row to the latest (or the current month
      // of the current year), so months before the fund existed stay out.
      const rowMonths = [...contributions, ...expenses].map(r => String(r.date).slice(5, 7)).sort();
      const last = year === monthKey.slice(0, 4)
        ? Math.max(Number(rowMonths[rowMonths.length - 1]), Number(monthKey.slice(5)))
        : Number(rowMonths[rowMonths.length - 1]);
      const perMonth = [];
      for (let m = Number(rowMonths[0]); m <= last; m++) {
        const key = `${year}-${String(m).padStart(2, '0')}`;
        perMonth.push({ label: MONTHS[m - 1], cents: sum(expenses.filter(e => e.month === key)) });
      }
      const max = Math.max(...perMonth.map(p => p.cents));
      monthsEl.innerHTML = perMonth.map(p => `
          <div class="row">
            <div class="row-main">
              <span class="row-title">${p.label}</span>
              <div class="bar-track"><div class="bar-fill" style="width:${max > 0 ? Math.round((p.cents / max) * 100) : 0}%"></div></div>
            </div>
            <span class="amount">${money(p.cents)}</span>
          </div>`).join('');
    }

    if (catEl) {
      const cats = byCategory(expenses);
      catEl.innerHTML = cats.length ? categoryRows(cats, cfg)
        : '<p class="state">No spending recorded.</p>';
    }

    if (itemsEl) {
      const top = topItems(expenses, await loadCatalog(), 10);
      itemsEl.innerHTML = top.length ? itemRows(top)
        : '<p class="state">No spending recorded.</p>';
    }
  }

  async function initSuggestions() {
    setPeriod(monthLabel(currentMonthKey()));
    const formEl = document.querySelector('[data-form]');
    const listEl = document.querySelector('[data-suggestions]');

    let cfg = {};
    try { cfg = await loadConfig(); } catch (e) { console.error(e); }

    if (formEl) {
      if (cfg.suggestionFormUrl) {
        formEl.innerHTML =
          `<iframe class="form-embed" src="${escapeHtml(cfg.suggestionFormUrl)}"
             height="620" loading="lazy" title="Suggest something"></iframe>`;
      } else {
        formEl.innerHTML =
          '<p class="state">The suggestion form has not been linked yet. ' +
          'Add its URL to <code>data/config.json</code>.</p>';
      }
    }

    if (!listEl) return;

    if (!cfg.suggestionSheetCsvUrl) {
      listEl.innerHTML = '<p class="state">Suggestions will appear here once the ' +
        'response sheet is published.</p>';
      return;
    }

    // Google's published-CSV endpoint is the one piece outside this repo's
    // control. If it will not load, the form above still works — degrade to a
    // link rather than showing a broken page.
    try {
      const rows = parseCSV(await fetchText(cfg.suggestionSheetCsvUrl));
      if (!rows.length) {
        listEl.innerHTML = '<p class="state">No suggestions yet. Be the first.</p>';
        return;
      }
      const key = k => Object.keys(rows[0]).find(h => h.toLowerCase().includes(k));
      const productKey = key('product') || key('suggest') || Object.keys(rows[0])[1];
      const categoryKey = key('categor');

      // Same product, spelled differently, is one suggestion with a count.
      const groups = new Map();
      rows.forEach((r, i) => {
        const product = r[productKey] || '(blank)';
        const key = normalizeName(product);
        const g = groups.get(key) || { key, count: 0 };
        g.count++;
        g.last = i;                      // rows are oldest first
        g.product = product;
        g.cat = categoryKey ? r[categoryKey] : '';
        groups.set(key, g);
      });

      // "Bought" needs the ledger; without it the list is still worth showing.
      const bought = new Set();
      try {
        const [ledger, catalog] = await Promise.all([loadLedger(), loadCatalog()]);
        const index = catalogIndex(catalog);
        for (const e of ledger.expenses) {
          bought.add(normalizeName(e.description));
          const item = index.get(normalizeName(e.description));
          if (item) {
            [item.name, ...(item.aliases || [])].forEach(n => bought.add(normalizeName(n)));
          }
        }
      } catch (err) { console.error(err); }

      listEl.innerHTML = [...groups.values()]
        .sort((a, b) => b.count - a.count || b.last - a.last).map(g => {
          const meta = (cfg.categories || {})[String(g.cat).toLowerCase()] || {};
          const label = g.cat ? `${meta.emoji || ''} ${meta.label || g.cat}`.trim() : '';
          return `
          <div class="row">
            <div class="row-main">
              <span class="row-title">${escapeHtml(g.product)}${g.count > 1 ? ` <span class="tag">×${g.count}</span>` : ''}${bought.has(g.key) ? ' <span class="tag is-done">Bought ✓</span>' : ''}</span>
              ${label ? `<span class="row-meta">${escapeHtml(label)}</span>` : ''}
            </div>
          </div>`;
        }).join('');
    } catch (err) {
      console.error(err);
      listEl.innerHTML =
        '<p class="state">The live list could not be loaded, but your suggestion ' +
        'above still goes through.</p>';
    }
  }

  return { parseCSV, toCents, money, balance, byCategory, loadLedger, loadCatalog,
    normalizeName, canonicalName, topItems, runway, runwayMessage,
    initIndex, initBudget, initSuggestions, initYear };
})();
