---
tags: [office-pantry, status]
date: 2026-12-01
status: live
---

# 🥨 Office Pantry: Status

The site is live on GitHub Pages and in daily use. Full design: [[Plan-Office-Pantry]]

---

## Where things stand (2026-12-01)

- **Ledger:** clean. The balance is about $20, and 9 people pay $5 a month. Spending
  was $38.00 → $44.13 → $50.61 (Sep–Nov), so the fund roughly breaks even and lasts
  about 2 weeks.
- **Setup:** done. The repository is public, Pages is on, the form and its sheet are
  linked, the QR is printed, and the site has been tested on a phone.
- **Checks:** CI runs ruff, pytest and doctor on every push.

## Session log: 2026-12-01 (branch `command-center`)

> [!done] Local command center and public-page improvements
> - **`tools/admin.py` + `tools/admin/`:** a local, standard-library-only page.
>   - It records payments (this month or in advance, partials) and enters receipts from
>     the catalog with per-item IVA and a bill-total check.
>   - It edits the catalog, then commits and pushes.
>   - It shows dues and a copy-ready reminder.
> - **`data/catalog.json`:** the canonical item names, with aliases for old spellings.
>   `taxName`/`taxRate` are now in config.
> - **`budget.html`:** runway ("lasts about N weeks"), most bought, and transactions
>   grouped by month.
> - **`index.html`:** the monthly amount comes from config, plus a restock note when the
>   runway is short.
> - **`year.html`:** the year in review.
> - **`suggestions.html`:** suggestions grouped with ×N counts and a "Bought ✓" tag.
> - **`doctor.py`:** `analyse()` for the admin server, catalog validation, and a warning
>   when a CSV doesn't end with a newline.

## Your tasks

> [!todo]
> - [ ] **Review the IVA defaults** in the command center's Catalog tab. All 24 items
>       start with IVA on.
> - [ ] **Cold read.** Hand the phone to someone who has never seen the site and see if
>       they can make a suggestion in under a minute, unassisted.
> - [x] **Late payments:** decided 2026-12-01. They are allowed up to 12 months back
>       and tagged "Late" on the money page.
> - [x] **Corrections:** decided 2026-12-01. No negative amounts. An overstated expense
>       is offset by a contribution named `Correction`, and a missing amount by an
>       expense whose description starts with `Correction:`.

## Two rules worth remembering

> [!info]
> - **Correct mistakes by adding a row, never by editing a past one.** Git history is
>   the audit trail, and that only holds if past rows stay put.
> - **First names only** in the CSVs. The repository is public.
