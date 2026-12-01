/* The "how this tab works" slides for the command center's info sheet.
 *
 * Pure: strings in, strings out, no DOM -- admin.js renders the result and the
 * tests run this file in quickjs. Every number comes from the state the page
 * already holds, so the examples are the admin's own figures. Every
 * interpolated value goes through h.esc; the wording around it is fixed. */

const AdminInfo = (() => {
  'use strict';

  const TABS = {
    dashboard: 'Home', payments: 'Payments', receipt: 'Receipt', catalog: 'Catalog', publish: 'Publish',
  };
  const TITLES = ['How to use', 'What you see', "How it's computed"];

  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
  const list = items => `<ul>${items.map(i => `<li>${i}</li>`).join('')}</ul>`;

  function slides(tab, state, h) {
    if (!Object.prototype.hasOwnProperty.call(TABS, tab)) return [];
    const s = state || {};
    const cfg = s.config || {}, a = s.analysis || {}, git = s.git || {};
    const e = h.esc, $m = h.money;
    const monthText = month => (h.monthLabel ? h.monthLabel(month) : String(month || ''));
    const cuota = cfg.monthlyContributionCents || 0;
    const fund = e(cfg.fundName || 'Office Pantry');
    const taxName = e(cfg.taxName || 'Tax');
    const rate = Number(cfg.taxRate) || 0;
    const rateText = e(String(rate));
    const members = a.members || [];
    const errors = (a.errors || []).length, warnings = (a.warnings || []).length;
    const ledgerNow = errors ? `${plural(errors, 'error')}, so it says <strong>do not publish</strong>`
      : warnings ? `${plural(warnings, 'warning')}, but the ledger is valid`
        : 'clean';
    const build = (...parts) => parts.map((html, i) => ({ title: TITLES[i], html }));

    if (tab === 'dashboard') {
      const owing = members.filter(m => m.remainingCents > 0);
      const partial = members.filter(m => m.remainingCents > 0 && m.paidCents > 0);
      const paidCount = members.length - owing.length;
      const r = s.runway || {};
      const bal = a.balanceCents || 0;
      const dirty = (git.dirtyFiles || []).length;

      let runwayLine;
      if (r.weeks === null || r.weeks === undefined || !r.avgMonthlyCents) {
        runwayLine = 'Runway: the average spend of the last up-to-3 complete months, then '
          + 'weeks = ⌊balance × 52 ÷ (average × 12)⌋. There is not enough spending history yet to show one.';
      } else {
        const exact = Math.max(0, Math.floor(bal * 52 * 100 / (r.avgMonthlyCents * 12))) / 100;
        runwayLine = `Runway: average spend of the last up-to-3 complete months, then weeks = `
          + `⌊balance × 52 ÷ (average × 12)⌋. Right now: ${e($m(bal))} × 52 ÷ (${e($m(r.avgMonthlyCents))} × 12) `
          + `= ${e(exact.toFixed(2))} → <strong>${e(plural(r.weeks, 'week'))}</strong>.`;
      }

      return build(
        list([
          'Glance at the balance, the ledger check and who still owes, with no tapping.',
          `<strong>Copy reminder</strong> puts a message on your clipboard, ready to paste in the chat: `
            + `“${fund} – ${e(monthText(s.month))}: still missing …” with each name and what they owe `
            + '(or “everyone has paid”).',
          'The bar at the top counts what is not published yet: files changed but not committed, '
            + 'commits not pushed, and whether the ledger has errors. Tap it to jump to <strong>Publish</strong>.',
          dirty || git.ahead ? `Right now: ${e(plural(dirty, 'file'))} changed, ${e(plural(git.ahead || 0, 'commit'))} not pushed.`
            : 'Right now there is nothing waiting to be published.',
        ]),
        list([
          `<strong>Available</strong>: what is left in the fund, ${e($m(bal))} right now.`,
          r.weeks === null || r.weeks === undefined || !r.avgMonthlyCents
            ? '“Lasts about N weeks at $X a month” shows once there is enough spending history.'
            : `“Lasts about ${e(plural(r.weeks, 'week'))} at ${e($m(r.avgMonthlyCents))} a month”.`,
          `<strong>Ledger check</strong>: ${ledgerNow}. Red errors and orange warnings are listed underneath.`,
          `Member chips for ${e(monthText(s.month))}: green ✓ paid, orange partial (“${e($m(Math.floor(cuota / 2)))} of ${e($m(cuota))}”), `
            + `red owes the rest. ${e(String(paidCount))} of ${e(String(members.length))} paid, ${e(String(partial.length))} partial.`,
          '<strong>Recent</strong>: the 5 newest ledger rows, money in with + and money out with −.',
        ]),
        list([
          'Balance = every contribution added up − every expense added up, re-added from the two CSV files '
            + 'on every load. It is never stored anywhere.',
          runwayLine,
          `Somebody has paid when their rows for the month add up to ${e($m(cuota))}. A row existing is not enough, `
            + 'and payments in parts are fine.',
          'An advance payment counts toward the month it is for, not the date it arrived.',
        ]),
      );
    }

    if (tab === 'payments') {
      return build(
        list([
          'Pick <strong>Paid for</strong>: this month, a month in advance, or an earlier month (late).',
          'Set <strong>Date received</strong>, the day the money actually arrived.',
          'Tap people to select them. <strong>Select everyone owing</strong> ticks everybody with something left to pay.',
          'Edit an amount for a partial payment, then <strong>Record</strong>.',
          'Nothing is public until you Publish: Commit, then Push.',
        ]),
        list([
          `Each active member's status for that month: <strong>Paid ✓</strong>, “${e($m(Math.floor(cuota / 2)))} of ${e($m(cuota))} — `
            + `${e($m(cuota - Math.floor(cuota / 2)))} to go”, or <strong>Owes</strong> the full ${e($m(cuota))}.`,
          'Only people on the roster for that month appear. Someone who joined later does not owe for earlier months, '
            + 'and someone who left stops owing after their last month.',
          'Selected people get an amount box on the right.',
          'The record button shows the number of payments and their total.',
        ]),
        list([
          `The amount starts as what is <em>remaining</em>: ${e($m(cuota))} minus whatever that person already paid for the month.`,
          'Each selected person becomes one new CSV row: date, first name, month, amount.',
          'A month later than the date is saved as <strong>in advance</strong>; an earlier one (up to a year back) as <strong>late</strong>.',
          'Paying more than what remains is saved, with a warning, so you can add a correcting row if it was a typo.',
          'Rows are only appended, never edited. Nothing goes live until Publish → Commit → Push.',
        ]),
      );
    }

    if (tab === 'receipt') {
      const unit = 33, qty = 3;
      const example = rate
        ? `${qty} × ${e($m(unit))} + ${rateText}% = ${e($m(Math.round(qty * unit * (100 + rate) / 100)))}`
        : `${qty} × ${e($m(unit))} = ${e($m(qty * unit))}`;
      return build(
        list([
          'Search the catalog by name or alias (accents do not matter), pick the item, set the quantity.',
          'Type the <strong>unit price exactly as printed</strong> on the bill: 1.25 or 1,25 both work.',
          `The <strong>+ ${taxName} ${rateText}%</strong> switch starts at that item's default. `
            + `<strong>All + ${taxName}</strong> flips every line at once.`,
          'Not in the list? <strong>+ New item</strong> adds it to the catalog and to the receipt.',
          'Type the bill total to check it. If it is a few cents off, <strong>Absorb difference</strong> fixes it.',
        ]),
        list([
          'Each line shows quantity × price and its line total.',
          `Below the lines: <strong>Subtotal</strong>, <strong>${taxName} (${rateText}%)</strong> and <strong>Total</strong>.`,
          'Under the bill box: <strong>✓ Matches the bill</strong>, or “off by $0.01 — the bill is higher”.',
          'Save receipt shows the number of lines and the total it will write.',
        ]),
        list([
          `A line = round(qty × unit × (100 + ${rateText}) ÷ 100) when ${taxName} is on, otherwise qty × unit. `
            + `All in cents. Example: ${example}.`,
          `Total = the sum of the line totals. ${taxName} shown = total − subtotal.`,
          'Rounding happens per line, which is why a bill can differ by a cent from the sum of its lines.',
          '<strong>Absorb difference</strong> appears for a gap of 5¢ or less and adds it to the largest line, '
            + 'so the saved total is the printed one.',
          'Saving writes one row per line, with the catalog\'s exact name and category, so history groups under one name.',
        ]),
      );
    }

    if (tab === 'catalog') {
      const cat = s.catalog || [];
      const never = cat.filter(i => !i.timesBought).length;
      return build(
        list([
          'Search by name or alias.',
          'Tap an item to edit its name, category, whether it usually has '
            + `${taxName}, and its other spellings (aliases).`,
          '<strong>+ Add item</strong> creates one.',
          'Delete is refused while past expenses use the item. Rename it or edit its aliases instead.',
          'Renaming keeps the old name as an alias when old rows still use it.',
        ]),
        list([
          `Each row: emoji, name, a “no ${taxName}” tag if it usually has none, and any aliases. `
            + `${e(plural(cat.length, 'item'))} now, ${e(String(never))} never bought.`,
          '“last line $1.15 on 2026-11-30 · bought 4×” is the <strong>amount of the most recent matching row</strong> '
            + 'and its date. That is a line total (quantity and tax included), not the unit price.',
          '“bought N×” counts the matching rows in the ledger.',
        ]),
        list([
          'Usage is worked out from expenses.csv on every load, by matching each row\'s description against the '
            + 'item\'s name or aliases. Accents, capitals and extra spaces are ignored.',
          'Nothing derived is stored. Only name, category, tax default and aliases live in data/catalog.json.',
          'An alias lets an old spelling in past rows count as the same item, without editing those rows.',
          'Every spelling belongs to one item; a clash is refused.',
        ]),
      );
    }

    // publish
    const branch = git.branch ? e(git.branch) : null;
    const dirty = (git.dirtyFiles || []).length;
    const ahead = git.ahead;
    const aheadText = ahead === null || ahead === undefined ? 'this branch is not on GitHub yet'
      : `${plural(ahead, 'commit')} not pushed`;
    return build(
      list([
        'Read the <strong>Ledger check</strong> first. Errors block the commit.',
        'Review the diff: exactly the lines that will be added to data/.',
        'Edit the suggested message if you like, then <strong>Commit</strong>.',
        'Then <strong>Push</strong> to send it to GitHub.',
        '<strong>Discard</strong> throws away uncommitted changes: type “discard” to enable it.',
      ]),
      list([
        'Diff lines: <span class="info-add">green</span> added, '
          + '<span class="info-del">red</span> removed. New, untracked files are shown as all added.',
        'A red notice if an existing ledger row was changed or removed.',
        branch ? `Right now: branch “${branch}”, ${e(plural(dirty, 'file'))} changed, ${e(aheadText)}.`
          : `Right now: ${e(plural(dirty, 'file'))} changed.`,
        'An orange note when you are not on <code>main</code>.',
      ]),
      list([
        'The message is built from the rows you added: <code>paid(month): …</code> for contributions, '
          + '<code>bought(categories): …</code> for expenses.',
        'Commit is refused if the ledger check has errors, or if an existing ledger row was changed or removed '
          + '(the ledger is append-only). It commits only data/.',
        'Push sends the commits to GitHub. The live site redeploys from <code>main</code> within about a minute.',
        branch && git.branch !== 'main' ? `You are on “${branch}”, so pushing will not update the live site.`
          : 'Pushing a branch other than main does not update the live site, and the page warns you.',
        'Discard puts tracked files in data/ back to the last commit. Untracked files are kept.',
      ]),
    );
  }

  return { slides, TABS };
})();
