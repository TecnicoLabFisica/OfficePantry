# Office Pantry

A shared office snack fund: a static GitHub Pages site over two CSV files.
No server, no database, no build step, no framework, no dependencies at runtime.
`assets/pantry.js` fetches the CSVs and derives every number on each page load.

## Commands

```bash
conda activate office-pantry     # or: micromamba activate office-pantry
pytest -q                        # runs assets/pantry.js in quickjs
ruff check .
python tools/doctor.py           # validates the ledger, says who still owes
python tools/doctor.py --month 2026-08   # ask about a month that has passed
python -m http.server 8000       # then open http://localhost:8000
python tools/admin.py            # local command center: record money, commit, push
tools/launch_admin.sh            # same, from a desktop icon (see README, "Desktop icon")
```

`file://` does not work. The pages fetch the CSVs, which needs a real HTTP server.

## How a page works

`assets/pantry.js` is one IIFE assigning `const Pantry`, exposing a single `init*` per
page. Each HTML file ends with its own call (`budget.html`: `<script>Pantry.initBudget()</script>`) and marks its
slots with data attributes (`[data-balance]`, `[data-history]`, `[data-repo-link]`)
that the init function fills. Adding a page means adding an `init*` and its attributes,
not a router.

## Invariants

These are load-bearing. Breaking one is a bug even when nothing fails.

- **The balance is never stored.** It is `sum(contributions) − sum(expenses)`,
  recomputed on every load. Never add a cached or written-down total.
- **Money is integer cents** from `toCents()` to `money()`. Never sum float dollars.
- **Corrections are new rows.** Never edit or delete a past ledger row — the commit
  history of `data/` is the audit trail, and `budget.html` links to it as a promise.
  Never a negative amount: a mistake is offset by a row of the **opposite kind**, or
  topped up by an extra row of the same kind. An overstated or duplicated expense gets
  a contribution named `Correction` for the excess (`2026-12-02,Correction,2026-12,0.50`,
  `month` = the month of its date); an understated expense gets an extra expense
  `Correction: <what> <date>`; an overstated contribution gets an expense
  `Correction: <name> <month> overpaid`, category `other`. `Correction` is not a member:
  never owed, never counted as a person, and `Correction:` expenses are not products.
- **A late payment is fine.** `month` may be earlier than the date's month, up to 12
  months back; further than that `doctor.py` calls it a typo. It counts toward the month
  it was paid for, and the pages tag it "Late".
- **First names only** in `data/contributions.csv`. The repository is public.
- **Dates are `YYYY-MM-DD`; amounts are plain numbers** (`5.00`, not `$5.00` or `5,00`).
- **Quote any description containing a comma**: `"Water, snacks"`. An unquoted comma
  shifts the columns, `amount` parses to `0`, and the expense silently disappears from
  the page with no error. This is the failure mode `tools/doctor.py` exists to catch.

## Rules

- After changing anything under `data/`, run `python tools/doctor.py`. A `PostToolUse`
  hook does this automatically, but check the output.
- Do not add dependencies, a build step, a framework, or a backend. Costing nothing to
  host and needing no maintenance is the constraint the whole design was rebuilt
  around — see the revision note at the top of `Plan-Office-Pantry.md`. The one
  exception is `tools/admin.py`: a standard-library server that only runs on the
  admin's machine and is never deployed. The published site stays fully static.
- Tests must not assert against the live ledger or the real calendar. Use the frozen
  fixture in `tests/conftest.py` and pass `now=` to `run_page`. Asserting `"$9.15"` or
  a row count against `data/` means the first real contribution breaks the suite.
- `data/config.json` holds anything deployment-specific (form URLs, `repoUrl`,
  categories, currency) and `members`, the roster of who chips in each month.
  Do not hardcode those in the HTML or the JS.
- **Each member is `{"name", "from", "to"}`**, months as `YYYY-MM`. `to` is the last
  month they pay for (inclusive), or `"active"` while they still pay. `doctor.py` only
  expects a contribution in months inside that range, so a new member never owes for
  months before they joined. `"oneTime": true` marks somebody who gave once and is
  never counted as owing. When someone leaves, set `to`; never delete their entry.
- **Somebody has paid when their rows for the month add up to
  `monthlyContribution`**, not when a row exists. Payments arrive in parts, so two
  rows for one person in one month are correct and `doctor.py` reports the
  remainder. The roster never reaches a page — the repository is public.
- **Expense descriptions come from `data/catalog.json`**
  (`{"name", "category", "iva", "aliases"}`). A variant spelling in a past row gets an
  alias on the catalog item; it is never fixed by editing the row. Matching uses
  `doctor.normalize_name` (accents, case, whitespace), mirrored by
  `Pantry.normalizeName` and `Admin.normalize`. Keep the three in step.
- **IVA is `taxName`/`taxRate` in config**, never hardcoded. An expense amount is the
  line total: qty × unit price, plus the tax when it applies, rounded to cents.
- **`tools/admin.py` is local only.** It uses only the standard library, binds to
  127.0.0.1, guards writes with `X-Pantry: 1` plus JSON plus a Host check, only appends
  to the CSVs, and refuses to commit when doctor fails or a past row changed. Dues and
  the roster reach `tools/admin/` only through its API, never through a static file.
  `POST /api/shutdown` (same guards, waits for any write in progress) stops it; the
  page's Exit button calls it.

## Layout

```
index.html budget.html suggestions.html   the public pages, plus year.html (year in review)
assets/pantry.js                          CSV parsing, money maths, rendering
assets/style.css                          mobile-first styling
data/*.csv                                the ledger; data/config.json the settings
data/catalog.json                         items usually bought (names, IVA default, aliases)
tools/doctor.py                           ledger validator; analyse() for the admin server
tools/admin.py, tools/admin/              local command center (server + page)
tools/make_qr.py                          QR sticker generator
tests/conftest.py                         the frozen fixture ledger
.github/workflows/ci.yml                  ruff + pytest + doctor on every push
Plan-Office-Pantry.md                     design document and its rationale
Status-Office-Pantry.md                   open setup tasks that are the admin's to do
```

## Skills

`pantry-doctor` for diagnosing a live problem, `record-ledger-entry` for adding money
correctly. The `ledger-auditor` agent reviews a `data/` diff before it is committed.

## Model roles

Model roles: the main Opus session reviews, analyzes, plans, orchestrates and reasons. Building, coding, fixing
and implementing go to subagents dispatched with `model: "sonnet"`. Give each one a self-contained brief: the goal,
the files involved, the invariants above that apply, and how to verify the work (which tests to run). Review its diff
before accepting it. Small edits (a typo, a one-line fix, a docs or config tweak) Opus makes directly, because
briefing an agent would cost more than the edit. The read-only reviewers above stay on Opus.
