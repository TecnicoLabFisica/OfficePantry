---
name: record-ledger-entry
description: Use when recording money in Office Pantry — someone paid their monthly contribution, something was bought for the pantry, or a past entry needs correcting. Covers the CSV format rules that silently corrupt the balance when broken.
---

# Recording money

Two files, append-only in spirit. Both live in `data/`.

## Someone paid

Append to `data/contributions.csv`:

```csv
2026-09-14,Ana,2026-09,5.00
```

`date,name,month,amount`. `month` is the month being paid for: the month of `date`,
or a later one when somebody pays in advance. A payment in parts is one row per part,
all with the same `month`.

A late payment (paid in December for November) keeps `month` as the month it is for:
`2026-12-02,Nicole,2026-11,5.00`. Up to 12 months back is fine, further is a typo to
`doctor.py`. It counts toward that month's dues and the pages tag it "Late".

## Something was bought

Append to `data/expenses.csv`:

```csv
2026-09-14,Coffee beans,coffee,8.50
```

`date,description,category,amount`. `category` must be a key in `data/config.json`
(`snacks`, `drinks`, `coffee`, `supplements`, `other`).

## The admin's own way: the command center

The admin normally records money with `python tools/admin.py`, a local page. It
appends rows, applies IVA, takes names from `data/catalog.json`, and has Commit and Push
buttons. When you record entries by hand, follow the same conventions:

- **Expense descriptions are canonical catalog names** from `data/catalog.json`. For a
  new item, add it to the catalog first (`name`, `category`, `iva`, `aliases`). For a
  variant spelling in an old row, add an alias on the catalog item and never touch the
  row.
- **The amount is the line total**: qty × unit price, plus `taxRate`% from config when
  IVA applies, rounded to cents. One row per receipt line.

## The rules that matter

1. **First names only.** The repository is public.
2. **Quote any description with a comma**: `"Water, snacks"`. Unquoted, the row gains a
   field, `amount` reads as `"drinks"`, `toCents` returns `0`, and the expense vanishes
   from the page with no error at all.
3. **Amounts are plain numbers.** `5.00` — never `$5.00`, never `5,00`, never `5.005`.
4. **Dates are `YYYY-MM-DD`.** Sorting and month bucketing are string operations.
5. **Append. Never edit or delete a past row, never write a negative amount.** To
   correct a mistake, add a row of the opposite kind (or an extra row of the same kind
   when an amount was too low):
   - expense overstated or duplicated: a contribution `Correction` for the excess, with
     `month` the month of its date, e.g. `2026-12-02,Correction,2026-12,0.50`;
   - expense understated or missed: an extra expense `Correction: <what> <date>`, with a
     valid category;
   - contribution overstated or duplicated: an expense `Correction: <name> <month>
     overpaid`, category `other`.

   `Correction` is not a member, so nobody owes it and it is not counted as a person.
   The commit history of `data/` is the audit trail the site advertises on `budget.html`.

## Then

```bash
python tools/doctor.py
```

Exit 0 means the ledger is publishable. Fix anything it reports before committing.
Commit the CSV change on its own, with a message naming what was recorded, so the
history reads as a ledger. The live page updates within a minute.
