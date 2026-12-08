# 🥨 Office Pantry

A shared office snack fund, run from a static web page and two CSV files.

Everyone chips in $5 a month. A QR sticker on the wall opens a page showing
exactly how much is left, where it went, and a form for suggesting what to buy
next.

**Live site:** https://tecnicolabfisica.github.io/OfficePantry/

---

## How it works

There is no server, no database and no login.

```
  QR sticker
      │
      ▼
  index.html ───────────► Google Form   (suggest something — no login)
  balance + buttons               │
      │                           ▼
      │                    Google Sheet ──published CSV──┐
      ├──► suggestions.html ◄──────────────────────────  ┘
      │
      └──► budget.html
                │
                ▼
      data/contributions.csv
      data/expenses.csv     (edited by the admin; git history is the audit trail)
```

Reading is public and static. The only thing coworkers write is a suggestion,
and that goes to a Google Form. Money is recorded by the admin as rows in CSV.

**The balance is never stored.** It is added up from the transactions on every
page load:

```
balance = sum(contributions) − sum(expenses)
```

Because the sum covers every month at once, a new month needs no action and
money cannot be double-counted at a month boundary.

---

## Admin: recording money

**The easy way: the command center.**

```bash
python tools/admin.py          # opens http://127.0.0.1:8765/tools/admin/
```

**Desktop icon.** `tools/launch_admin.sh` does the same without a terminal: it finds
micromamba and the `office-pantry` environment itself, opens the page again if the command
center is already running, and shows a dialog if it fails to start (log in
`~/.cache/office-pantry/launch.log`). The server stays up in the background until you click
Exit on the page (`pkill -f tools/admin.py` is the fallback). To get an icon on Linux, save this as
`~/.local/share/applications/office-pantry-admin.desktop` (and a copy on the Desktop),
with the paths pointing at your clone, then `chmod +x` both:

```ini
[Desktop Entry]
Type=Application
Name=Office Pantry Admin
Comment=Record money, commit and push the snack fund ledger
Exec="/path/to/OfficePantry/tools/launch_admin.sh"
Icon=/path/to/OfficePantry/tools/admin/icon.svg
Terminal=false
Categories=Office;
```

It's a local page in the same style as the site, and it never goes live. It has five
tabs:

- **Home** shows the balance, how many weeks it lasts, the ledger check, who has paid
  this month, and a *Copy reminder* message for whoever hasn't.
- **Payments** lets you tap the people who paid, for this month or in advance. The
  amount defaults to what each person still owes, and partial payments are fine.
