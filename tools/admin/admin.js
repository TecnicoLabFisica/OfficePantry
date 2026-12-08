/* Command center page. Talks to tools/admin.py through /api/*; with no server
 * behind it (e.g. on GitHub Pages) it shows one line and nothing else.
 *
 * The first half is pure functions -- money, search, receipts -- so they can be
 * tested without a DOM. Money is integer cents throughout: the server is sent
 * cents and sends cents back. */

const Admin = (() => {
  'use strict';

  /* ======================= pure logic ======================= */

  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
    'August', 'September', 'October', 'November', 'December'];

  // The same rule as tools/doctor.py normalize_name: accents off, lowercase,
  // whitespace collapsed -- "Galletás  RITZ" is "galletas ritz".
  function normalize(s) {
    return String(s ?? '').normalize('NFD').replace(/\p{M}/gu, '')
      .toLowerCase().trim().replace(/\s+/g, ' ');
  }

  // "1.25", "1,25", "$1.25", "5" -> cents. Anything else -> null.
  function parseMoney(str) {
    const m = /^\$?\s*(\d*)(?:[.,](\d{1,2}))?$/.exec(String(str ?? '').trim());
    if (!m || (m[1] === '' && m[2] === undefined)) return null;
    return parseInt(m[1] || '0', 10) * 100 + parseInt((m[2] || '').padEnd(2, '0') || '0', 10);
  }

  function money(cents, symbol = '$') {
    const abs = Math.abs(cents);
    return `${cents < 0 ? '-' : ''}${symbol}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`;
  }

  // "$5" for whole amounts, "$2.50" otherwise -- how people write it in a chat.
  function plainMoney(cents, symbol = '$') {
    return cents % 100 === 0 ? `${symbol}${cents / 100}` : money(cents, symbol);
  }

  function monthLabel(month) {
    const [y, m] = String(month).split('-');
    return `${MONTHS[parseInt(m, 10) - 1] || m} ${y}`;
  }

  function addMonths(month, n) {
    const i = parseInt(month.slice(0, 4), 10) * 12 + parseInt(month.slice(5, 7), 10) - 1 + n;
    return `${String(Math.floor(i / 12)).padStart(4, '0')}-${String(i % 12 + 1).padStart(2, '0')}`;
  }

  // What the bill charges for one line: qty x unit price, plus tax when it has it.
  function lineCents(qty, unitCents, iva, rate) {
    return iva ? Math.round(qty * unitCents * (100 + rate) / 100) : qty * unitCents;
  }

  // A line's final amount: its computed price plus any rounding the admin
  // absorbed into it to match the printed bill.
  function lineTotal(line, rate) {
    return lineCents(line.qty, line.unitCents, line.iva, rate) + (line.adjustCents || 0);
  }

  function receiptTotals(lines, rate) {
    const subtotalCents = lines.reduce((s, l) => s + l.qty * l.unitCents, 0);
    const totalCents = lines.reduce((s, l) => s + lineTotal(l, rate), 0);
    return { subtotalCents, taxCents: totalCents - subtotalCents, totalCents };
  }

  // Catalog search as you type: every word must appear in the name or an alias
  // (accents and case ignored); prefix matches on the name come first.
  function searchCatalog(items, query) {
    const q = normalize(query);
    const byUse = (a, b) => (b.timesBought || 0) - (a.timesBought || 0)
      || a.name.localeCompare(b.name);
    if (!q) return items.slice().sort(byUse);
    const tokens = q.split(' ');
    const ranked = [];
    for (const item of items) {
      const name = normalize(item.name);
      const aliases = (item.aliases || []).map(normalize);
      const spellings = [name, ...aliases];
      if (!tokens.every(t => spellings.some(s => s.includes(t)))) continue;
      let rank = 4;
      if (name.startsWith(q)) rank = 0;
      else if (name.includes(q)) rank = 1;
      else if (tokens.every(t => name.includes(t))) rank = 2;
      else if (aliases.some(a => a.startsWith(q))) rank = 3;
      ranked.push({ item, rank });
    }
    ranked.sort((a, b) => a.rank - b.rank || byUse(a.item, b.item));
    return ranked.map(r => r.item);
  }

  // The bill and the lines differ by a few cents of rounding: move the
  // difference into the largest line, so the saved total is the printed one.
  function absorbDifference(lines, diffCents, rate = 0) {
    const copy = lines.map(l => ({ ...l }));
    if (!copy.length || !diffCents) return copy;
    let largest = 0;
    copy.forEach((l, i) => {
      if (lineTotal(l, rate) > lineTotal(copy[largest], rate)) largest = i;
    });
    copy[largest].adjustCents = (copy[largest].adjustCents || 0) + diffCents;
    return copy;
  }

  // "Office Pantry – December 2026: still missing Nicole, Daniel ($5 each). Thanks!"
  function reminderText({ fundName = 'Office Pantry', month, members, symbol = '$' }) {
    const head = `${fundName} – ${monthLabel(month)}:`;
    const owing = members.filter(m => m.remainingCents > 0);
    if (!owing.length) return `${head} everyone has paid. Thanks!`;
    const amounts = new Set(owing.map(m => m.remainingCents));
    if (amounts.size === 1) {
      const each = plainMoney([...amounts][0], symbol);
      return `${head} still missing ${owing.map(m => m.name).join(', ')} `
        + `(${each}${owing.length > 1 ? ' each' : ''}). Thanks!`;
    }
    return `${head} still missing `
      + owing.map(m => `${m.name} (${plainMoney(m.remainingCents, symbol)})`).join(', ')
      + '. Thanks!';
  }

  /* ======================= page ======================= */

  let S, $, $$;                       // state and query helpers, set in init()

  const esc = s => String(s ?? '').replace(/[&<>"']/g,
    c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const TABS = ['dashboard', 'payments', 'receipt', 'catalog', 'publish'];
  const TAB_KEY = 'pantry-admin-tab';

  const sym = () => S.state.config.currencySymbol;
  const $m = cents => money(cents, sym());
  const rate = () => Number(S.state.config.taxRate) || 0;
  const taxName = () => S.state.config.taxName || 'Tax';
  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

  async function api(path, body) {
    const base = new URL('../../api/', location.href).href;
    const init = body === undefined ? {} : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Pantry': '1' },
      body: JSON.stringify(body),
    };
    const res = await fetch(base + path, init);
    let data;
    try { data = await res.json(); } catch (e) { throw new Error(`Unexpected response (${res.status})`); }
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  // A write that succeeded but whose refreshed state could not be built comes
  // back with state: null and a warning. Show it and keep the old state.
  function refreshFailed(res) {
    if (res.state) return false;
    toast((res.warnings || []).join('\n')
      || 'Saved, but the page could not refresh. Reload before saving again.', 'error');
    return true;
  }

  /* ---------- toast, dialogs ---------- */

  let toastTimer = null;
  function toast(message, kind = '') {
    const el = $('[data-toast]');
    el.textContent = message;
    el.className = `toast show ${kind ? 'is-' + kind : ''}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), kind === 'error' || /\n/.test(message) ? 7000 : 3200);
  }

  const fail = e => toast(e.message || String(e), 'error');

  function ask(title, text, okLabel = 'OK', danger = false) {
    return new Promise(resolve => {
      const d = $('[data-confirm]');
      $('[data-confirm-title]').textContent = title;
      $('[data-confirm-body]').textContent = text;
      const ok = $('[data-confirm-ok]');
      ok.textContent = okLabel;
      ok.classList.toggle('danger', danger);
      ok.classList.toggle('primary', !danger);
      d.returnValue = '';
      d.addEventListener('close', () => resolve(d.returnValue === 'ok'), { once: true });
      d.showModal();
    });
  }

  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* fall through */ }
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.append(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  /* ---------- shared pieces ---------- */

  function doctorHtml(a) {
    const bad = a.errors.length, warn = a.warnings.length;
    const [cls, text] = bad ? ['is-bad', `✕ ${plural(bad, 'error')} — do not publish`]
      : warn ? ['is-warn', `⚠︎ Ledger is valid · ${plural(warn, 'warning')}`]
        : ['is-ok', '✓ Ledger is clean'];
    const list = (items, c, open) => items.length
      ? `<details class="${c}" ${open ? 'open' : ''}><summary>${plural(items.length, c === 'bad' ? 'error' : 'warning')}</summary>
          <ul>${items.map(i => `<li>${esc(i)}</li>`).join('')}</ul></details>` : '';
    return `<div class="doctor-summary ${cls}">${text}</div>${list(a.errors, 'bad', true)}${list(a.warnings, 'warn', false)}`;
  }

  function renderBadge() {
    const g = S.state.git, el = $('[data-badge]');
    const parts = [];
    if (g.dirtyFiles.length) parts.push(`${plural(g.dirtyFiles.length, 'file')} changed, not committed`);
    if (g.ahead) parts.push(`${plural(g.ahead, 'commit')} not pushed`);
    else if (g.ahead === null) parts.push(`branch ${g.branch} is not on GitHub yet`);
    const bad = !S.state.analysis.ok;
    if (bad) parts.unshift('ledger has errors');
    el.textContent = parts.length ? parts.join(' · ') : 'Everything is committed and pushed ✓';
    el.className = `changes-badge ${bad ? 'is-error' : parts.length ? '' : 'is-clean'}`;
  }

  /* ---------- tabs ---------- */

  function setTab(name, remember = true) {
    if (!TABS.includes(name)) name = 'dashboard';
    S.tab = name;
    $$('[data-tab]').forEach(s => { s.hidden = s.dataset.tab !== name; });
    $$('[data-tab-btn]').forEach(b => {
      b.setAttribute('aria-selected', String(b.dataset.tabBtn === name));
    });
    if (remember) { try { localStorage.setItem(TAB_KEY, name); } catch (e) { /* private mode */ } }
    if (name === 'publish') loadDiff();
    if (name === 'receipt') setTimeout(() => $('[data-r-search]').focus(), 0);
  }

  async function refresh() {
    S.state = await api('state');
    const pm = S.payMonth || S.state.month;
    S.payMonth = pm;
    S.payState = pm === S.state.month ? S.state : await api('state?month=' + pm);
    renderAll();
  }

  function renderAll() {
    $('[data-period]').textContent = `${S.state.config.fundName} · admin`;
    renderBadge();
    renderDashboard();
    renderPayments();
    renderReceipt();
    renderCatalog();
    renderPublishStatus();
  }

  /* ---------- dashboard ---------- */

  function renderDashboard() {
    const a = S.state.analysis, r = S.state.runway;
    const bal = $('[data-balance]');
    bal.textContent = $m(a.balanceCents);
    bal.classList.toggle('is-negative', a.balanceCents < 0);
    $('[data-runway]').textContent = r.weeks === null
      ? 'Not enough spending history for a runway yet'
      : `Lasts about ${plural(r.weeks, 'week')} at ${$m(r.avgMonthlyCents)} a month`;

    $('[data-doctor]').innerHTML = doctorHtml(a);
    $('[data-members-title]').textContent = monthLabel(S.state.month);

    const cuota = a.cuotaCents;
    $('[data-chips]').innerHTML = a.members.length ? a.members.map(m => {
      if (m.remainingCents <= 0) return `<span class="chip is-paid">✓ ${esc(m.name)}</span>`;
      if (m.paidCents > 0) {
        return `<span class="chip is-partial">${esc(m.name)} · ${$m(m.paidCents)} of ${$m(cuota)}</span>`;
      }
      return `<span class="chip is-owing">${esc(m.name)} · ${$m(m.remainingCents)}</span>`;
    }).join('') : '<p class="state">Nobody is on the roster for this month.</p>';

    const recent = S.state.recent;
    $('[data-recent]').innerHTML = recent.length ? recent.map(e => `
      <div class="row">
        <div class="row-main">
          <span class="row-title">${esc(e.title)}</span>
          <span class="row-meta">${esc(e.date)} · ${esc(e.meta)}</span>
        </div>
        <span class="amount is-${e.kind === 'in' ? 'in' : 'out'}">${e.kind === 'in' ? '+' : '-'}${$m(e.cents)}</span>
      </div>`).join('') : '<p class="state">Nothing recorded yet.</p>';
  }

  /* ---------- payments ---------- */

  function paySelection() {
    return Object.entries(S.pay).map(([name, text]) => ({ name, text, cents: parseMoney(text) }));
  }

  function renderPayments() {
    const select = $('[data-pay-month]');
    const months = [];
    // Two months back for late payments, three ahead for payments in advance.
    // doctor accepts a late month up to 12 months back; older is likely a typo.
    for (let k = -2; k <= 3; k++) months.push(addMonths(S.state.month, k));
    if (!months.includes(S.payMonth)) months.push(S.payMonth);
    select.innerHTML = months.map(m => `<option value="${m}">${monthLabel(m)}${
      m === S.state.month ? ' (this month)' : m > S.state.month ? ' (in advance)' : ' (late)'}</option>`).join('');
    select.value = S.payMonth;

    const dateEl = $('[data-pay-date]');
    if (!dateEl.value) dateEl.value = S.state.today;

    const a = S.payState.analysis, cuota = a.cuotaCents;
    $('[data-pay-title]').textContent = `${monthLabel(S.payMonth)} · ${$m(cuota)} each`;
    $('[data-pay-list]').innerHTML = a.members.length ? a.members.map(m => {
      const on = m.name in S.pay;
      const status = m.remainingCents <= 0
        ? `<span class="status-paid">Paid ✓ ${$m(m.paidCents)}</span>`
        : m.paidCents > 0 ? `<span class="status-partial">${$m(m.paidCents)} of ${$m(cuota)} — ${$m(m.remainingCents)} to go</span>`
          : `Owes ${$m(m.remainingCents)}`;
      return `<div class="row selectable ${on ? 'is-selected' : ''}" data-name="${esc(m.name)}"
          role="checkbox" aria-checked="${on}" tabindex="0">
        <span class="check">✓</span>
        <div class="row-main"><span class="row-title">${esc(m.name)}</span><span class="row-meta">${status}</span></div>
        ${on ? `<div class="row-input"><input type="text" inputmode="decimal" class="num"
            aria-label="Amount for ${esc(m.name)}" value="${esc(S.pay[m.name])}" data-amount></div>` : ''}
      </div>`;
    }).join('') : '<p class="state">Nobody on the roster pays for this month.</p>';
    updatePaySummary();
  }

  function updatePaySummary() {
    const sel = paySelection();
    const btn = $('[data-pay-submit]');
    const bad = sel.some(s => !s.cents);
    const total = sel.reduce((n, s) => n + (s.cents || 0), 0);
    btn.disabled = !sel.length || bad;
    btn.textContent = sel.length ? `Record ${plural(sel.length, 'payment')} · ${$m(total)}` : 'Record payments';
    $$('[data-amount]').forEach(inp => {
      inp.classList.toggle('is-bad', !parseMoney(inp.value));
    });
  }

  function togglePayer(name) {
    if (name in S.pay) delete S.pay[name];
    else {
      const m = S.payState.analysis.members.find(x => x.name === name);
      const due = m.remainingCents > 0 ? m.remainingCents : S.payState.analysis.cuotaCents;
      S.pay[name] = (due / 100).toFixed(2);
    }
    renderPayments();
    const row = $$('[data-pay-list] .row').find(r => r.dataset.name === name);
    if (row) row.focus();
  }

  async function submitPayments(btn) {
    const entries = paySelection().map(s => ({ name: s.name, cents: s.cents }));
    btn.disabled = true;
    try {
      const res = await api('contributions', {
        date: $('[data-pay-date]').value, month: S.payMonth, entries,
      });
      S.pay = {};
      if (refreshFailed(res)) return;
      let msg = `Saved ${plural(res.written, 'row')} · ledger ${res.state.analysis.ok ? 'clean ✓' : 'has errors ✗'}`;
      if (res.warnings.length) msg += '\n' + res.warnings.join('\n');
      toast(msg, res.state.analysis.ok ? '' : 'error');
      await refresh();
    } catch (e) { fail(e); } finally { updatePaySummary(); }
  }

  /* ---------- receipt ---------- */

  const entry = () => ({
    qty: /^\d+$/.test($('[data-r-qty]').value.trim()) ? parseInt($('[data-r-qty]').value, 10) : null,
    unitCents: parseMoney($('[data-r-price]').value),
    iva: $('[data-r-iva]').checked,
  });

  function updateEntry() {
    const e = entry();
    const ok = e.qty >= 1 && e.unitCents;
    $('[data-r-linetotal]').textContent = ok ? $m(lineCents(e.qty, e.unitCents, e.iva, rate())) : $m(0);
    $('[data-r-qty]').classList.toggle('is-bad', e.qty === null || e.qty < 1);
  }

  function renderReceipt() {
    const cfg = S.state.config;
    const label = `+ ${taxName()} ${cfg.taxRate}%`;
    $('[data-r-iva-label]').textContent = label;
    $('[data-ni-iva-label]').textContent = `Usually has ${taxName()}`;
    $('[data-r-master-label]').textContent = `All ${label}`;
    const cats = Object.entries(cfg.categories).map(([k, v]) =>
      `<option value="${esc(k)}">${esc(v.emoji || '')} ${esc(v.label || k)}</option>`).join('');
    ['[data-ni-cat]', '[data-it-cat]'].forEach(sel => {
      const el = $(sel), keep = el.value;
      el.innerHTML = cats;
      if (keep) el.value = keep;
    });
    const dateEl = $('[data-r-date]');
    if (!dateEl.value) dateEl.value = S.state.today;
    updateEntry();
    renderLines();
  }

  function renderLines() {
    const lines = S.rc.lines, r = rate(), name = taxName();
    $('[data-r-count]').textContent = lines.length ? `(${lines.length})` : '';
    $('[data-r-master]').hidden = !lines.length;
    $('[data-r-all-iva]').checked = lines.length > 0 && lines.every(l => l.iva);
    $('[data-r-lines]').innerHTML = lines.length ? lines.map((l, i) => `
      <div class="row">
        <div class="row-main">
          <span class="row-title">${esc(l.name)}</span>
          <span class="row-meta">${l.qty} × ${$m(l.unitCents)}${l.iva ? ` + ${esc(name)}` : ''}${
            l.adjustCents ? ` · rounding ${l.adjustCents > 0 ? '+' : '-'}${$m(Math.abs(l.adjustCents))}` : ''}</span>
        </div>
        <span class="amount is-out">${$m(lineTotal(l, r))}</span>
        <button type="button" class="icon-btn" data-edit="${i}" aria-label="Edit ${esc(l.name)}">✎</button>
        <button type="button" class="icon-btn" data-del="${i}" aria-label="Remove ${esc(l.name)}">✕</button>
      </div>`).join('') : '<p class="state">No lines yet. Search an item above.</p>';

    const t = receiptTotals(lines, r);
    $('[data-r-totals]').innerHTML = lines.length ? `<div class="totals">
      <div class="row totals-row"><div class="row-main"><span class="row-title">Subtotal</span></div><span class="amount">${$m(t.subtotalCents)}</span></div>
      <div class="row totals-row"><div class="row-main"><span class="row-title">${esc(name)} (${esc(String(S.state.config.taxRate))}%)</span></div><span class="amount">${$m(t.taxCents)}</span></div>
      <div class="row totals-row is-total"><div class="row-main"><span class="row-title">Total</span></div><span class="amount">${$m(t.totalCents)}</span></div>
    </div>` : '';

    const save = $('[data-r-save]');
    save.disabled = !lines.length || lines.some(l => lineTotal(l, r) <= 0);
    save.textContent = lines.length ? `Save receipt · ${plural(lines.length, 'line')} · ${$m(t.totalCents)}` : 'Save receipt';
    renderMatch(t);
  }

  function renderMatch(t) {
    const text = $('[data-r-bill]').value.trim(), out = $('[data-r-match]'), btn = $('[data-r-absorb]');
    btn.hidden = true;
    out.className = 'match';
    if (!text || !S.rc.lines.length) { out.textContent = ''; return; }
    const bill = parseMoney(text);
    if (bill === null) { out.textContent = 'Not a valid amount'; out.classList.add('is-off'); return; }
    const diff = bill - t.totalCents;
    if (diff === 0) { out.textContent = '✓ Matches the bill'; out.classList.add('is-ok'); return; }
    out.classList.add('is-off');
    out.textContent = `off by ${$m(Math.abs(diff))} — the ${diff > 0 ? 'bill is higher' : 'lines are higher'}`;
    if (Math.abs(diff) <= 5) {
      btn.hidden = false;
      btn.textContent = 'Absorb difference into the largest line';
      btn.dataset.diff = String(diff);
    }
  }

  function showResults(show) {
    const box = $('[data-r-results]');
    box.hidden = !show;
    $('[data-r-search]').setAttribute('aria-expanded', String(show));
  }

  function renderResults() {
    const q = $('[data-r-search]').value;
    const found = searchCatalog(S.state.catalog, q).slice(0, 8);
    const exact = found.some(i => normalize(i.name) === normalize(q)
      || (i.aliases || []).some(a => normalize(a) === normalize(q)));
    S.results = found.map(item => ({ item }));
    if (q.trim() && !exact) S.results.push({ create: q.trim() });
    S.active = 0;
    paintResults();
    showResults(S.results.length > 0);
  }

  function paintResults() {
    const cats = S.state.config.categories;
    $('[data-r-results]').innerHTML = S.results.map((r, i) => {
      const cls = `result ${i === S.active ? 'is-active' : ''}`;
      if (r.create) return `<button type="button" class="${cls} is-new" data-pick="${i}" role="option">+ New item “${esc(r.create)}”</button>`;
      const it = r.item, c = cats[it.category] || {};
      const hint = it.lastCents !== null && it.lastCents !== undefined ? `last line ${$m(it.lastCents)}` : 'new';
      const alias = (it.aliases || []).find(a => normalize(a).includes(normalize($('[data-r-search]').value)) && normalize(it.name).indexOf(normalize($('[data-r-search]').value)) < 0);
      return `<button type="button" class="${cls}" data-pick="${i}" role="option">
        <span>${esc(c.emoji || '•')}</span>
        <span class="r-main"><span class="r-name">${esc(it.name)}</span>${
          alias ? `<span class="r-sub">also “${esc(alias)}”${it.iva ? '' : ' · no ' + esc(taxName())}</span>` : (it.iva ? '' : `<span class="r-sub">no ${esc(taxName())}</span>`)}</span>
        <span class="r-last">${hint}</span></button>`;
    }).join('');
    const act = $('[data-r-results] .is-active');
    if (act) act.scrollIntoView({ block: 'nearest' });
  }

  function pickResult(i) {
    const r = S.results[i];
    if (!r) return;
    if (r.create) { openNewForm(r.create); return; }
    pickItem(r.item);
  }

  function pickItem(item) {
    S.cur = item;
    $('[data-r-search]').value = item.name;
    $('[data-r-iva]').checked = item.iva;
    showResults(false);
    updateEntry();
    $('[data-r-price]').focus();
  }

  function addLine() {
    const e = entry();
    if (!S.cur) { toast('Pick an item from the catalog, or add a new one.', 'error'); $('[data-r-search]').focus(); return; }
    if (!e.qty || e.qty < 1) { toast('Quantity must be a whole number, 1 or more.', 'error'); $('[data-r-qty]').focus(); return; }
    if (!e.unitCents) { toast('Enter the unit price as printed, like 1.25 or 1,25.', 'error'); $('[data-r-price]').focus(); return; }
    S.rc.lines.push({ name: S.cur.name, qty: e.qty, unitCents: e.unitCents, iva: e.iva, adjustCents: 0 });
    S.cur = null;
    $('[data-r-search]').value = '';
    $('[data-r-price]').value = '';
    $('[data-r-qty]').value = '1';
    $('[data-r-iva]').checked = $('[data-r-all-iva]').checked || false;
    updateEntry();
    renderLines();
    $('[data-r-search]').focus();
  }

  function editLine(i) {
    const l = S.rc.lines[i];
    const item = S.state.catalog.find(c => c.name === l.name);
    if (!item) return;
    S.rc.lines.splice(i, 1);
    S.cur = item;
    $('[data-r-search]').value = item.name;
    $('[data-r-qty]').value = String(l.qty);
    $('[data-r-price]').value = (l.unitCents / 100).toFixed(2);
    $('[data-r-iva]').checked = l.iva;
    updateEntry();
    renderLines();
    $('[data-r-price]').focus();
  }

  function openNewForm(name) {
    $('[data-r-newform]').hidden = false;
    $('[data-ni-name]').value = name || '';
    showResults(false);
    $('[data-ni-name]').focus();
  }

  async function saveNewItem() {
    try {
      const res = await api('catalog', {
        name: $('[data-ni-name]').value, category: $('[data-ni-cat]').value,
        iva: $('[data-ni-iva]').checked, aliases: [],
      });
      $('[data-r-newform]').hidden = true;
      if (refreshFailed(res)) return;
      toast(`Added “${res.item.name}” to the catalog`);
      await refresh();
      pickItem(S.state.catalog.find(c => c.name === res.item.name));
    } catch (e) { fail(e); }
  }

  async function saveReceipt(btn) {
    const r = rate();
    btn.disabled = true;
    try {
      const res = await api('expenses', {
        date: $('[data-r-date]').value,
        lines: S.rc.lines.map(l => ({ name: l.name, cents: lineTotal(l, r) })),
      });
      S.rc.lines = [];
      $('[data-r-bill]').value = '';
      if (refreshFailed(res)) { renderLines(); return; }
      toast(`Saved ${plural(res.written, 'row')} · ledger ${res.state.analysis.ok ? 'clean ✓' : 'has errors ✗'}`,
        res.state.analysis.ok ? '' : 'error');
      await refresh();
    } catch (e) { fail(e); renderLines(); }
  }

  /* ---------- catalog ---------- */

  function renderCatalog() {
    const q = $('[data-c-search]').value;
    const items = q.trim() ? searchCatalog(S.state.catalog, q) : S.state.catalog;
    const cats = S.state.config.categories;
    $('[data-c-list]').innerHTML = items.length ? items.map(it => {
      const c = cats[it.category] || {};
      const last = it.lastCents === null ? 'never bought'
        : `last line ${$m(it.lastCents)} on ${esc(it.lastDate)} · bought ${it.timesBought}×`;
      const aka = it.aliases.length ? ` · also ${it.aliases.map(esc).join(', ')}` : '';
      return `<div class="row selectable" data-item="${esc(it.name)}" tabindex="0" role="button">
        <span>${esc(c.emoji || '•')}</span>
        <div class="row-main">
          <span class="row-title">${esc(it.name)}${it.iva ? '' : ` <span class="tag">no ${esc(taxName())}</span>`}</span>
          <span class="row-meta">${last}${aka}</span>
        </div>
        <span class="row-meta">›</span></div>`;
    }).join('') : '<p class="state">No items match.</p>';
  }

  function openItemDialog(item) {
    S.editing = item ? item.name : null;
    $('[data-item-title]').textContent = item ? 'Edit item' : 'New item';
    $('[data-it-name]').value = item ? item.name : '';
    $('[data-it-cat]').value = item ? item.category : Object.keys(S.state.config.categories)[0];
    $('[data-it-iva]').checked = item ? item.iva : true;
    $('[data-it-iva-label]').textContent = `Usually has ${taxName()}`;
    $('[data-it-aliases]').value = item ? item.aliases.join('\n') : '';
    $('[data-it-delete]').hidden = !item;
    $('[data-it-error]').hidden = true;
    $('[data-item-dialog]').showModal();
  }

  async function saveItem() {
    const err = $('[data-it-error]');
    err.hidden = true;
    const body = {
      name: $('[data-it-name]').value, category: $('[data-it-cat]').value,
      iva: $('[data-it-iva]').checked,
      aliases: $('[data-it-aliases]').value.split('\n'),
    };
    if (S.editing !== null) body.originalName = S.editing;
    try {
      const res = await api('catalog', body);
      $('[data-item-dialog]').close();
      if (refreshFailed(res)) return;
      const kept = res.item.aliases.length > body.aliases.filter(a => a.trim()).length;
      toast(`Saved “${res.item.name}”${kept ? ' · old spelling kept as an alias' : ''}`);
      await refresh();
    } catch (e) { err.textContent = e.message; err.hidden = false; }
  }

  async function deleteItem() {
    const err = $('[data-it-error]');
    err.hidden = true;
    if (!await ask('Delete this item?', `“${S.editing}” will be removed from the catalog.`, 'Delete', true)) return;
    try {
      const res = await api('catalog/delete', { name: S.editing });
      $('[data-item-dialog]').close();
      if (refreshFailed(res)) return;
      toast(`Deleted “${S.editing}”`);
      await refresh();
    } catch (e) { err.textContent = e.message; err.hidden = false; }
  }

  /* ---------- publish ---------- */

  function renderPublishStatus() {
    const g = S.state.git, a = S.state.analysis;
    $('[data-pub-doctor]').innerHTML = doctorHtml(a);
    const rewrites = S.diff ? S.diff.rewrites : 0;
    $('[data-pub-commit]').disabled = !g.dirtyFiles.length || !a.ok || rewrites > 0;
    $('[data-pub-push]').disabled = g.ahead === 0;
    const note = $('[data-pub-branch]');
    note.hidden = !g.branch || g.branch === 'main';
    note.textContent = g.branch ? `You are on “${g.branch}”. The live site deploys from main, so pushing this branch does not update it.` : '';
    $('[data-pub-push]').textContent = g.ahead ? `Push · ${plural(g.ahead, 'commit')}` : g.ahead === null ? 'Push (new branch)' : 'Push';
  }

  async function loadDiff() {
    try {
      S.diff = await api('diff');
    } catch (e) { fail(e); return; }
    const d = S.diff;
    $('[data-pub-diff]').innerHTML = d.diff.trim() ? d.diff.split('\n').map(line => {
      let cls = '';
      if (/^(diff |index |new file|deleted file|\+\+\+|---)/.test(line)) cls = 'd-meta';
      else if (line.startsWith('@@')) cls = 'd-hunk';
      else if (line.startsWith('+')) cls = 'd-add';
      else if (line.startsWith('-')) cls = 'd-del';
      return `<span class="${cls}">${esc(line) || ' '}</span>`;
    }).join('') : 'No changes in data/.';
    const rw = $('[data-pub-rewrites]');
    rw.hidden = !d.rewrites;
    rw.textContent = `${plural(d.rewrites, 'existing ledger row')} changed or removed. The ledger is append-only, so the commit will be refused — discard, or add a correcting row instead.`;
    const msg = $('[data-pub-msg]');
    if (!S.msgDirty) msg.value = d.suggestedMessage;
    renderPublishStatus();
  }

  async function doCommit(btn) {
    const message = $('[data-pub-msg]').value;
    const files = S.state.git.dirtyFiles.map(f => f.path).join(', ');
    if (!await ask('Commit these changes?', `${message}\n\nFiles: ${files}`, 'Commit')) return;
    btn.disabled = true;
    try {
      const res = await api('commit', { message });
      const out = $('[data-pub-commit-out]');
      out.hidden = false;
      out.textContent = `Committed ${res.hash}\n${res.output}`;
      S.msgDirty = false;
      toast(`Committed ${res.hash} · ready to push`);
      await refresh();
      await loadDiff();
    } catch (e) { fail(e); renderPublishStatus(); }
  }

  async function doPush(btn) {
    const g = S.state.git;
    const heads = g.branch !== 'main'
      ? `\n\nThe live site deploys from main, and you are on “${g.branch}”: this will not update it.` : '';
    if (!await ask('Push to GitHub?',
      `Branch ${g.branch}${g.ahead ? ` · ${plural(g.ahead, 'commit')}` : ' · no upstream yet'}${heads}`, 'Push')) return;
    btn.disabled = true;
    toast('Pushing…');
    try {
      const res = await api('push', {});
      const out = $('[data-pub-push-out]');
      out.hidden = false;
      out.textContent = `${res.stdout}${res.stderr}`.trim() || `exit code ${res.code}`;
      if (res.code === 0) toast(`Pushed ${res.branch} ✓`); else toast('Push failed — see the output', 'error');
      await refresh();
    } catch (e) { fail(e); renderPublishStatus(); }
  }

  async function doDiscard() {
    if (!await ask('Discard uncommitted changes?',
      'Tracked files in data/ go back to the last commit. Untracked files are kept.', 'Discard', true)) return;
    try {
      const res = await api('discard', { confirm: 'discard' });
      $('[data-pub-discard-text]').value = '';
      $('[data-pub-discard]').disabled = true;
      S.msgDirty = false;
      toast('Discarded' + (res.untrackedKept.length ? ` · kept untracked: ${res.untrackedKept.join(', ')}` : ''));
      await refresh();
      await loadDiff();
    } catch (e) { fail(e); }
  }

  /* ---------- how this tab works (info sheet) ---------- */

  // Rebuilt from the current state every time the sheet opens, so its numbers are live.
  function openInfo() {
    const slides = AdminInfo.slides(S.tab, S.state, { esc, money: $m, monthLabel });
    $('#info-title').textContent = `${AdminInfo.TABS[S.tab] || ''} · how it works`;
    const track = $('[data-info-track]');
    track.innerHTML = slides.map((s, i) =>
      `<article class="slide"><h3>${i + 1} · ${esc(s.title)}</h3>${s.html}</article>`).join('');
    track.scrollTo({ left: 0, behavior: 'instant' });
    syncInfoDots();
  }

  function infoIndex() {
    const track = $('[data-info-track]'), cards = track.children;
    if (cards.length < 2) return 0;
    const step = cards[1].offsetLeft - cards[0].offsetLeft;
    return Math.max(0, Math.min(cards.length - 1, Math.round(track.scrollLeft / step)));
  }

  function syncInfoDots() {
    const at = infoIndex();
    $$('[data-info-dot]').forEach(d => d.setAttribute('aria-current', String(Number(d.dataset.infoDot) === at)));
  }

  function goInfo(i) {
    const track = $('[data-info-track]'), cards = track.children;
    if (!cards.length) return;
    const to = Math.max(0, Math.min(cards.length - 1, i));
    track.scrollTo({ left: cards[to].offsetLeft - cards[0].offsetLeft });   // CSS decides smooth or instant
  }

  function wireInfo() {
    const sheet = $('#info-sheet');
    sheet.addEventListener('toggle', e => { if (e.newState === 'open') openInfo(); });
    $('[data-info-track]').addEventListener('scroll', syncInfoDots, { passive: true });
    $('[data-info-prev]').addEventListener('click', () => goInfo(infoIndex() - 1));
    $('[data-info-next]').addEventListener('click', () => goInfo(infoIndex() + 1));
    $$('[data-info-dot]').forEach(d => d.addEventListener('click', () => goInfo(Number(d.dataset.infoDot))));
    document.addEventListener('keydown', e => {
      if ((e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') || !sheet.matches(':popover-open')
        || e.target.closest('input, textarea, select')) return;
      e.preventDefault();
      goInfo(infoIndex() + (e.key === 'ArrowRight' ? 1 : -1));
    });
  }

  /* ---------- wiring ---------- */

  function wire() {
    wireInfo();
    $('[data-badge]').addEventListener('click', () => setTab('publish'));
    $('[data-exit]').addEventListener('click', async e => {
      const btn = e.currentTarget, g = S.state.git;
      if (g.dirtyFiles.length || g.ahead) {
        const sure = await ask('Exit with unpublished changes?',
          `${$('[data-badge]').textContent}. They stay saved on disk; you can publish them next time.`, 'Exit', true);
        if (!sure) return;
      }
      btn.disabled = true;
      try {
        await api('shutdown', {});
      } catch (err) {
        btn.disabled = false;
        toast(err.message, 'error');
        return;
      }
      const note = $('[data-offline]');
      $('#app').hidden = true;
      $('[data-info-btn]').hidden = true;
      note.hidden = false;
      note.classList.remove('is-error');
      note.textContent = 'Command center closed. You can close this tab.';
      window.close();
    });
    $$('[data-tab-btn]').forEach(b => b.addEventListener('click', () => setTab(b.dataset.tabBtn)));

    // dashboard
    $('[data-copy-reminder]').addEventListener('click', async () => {
      const text = reminderText({
        fundName: S.state.config.fundName, month: S.state.month,
        members: S.state.analysis.members, symbol: sym(),
      });
      toast(await copyText(text) ? `Copied: ${text}` : 'Could not copy — select the text manually', 'ok');
    });

    // payments
    $('[data-pay-month]').addEventListener('change', async e => {
      S.payMonth = e.target.value;
      S.pay = {};
      try { await refresh(); } catch (err) { fail(err); }
    });
    const list = $('[data-pay-list]');
    list.addEventListener('click', e => {
      const row = e.target.closest('.row');
      if (!row || e.target.closest('.row-input')) return;
      togglePayer(row.dataset.name);
    });
    list.addEventListener('keydown', e => {
      if ((e.key === ' ' || e.key === 'Enter') && e.target.classList.contains('row')) {
        e.preventDefault();
        togglePayer(e.target.dataset.name);
      }
    });
    list.addEventListener('input', e => {
      if (!e.target.matches('[data-amount]')) return;
      S.pay[e.target.closest('.row').dataset.name] = e.target.value;
      updatePaySummary();
    });
    $('[data-pay-all]').addEventListener('click', () => {
      S.payState.analysis.members.filter(m => m.remainingCents > 0).forEach(m => {
        if (!(m.name in S.pay)) S.pay[m.name] = (m.remainingCents / 100).toFixed(2);
      });
      renderPayments();
    });
    $('[data-pay-none]').addEventListener('click', () => { S.pay = {}; renderPayments(); });
    $('[data-pay-submit]').addEventListener('click', e => submitPayments(e.currentTarget));

    // receipt
    const search = $('[data-r-search]');
    search.addEventListener('input', () => { S.cur = null; renderResults(); });
    search.addEventListener('focus', renderResults);
    search.addEventListener('keydown', e => {
      const open = !$('[data-r-results]').hidden;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        if (!open) { renderResults(); e.preventDefault(); return; }
        e.preventDefault();
        const n = S.results.length;
        S.active = (S.active + (e.key === 'ArrowDown' ? 1 : n - 1)) % n;
        paintResults();
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (open && S.results.length) pickResult(S.active);
        else if (S.cur) $('[data-r-price]').focus();
      } else if (e.key === 'Escape') showResults(false);
    });
    $('[data-r-results]').addEventListener('click', e => {
      const b = e.target.closest('[data-pick]');
      if (b) pickResult(Number(b.dataset.pick));
    });
    document.addEventListener('click', e => {
      if (!e.target.closest('.field.search')) showResults(false);
    });
    $('[data-r-qty]').addEventListener('input', updateEntry);
    $('[data-r-qty]').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); $('[data-r-price]').focus(); } });
    $('[data-r-price]').addEventListener('input', updateEntry);
    $('[data-r-price]').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); addLine(); } });
    $('[data-r-iva]').addEventListener('change', updateEntry);
    $('[data-r-add]').addEventListener('click', addLine);
    $('[data-r-new]').addEventListener('click', () => openNewForm(search.value.trim()));
    $('[data-ni-save]').addEventListener('click', saveNewItem);
    $('[data-ni-name]').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); saveNewItem(); } });
    $('[data-ni-cancel]').addEventListener('click', () => { $('[data-r-newform]').hidden = true; });
    $('[data-r-lines]').addEventListener('click', e => {
      const edit = e.target.closest('[data-edit]'), del = e.target.closest('[data-del]');
      if (edit) editLine(Number(edit.dataset.edit));
      if (del) { S.rc.lines.splice(Number(del.dataset.del), 1); renderLines(); }
    });
    $('[data-r-all-iva]').addEventListener('change', e => {
      S.rc.lines.forEach(l => { l.iva = e.target.checked; l.adjustCents = 0; });
      $('[data-r-iva]').checked = e.target.checked;
      updateEntry();
      renderLines();
    });
    $('[data-r-bill]').addEventListener('input', () => renderMatch(receiptTotals(S.rc.lines, rate())));
    $('[data-r-absorb]').addEventListener('click', e => {
      const next = absorbDifference(S.rc.lines, Number(e.currentTarget.dataset.diff), rate());
      if (next.some(l => lineTotal(l, rate()) <= 0)) { toast('That would make a line free — fix the prices instead.', 'error'); return; }
      S.rc.lines = next;
      renderLines();
    });
    $('[data-r-save]').addEventListener('click', e => saveReceipt(e.currentTarget));

    // catalog
    $('[data-c-search]').addEventListener('input', renderCatalog);
    $('[data-c-add]').addEventListener('click', () => openItemDialog(null));
    const open = row => {
      const item = row && S.state.catalog.find(c => c.name === row.dataset.item);
      if (item) openItemDialog(item);
    };
    $('[data-c-list]').addEventListener('click', e => open(e.target.closest('[data-item]')));
    $('[data-c-list]').addEventListener('keydown', e => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(e.target.closest('[data-item]')); }
    });
    $('[data-item-form]').addEventListener('submit', e => { e.preventDefault(); saveItem(); });
    $('[data-it-cancel]').addEventListener('click', () => $('[data-item-dialog]').close());
    $('[data-it-delete]').addEventListener('click', deleteItem);

    // publish
    $('[data-pub-msg]').addEventListener('input', () => { S.msgDirty = true; });
    $('[data-pub-commit]').addEventListener('click', e => doCommit(e.currentTarget));
    $('[data-pub-push]').addEventListener('click', e => doPush(e.currentTarget));
    $('[data-pub-discard-text]').addEventListener('input', e => {
      $('[data-pub-discard]').disabled = e.target.value.trim() !== 'discard';
    });
    $('[data-pub-discard]').addEventListener('click', doDiscard);
  }

  async function start() {
    const note = $('[data-offline]');
    let res;
    try { res = await fetch(new URL('../../api/state', location.href).href); } catch (e) { return; }
    if (!(res.headers.get('content-type') || '').includes('json')) return;   // no server: stay quiet
    const body = await res.json();
    if (!res.ok) { note.textContent = body.error || 'The command center could not read the ledger.'; note.classList.add('is-error'); return; }

    S = { state: body, payState: body, payMonth: body.month, pay: {}, rc: { lines: [] }, cur: null,
      results: [], active: 0, tab: 'dashboard', diff: null, msgDirty: false, editing: null };
    note.hidden = true;
    $('#app').hidden = false;
    $('[data-info-btn]').hidden = false;
    wire();
    renderAll();
    let tab = 'dashboard';
    try { tab = localStorage.getItem(TAB_KEY) || tab; } catch (e) { /* ignore */ }
    const hash = location.hash.slice(1);         // /tools/admin/#receipt opens that tab
    setTab(TABS.includes(hash) ? hash : tab, false);
  }

  function init() {
    if (typeof document === 'undefined') return;
    $ = (sel, root = document) => root.querySelector(sel);
    $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
    start().catch(e => console.error(e));
  }

  return { init, normalize, parseMoney, money, plainMoney, monthLabel, addMonths,
    lineCents, lineTotal, receiptTotals, searchCatalog, absorbDifference, reminderText };
})();