- **Receipt** is for the items on a bill. Pick each one from the catalog, type the qty
  and the price as printed, and toggle IVA (it remembers each item's usual setting). It
  checks the total against the bill.
- **Catalog** holds the items you usually buy (`data/catalog.json`), so every receipt
  uses the same names.
- **Publish** shows the ledger check and the diff. It suggests a commit message, then
  has **Commit** and **Push** buttons.

The page only ever appends rows, quotes commas for you, and runs `doctor.py` after
every save. It also refuses to commit a ledger that has errors or edited past rows. The
server listens on 127.0.0.1 only, and other websites cannot write through it. The
**Exit** button at the top stops the server (it asks first if changes are not yet
published).

**By hand.** Both files live in `data/`. Edit them on github.com (pencil icon) or locally.

**Someone paid their $5** — add a line to `data/contributions.csv`:

```csv
date,name,month,amount
2026-09-14,Ana,2026-09,5.00
```

**You bought something** — add a line to `data/expenses.csv`:

```csv
date,description,category,amount
2026-09-14,Coffee beans,coffee,8.50
```

Rules that matter:

- **First names only.** This repository is public.
- Dates are `YYYY-MM-DD`; amounts are plain numbers, no `$`.
- Categories: `snacks`, `drinks`, `coffee`, `supplements`, `other`
  (edit the list in `data/config.json`).
- Wrap any description containing a comma in quotes: `"Water, snacks"`.
- Never delete or edit a past row to correct a mistake, and never use a negative
  amount — add a row of the opposite kind. Too much recorded as an expense: a
  contribution named `Correction` for the excess (`2026-12-02,Correction,2026-12,0.50`).
  Too little: another expense starting `Correction:` (`Correction: Agua 2026-11-30`).
  A contribution recorded twice: an expense `Correction: Ana 2026-11 overpaid`,
  category `other`. The commit history is what makes the ledger trustworthy.
- A late payment is fine: `month` can be up to 12 months before the date, and the
  page tags it "Late". Further back is reported as a typo.

Then check it:

```bash
python tools/doctor.py
```

A row like `2026-09-14,Water, snacks,drinks,9.00` — a comma that should have been
quoted — does not break the page. It shifts the columns, the amount reads as zero,
and the expense quietly disappears from the balance. `doctor.py` is what notices,
and it runs on every push, so a bad edit made on github.com fails the checks rather
than the ledger.

The page updates within a minute of the commit.

---

## Setup

### 1. Publish the site

The repository must be **public** — GitHub Pages only publishes from private
repositories on a paid plan.

Settings → Pages → Source: *Deploy from a branch* → `main` / `/ (root)`.

### 2. Connect the suggestion form

`Prompt-Office-Pantry-Form.md` holds a prompt that has Gemini write an Apps Script
doing steps 1-3 in one run, with the exact strings `assets/pantry.js` matches on. By
hand:

1. Create a Google Form with fields **Product** and **Category**.
2. Responses → *Get email notifications for new responses*, so you hear about
   suggestions without checking.
3. Copy the form's embed URL (Send → `<>`).
4. Open the linked response sheet → File → Share → **Publish to web** →
   the response sheet → **CSV** → copy the URL.
5. Put both into `data/config.json`:

```json
"suggestionFormUrl": "https://docs.google.com/forms/d/e/.../viewform?embedded=true",
"suggestionSheetCsvUrl": "https://docs.google.com/spreadsheets/d/e/.../pub?gid=0&single=true&output=csv"
```

If the live list ever stops loading, the form keeps working — the page falls
back to a message rather than breaking.

### 3. Print the QR sticker

```bash
python tools/make_qr.py --url https://tecnicolabfisica.github.io/OfficePantry/
```

Writes `qr/office-pantry-qr.png`, an SVG, and `qr/print.html` — a print-ready
sheet with a caption. The QR contains only the URL, so the sticker survives any
change to the site.

---

## Development

```bash
conda env create -f environment.yaml
conda activate office-pantry

python -m http.server 8000     # then open http://localhost:8000
pytest                          # checks the money maths in assets/pantry.js
ruff check .
python tools/doctor.py          # validates the ledger
```

Opening the files directly with `file://` will not work — the pages fetch the
CSVs, which needs a real HTTP server.

`pytest` runs `assets/pantry.js` inside a JavaScript engine — the code that
actually ships, not a Python reimplementation of it — and checks the arithmetic
against a fixed ledger in `tests/conftest.py`, including that repeated small
amounts do not drift the way float dollars would. The real ledger in `data/` is
checked for consistency rather than for a particular total, so adding a real
contribution never breaks the suite.

---

## Layout

```
index.html              Balance and the three buttons
budget.html             Balance, runway, categories, most bought, transactions by month
year.html               Year in review (?y=2026)
suggestions.html        Embedded form + current suggestions, grouped with counts
data/catalog.json       The items usually bought: name, category, IVA default, aliases
tools/admin.py          Local command center (server); tools/admin/ is its page
assets/pantry.js        CSV parsing, money maths, rendering
assets/style.css        Mobile-first styling
data/contributions.csv  Who paid in
data/expenses.csv       What was bought
data/config.json        Form URLs, categories, monthly amount
tools/make_qr.py        QR sticker generator
tools/doctor.py         Ledger validator
tests/test_ledger.py    Money maths tests
tests/test_render.py    Page rendering tests
tests/conftest.py       The fixed ledger the tests assert against
Plan-Office-Pantry.md   Full design document
CLAUDE.md               Working notes for Claude Code
```
