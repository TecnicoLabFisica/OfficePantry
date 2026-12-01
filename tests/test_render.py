"""Renders the pages the way a browser would, with fetch, the DOM and the clock
stubbed.

test_ledger.py checks the arithmetic; this checks that the arithmetic actually
reaches the page -- the balance, the monthly summary, the breakdown and the
history are all produced by initBudget(), not by the pure functions alone.

Two things are held still so the suite stays honest as the project moves: the
ledger (see conftest.py) and the calendar. initIndex() and initBudget() ask
currentMonthKey() what month it is, so a test that does not pin the date is
really asserting something about the day it happens to run.
"""

import json

import pytest
from conftest import EMPTY_MONTH, LEDGER_MONTH, ROOT

quickjs = pytest.importorskip("quickjs", reason="quickjs is needed to run pantry.js")

HARNESS = """
var SLOTS = {};
var MARKUP_HREF = 'the href already in the markup';
function El(){
  this.textContent = '';
  this.innerHTML = '';
  this.href = MARKUP_HREF;
  this.classList = {toggle:function(){}, add:function(){}, remove:function(){}};
}
var document = {querySelector: function(sel){
  var key = sel.replace(/[\\[\\]]/g, '');
  if (!SLOTS[key]) SLOTS[key] = new El();
  return SLOTS[key];
}};
var location = {search: ''};
var console = {error:function(){}, log:function(){}};
function fetch(url){
  var body = FILES[url];
  return Promise.resolve({
    ok: body !== undefined,
    status: body === undefined ? 404 : 200,
    text: function(){ return Promise.resolve(body); }
  });
}
// A stopped clock. pantry.js only ever asks a Date for the year and the month,
// so this is the whole surface -- installed before pantry.js so that
// currentMonthKey() sees the month the test chose.
var NOW = {year: 2026, month: 3};
function Date(){}
Date.prototype.getFullYear = function(){ return NOW.year; };
Date.prototype.getMonth = function(){ return NOW.month; };
"""


def run_page(init, files, now=LEDGER_MONTH, search=""):
    """Run one page's init function. `now` is a "YYYY-MM" the clock reports;
    `search` is the page's query string, e.g. "?y=2025"."""
    year, month = (int(part) for part in now.split("-"))
    ctx = quickjs.Context()
    ctx.eval(f"var FILES = {json.dumps(files)};")
    ctx.eval(HARNESS)
    ctx.eval(f"NOW.year = {year}; NOW.month = {month - 1};"
             f"location.search = {json.dumps(search)};")
    ctx.eval((ROOT / "assets/pantry.js").read_text())
    ctx.eval(f"Pantry.{init}();")
    for _ in range(500):                      # drain the promise queue
        if not ctx.execute_pending_job():
            break
    return ctx


def slot(ctx, name, prop="textContent"):
    name = json.dumps(name)
    return ctx.eval(f"(SLOTS[{name}] ? SLOTS[{name}].{prop} : '<<missing>>')")


@pytest.fixture(scope="module")
def budget(fixture_files):
    return run_page("initBudget", fixture_files)


def test_balance_reaches_the_page(budget):
    assert slot(budget, "data-balance") == "$12.15"


def test_month_summary_totals(budget):
    html = slot(budget, "data-month-summary", "innerHTML")
    assert "+$15.00" in html          # contributions in, 2026-04
    assert "-$4.35" in html           # spent, 2026-04
    assert "$10.65" in html           # net


def test_month_summary_is_zero_in_a_month_with_no_rows(fixture_files):
    """The page must survive the calendar moving past the last entry.

    The balance carries across every month, so it does not change; only the
    "this month" panel empties out.
    """
    ctx = run_page("initBudget", fixture_files, now=EMPTY_MONTH)
    html = slot(ctx, "data-month-summary", "innerHTML")
    assert "+$0.00" in html
    assert "-$0.00" in html
    assert slot(ctx, "data-balance") == "$12.15"


def test_breakdown_labels_and_amounts(budget):
    html = slot(budget, "data-breakdown", "innerHTML")
    assert "☕ Coffee" in html         # the largest category, so it sorts first
    assert "$8.50" in html
    assert "$0.10" in html


def test_history_lists_every_transaction(budget):
    html = slot(budget, "data-history", "innerHTML")
    assert "Mixed nuts" in html
    assert "Cleo paid in" in html
    assert html.count('class="row"') == 9       # 5 contributions + 4 expenses


def test_history_is_newest_first(budget):
    html = slot(budget, "data-history", "innerHTML")
    assert html.index("Bag clips") < html.index("Coffee beans")


def test_quoted_comma_survives_to_the_page(budget):
    """An unquoted comma here would silently drop the row instead."""
    html = slot(budget, "data-history", "innerHTML")
    assert "Water, snacks" in html
    assert "$3.25" in html


def test_index_page_renders_balance(fixture_files):
    ctx = run_page("initIndex", fixture_files)
    assert slot(ctx, "data-balance") == "$12.15"


def test_missing_ledger_degrades_without_crashing(config_json):
    ctx = run_page("initBudget", {"data/config.json": config_json})
    assert slot(ctx, "data-balance") == "—"
    assert "Could not load" in slot(ctx, "data-history", "innerHTML")


def test_suggestions_page_without_a_form_url_explains_itself(config_json):
    """Blanks the URL rather than trusting data/config.json to be empty --
    linking the real form is a data change, not a reason for a test to fail."""
    cfg = json.loads(config_json)
    cfg["suggestionFormUrl"] = ""
    ctx = run_page("initSuggestions", {"data/config.json": json.dumps(cfg)})
    assert "not been linked yet" in slot(ctx, "data-form", "innerHTML")


def test_suggestions_page_embeds_a_configured_form(config_json):
    cfg = json.loads(config_json)
    cfg["suggestionFormUrl"] = "https://docs.google.com/forms/d/e/ABC/viewform?embedded=true"
    ctx = run_page("initSuggestions", {"data/config.json": json.dumps(cfg)})
    html = slot(ctx, "data-form", "innerHTML")
    assert "<iframe" in html
    assert "docs.google.com/forms/d/e/ABC" in html


def test_edit_history_link_follows_the_configured_repository(budget, config_json):
    """The transparency link must not stay pinned to whatever repo it was
    written for -- if the project moves, a 404 breaks the audit trail."""
    expected = json.loads(config_json)["repoUrl"] + "/commits/main/data"
    assert slot(budget, "data-repo-link", "href") == expected


def test_edit_history_link_falls_back_when_repo_url_is_unset(config_json):
    cfg = json.loads(config_json)
    cfg.pop("repoUrl")
    ctx = run_page("initBudget", {"data/config.json": json.dumps(cfg)})
    assert slot(ctx, "data-repo-link", "href") == "the href already in the markup"


@pytest.fixture(scope="module")
def paid_ahead(fixture_files):
    """The fixture plus Cleo paying in April for May."""
    files = dict(fixture_files)
    files["data/contributions.csv"] += "2026-04-20,Cleo,2026-05,5.00\n"
    return files


def test_an_advance_payment_is_tagged_in_the_history(paid_ahead):
    ctx = run_page("initBudget", paid_ahead)
    html = slot(ctx, "data-history", "innerHTML")
    assert html.count("In advance") == 1
    assert "for May 2026" in html
    assert slot(ctx, "data-balance") == "$17.15"


def test_money_paid_ahead_is_noted_but_kept_out_of_the_month(paid_ahead):
    html = slot(run_page("initBudget", paid_ahead), "data-month-summary",
                "innerHTML")
    assert "Paid ahead" in html and "$5.00" in html
    assert "+$15.00" in html          # April's contributions, unchanged


def test_nothing_is_ahead_once_its_month_comes(paid_ahead):
    html = slot(run_page("initBudget", paid_ahead, now="2026-05"),
                "data-month-summary", "innerHTML")
    assert "Paid ahead" not in html
    assert "+$5.00" in html


def test_no_advance_note_without_advance_payments(budget):
    assert "Paid ahead" not in slot(budget, "data-month-summary", "innerHTML")


# ---------- helpers for scenarios built on top of the frozen fixture ----------

def with_rows(files, contributions="", expenses=""):
    """The fixture plus extra CSV rows (never edits the fixture itself)."""
    files = dict(files)
    files["data/contributions.csv"] += contributions
    files["data/expenses.csv"] += expenses
    return files


def with_march_spend(files, amount):
    """Adds one March expense, moving both the balance and the average pace."""
    return with_rows(files, expenses=f"2026-03-11,Big buy,other,{amount}\n")


# ---------- footnote amount ----------

def test_footnote_amount_comes_from_the_config(fixture_files, config_json):
    cfg = json.loads(config_json)
    cfg["monthlyContribution"] = 7.5
    files = dict(fixture_files, **{"data/config.json": json.dumps(cfg)})
    assert slot(run_page("initIndex", files), "data-monthly") == "$7.50"


def test_footnote_amount_defaults_to_the_markup_when_config_has_none(fixture_files, config_json):
    cfg = json.loads(config_json)
    cfg.pop("monthlyContribution")
    files = dict(fixture_files, **{"data/config.json": json.dumps(cfg)})
    assert slot(run_page("initIndex", files), "data-monthly") == ""


def test_the_footnote_markup_has_no_hardcoded_amount():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "<span data-monthly>…</span>" in html


# ---------- runway ----------

@pytest.mark.parametrize("amount,now,expected", [
    (None, "2026-04", "about 6 weeks"),       # March only: 850c, balance 1215c
    (None, "2026-05", "about 8 weeks"),       # March+April: 1285c over 2 months
    ("5.00", "2026-04", "about 2 weeks"),     # 715c / 1350c
    ("6.00", "2026-04", "about a week"),      # 615c / 1450c
    ("9.00", "2026-04", "less than a week"),  # 315c / 1750c
    ("13.00", "2026-04", "The fund is empty"),
])
def test_runway_text(fixture_files, amount, now, expected):
    files = with_march_spend(fixture_files, amount) if amount else fixture_files
    text = slot(run_page("initBudget", files, now=now), "data-runway")
    assert expected in text
    if expected != "The fund is empty":
        assert text.startswith("At the recent pace this lasts")


def test_no_runway_without_a_complete_month(fixture_files):
    """The fixture's first expense month is March; in March itself nothing
    complete precedes it."""
    ctx = run_page("initBudget", fixture_files, now="2026-03")
    assert slot(ctx, "data-runway") == ""


def test_no_runway_when_the_recent_months_cost_nothing(fixture_files):
    ctx = run_page("initBudget", fixture_files, now=EMPTY_MONTH)
    assert slot(ctx, "data-runway") == ""


@pytest.mark.parametrize("amount,restock", [
    (None, False),        # 6 weeks
    ("5.00", False),      # 2 weeks is not yet low
    ("6.00", True),       # 1 week
    ("9.00", True),       # less than a week
    ("13.00", True),      # empty fund
])
def test_restock_note_threshold(fixture_files, amount, restock):
    files = with_march_spend(fixture_files, amount) if amount else fixture_files
    text = slot(run_page("initIndex", files, now="2026-04"), "data-restock")
    assert (text == "Time to restock the fund") is restock
    if not restock:
        assert text == ""


def test_no_restock_note_without_history(fixture_files):
    ctx = run_page("initIndex", fixture_files, now=EMPTY_MONTH)
    assert slot(ctx, "data-restock") == ""


# ---------- month groups ----------

def test_history_has_one_group_per_month_newest_first(budget):
    html = slot(budget, "data-history", "innerHTML")
    assert html.count('<details class="month-group"') == 2
    assert html.index("April 2026") < html.index("March 2026")


def test_only_the_current_month_starts_open(budget):
    html = slot(budget, "data-history", "innerHTML")
    assert html.count("month-group\" open") == 1
    assert html.index("month-group\" open") < html.index("March 2026")


def test_newest_month_opens_when_the_current_one_has_no_rows(fixture_files):
    ctx = run_page("initBudget", fixture_files, now=EMPTY_MONTH)
    html = slot(ctx, "data-history", "innerHTML")
    assert html.count("month-group\" open") == 1
    assert html.index("month-group\" open") < html.index("April 2026")


def test_a_past_month_can_be_the_open_one(fixture_files):
    html = slot(run_page("initBudget", fixture_files, now="2026-03"),
                "data-history", "innerHTML")
    assert html.count("month-group\" open") == 1
    assert html.index("month-group\" open") > html.index("April 2026")


def month_summaries(html):
    """The summary of each group, newest first (the text before its first row)."""
    return [part.split('<div class="row"')[0] for part in html.split("<details")[1:]]


def test_month_summaries_show_in_out_and_net(budget):
    april, march = month_summaries(slot(budget, "data-history", "innerHTML"))
    assert "April 2026" in april
    assert "+$15.00" in april and "-$4.35" in april and "$10.65 net" in april
    assert "March 2026" in march
    assert "+$10.00" in march and "-$8.50" in march and "$1.50 net" in march


def test_a_month_net_can_be_negative(fixture_files):
    files = with_rows(fixture_files, expenses="2026-05-02,Big buy,other,2.00\n")
    html = slot(run_page("initBudget", files, now="2026-05"), "data-history", "innerHTML")
    assert "-$2.00 net" in html


# ---------- most bought ----------

def test_most_bought_orders_by_count_then_spend(budget):
    html = slot(budget, "data-most-bought", "innerHTML")
    assert html.count('class="row"') == 4
    order = ["Coffee beans", "Water, snacks", "Mixed Nuts Deluxe", "Bag clips"]
    assert [html.index(n) for n in order] == sorted(html.index(n) for n in order)


def test_most_bought_merges_aliases_into_the_catalog_name(fixture_files):
    files = with_rows(fixture_files, expenses=(
        "2026-04-08,Mixed nuts,snacks,1.00\n"
        "2026-04-09,Mixed Nuts Deluxe,snacks,2.00\n"))
    html = slot(run_page("initBudget", files), "data-most-bought", "innerHTML")
    assert html.index("Mixed Nuts Deluxe") < html.index("Coffee beans")
    assert "×3" in html and "$4.00" in html
    assert ">Mixed nuts<" not in html


def test_most_bought_caps_at_five(fixture_files):
    extra = "".join(f"2026-04-{d:02d},Item {d},other,0.50\n" for d in range(10, 16))
    files = with_rows(fixture_files, expenses=extra)
    html = slot(run_page("initBudget", files), "data-most-bought", "innerHTML")
    assert html.count('class="row"') == 5


def test_most_bought_falls_back_to_raw_names_without_a_catalog(fixture_files):
    files = {k: v for k, v in fixture_files.items() if k != "data/catalog.json"}
    ctx = run_page("initBudget", files)
    html = slot(ctx, "data-most-bought", "innerHTML")
    assert "Mixed nuts" in html and "Mixed Nuts Deluxe" not in html
    assert slot(ctx, "data-balance") == "$12.15"


def test_canonical_name_ignores_case_accents_and_spacing(fixture_files):
    ctx = run_page("initBudget", fixture_files)
    assert ctx.eval(
        "Pantry.canonicalName('  MIXED   nútS ', "
        "{items:[{name:'Mixed Nuts Deluxe', aliases:['mixed nuts']}]})"
    ) == "Mixed Nuts Deluxe"
    assert ctx.eval("Pantry.canonicalName('Gum', {items: []})") == "Gum"


def test_budget_links_to_the_year_page(budget):
    assert slot(budget, "data-year-link-title") == "2026 in review"


# ---------- year in review ----------

@pytest.fixture(scope="module")
def year(fixture_files):
    return run_page("initYear", fixture_files, now="2026-04")


def test_year_totals(year):
    html = slot(year, "data-year-summary", "innerHTML")
    assert "+$25.00" in html and "-$12.85" in html and "$12.15" in html


def test_year_counts_distinct_people(year, fixture_files):
    assert "3 people chipped in" in slot(year, "data-year-summary", "innerHTML")
    files = with_rows(fixture_files, contributions=(
        "2026-04-09,alice,2026-04,5.00\n2026-04-10,Dana,2026-05,5.00\n"))
    html = slot(run_page("initYear", files, now="2026-04"), "data-year-summary", "innerHTML")
    assert "4 people chipped in" in html


def test_year_does_not_read_the_roster(fixture_files):
    """Counting people comes from the public contributions, never the config."""
    cfg = json.loads(fixture_files["data/config.json"])
    cfg["members"] = []
    files = dict(fixture_files, **{"data/config.json": json.dumps(cfg)})
    html = slot(run_page("initYear", files, now="2026-04"), "data-year-summary", "innerHTML")
    assert "3 people chipped in" in html


def test_year_spend_per_month_bars(year):
    html = slot(year, "data-year-months", "innerHTML")
    assert html.index("March") < html.index("April")
    assert "January" not in html and "May" not in html
    assert "$8.50" in html and "$4.35" in html
    assert 'width:100%' in html and 'width:51%' in html


def test_year_months_run_to_the_current_month(fixture_files):
    html = slot(run_page("initYear", fixture_files, now="2026-06"), "data-year-months", "innerHTML")
    assert "June" in html and "May" in html and "July" not in html


def test_year_categories_and_top_items(year):
    cats = slot(year, "data-year-categories", "innerHTML")
    assert "☕ Coffee" in cats
    items = slot(year, "data-year-items", "innerHTML")
    assert "Mixed Nuts Deluxe" in items and "×1" in items


def test_year_query_string_picks_the_year(fixture_files):
    ctx = run_page("initYear", fixture_files, now="2027-01", search="?y=2026")
    assert slot(ctx, "data-year-title") == "📅 2026 in review"
    assert "+$25.00" in slot(ctx, "data-year-summary", "innerHTML")


def test_year_defaults_to_the_current_year(fixture_files):
    ctx = run_page("initYear", fixture_files, now="2026-04", search="")
    assert slot(ctx, "data-year-title") == "📅 2026 in review"


@pytest.mark.parametrize("search", ["?y=abcd", "?y=26", "?y=1999", "?y=2026x", "?y="])
def test_year_rejects_a_bad_query(fixture_files, search):
    ctx = run_page("initYear", fixture_files, now="2027-01", search=search)
    assert slot(ctx, "data-year-title") == "📅 2027 in review"


def test_year_with_no_rows_says_so(fixture_files):
    ctx = run_page("initYear", fixture_files, now="2027-01", search="?y=2025")
    assert "Nothing recorded in 2025" in slot(ctx, "data-year-summary", "innerHTML")
    assert "Nothing recorded in 2025" in slot(ctx, "data-year-items", "innerHTML")


def test_year_survives_a_missing_ledger(config_json):
    ctx = run_page("initYear", {"data/config.json": config_json})
    assert "Could not load" in slot(ctx, "data-year-summary", "innerHTML")


# ---------- suggestions ----------

SUGGESTIONS = """Timestamp,Product,Category
t1,Pringles,snacks
t2,Pringlés,snacks
t3,Mixed nuts deluxe,snacks
t4,Gum,other
t5,COFFEE BEANS,coffee
"""


def suggestion_files(files, config_json):
    cfg = json.loads(config_json)
    cfg["suggestionSheetCsvUrl"] = "sheet.csv"
    return dict(files, **{"data/config.json": json.dumps(cfg), "sheet.csv": SUGGESTIONS})


def test_suggestions_group_by_normalized_name(fixture_files, config_json):
    ctx = run_page("initSuggestions", suggestion_files(fixture_files, config_json))
    html = slot(ctx, "data-suggestions", "innerHTML")
    assert html.count('class="row"') == 4
    assert "Pringlés" in html and ">Pringles<" not in html   # latest spelling wins
    assert "×2" in html and html.count("×") == 1
    # most asked first, then most recent
    assert [html.index(n) for n in ("Pringlés", "COFFEE BEANS", "Gum", "Mixed nuts deluxe")] \
        == sorted(html.index(n) for n in ("Pringlés", "COFFEE BEANS", "Gum", "Mixed nuts deluxe"))


def test_suggestions_already_bought_are_tagged(fixture_files, config_json):
    ctx = run_page("initSuggestions", suggestion_files(fixture_files, config_json))
    html = slot(ctx, "data-suggestions", "innerHTML")
    assert html.count("Bought ✓") == 2       # catalog name + description match
    gum = html.split("Gum")[1].split("</div>")[0]
    assert "Bought" not in gum


def test_an_alias_marks_the_suggestion_bought(fixture_files, config_json):
    """The expense says "Mixed nuts"; suggesting the catalog's new name counts."""
    html = slot(run_page("initSuggestions", suggestion_files(fixture_files, config_json)),
                "data-suggestions", "innerHTML")
    mixed = html.split("Mixed nuts deluxe")[1].split("</div>")[0]
    assert "Bought ✓" in mixed


def test_suggestions_still_list_without_the_ledger(fixture_files, config_json):
    files = suggestion_files(
        {"data/config.json": fixture_files["data/config.json"]}, config_json)
    html = slot(run_page("initSuggestions", files), "data-suggestions", "innerHTML")
    assert html.count('class="row"') == 4 and "Bought" not in html


# ---------- late payments and correction rows ----------

@pytest.fixture(scope="module")
def paid_late(fixture_files):
    """The fixture plus Alice paying in April, $2.00 toward March."""
    return with_rows(fixture_files, contributions="2026-04-20,Alice,2026-03,2.00\n")


def test_a_late_payment_is_tagged_in_the_history(paid_late):
    ctx = run_page("initBudget", paid_late)
    html = slot(ctx, "data-history", "innerHTML")
    assert html.count("Late") == 1 and "In advance" not in html
    assert "for March 2026" in html
    assert slot(ctx, "data-balance") == "$14.15"      # 12.15 + 2.00


def test_money_paid_late_is_noted_but_kept_out_of_the_month(paid_late):
    html = slot(run_page("initBudget", paid_late), "data-month-summary",
                "innerHTML")
    assert "Paid late" in html and "Received this month for earlier months" in html
    assert "$2.00" in html
    assert "+$15.00" in html          # April's contributions, unchanged
    assert "Paid ahead" not in html


def test_the_late_note_is_for_the_month_it_was_received(paid_late):
    html = slot(run_page("initBudget", paid_late, now="2026-05"),
                "data-month-summary", "innerHTML")
    assert "Paid late" not in html


def test_no_late_note_without_late_payments(budget):
    assert "Paid late" not in slot(budget, "data-month-summary", "innerHTML")


@pytest.fixture(scope="module")
def corrected(fixture_files):
    """A Correction contribution (an overstated expense) and a Correction: expense (an understated one)."""
    return with_rows(fixture_files,
                     contributions="2026-04-21,Correction,2026-04,0.50\n",
                     expenses="2026-04-22,Correction: Coffee beans 2026-03-10,"
                              "coffee,0.40\n")


def test_a_correction_row_is_titled_correction_and_adds_to_the_balance(corrected):
    ctx = run_page("initBudget", corrected)
    html = slot(ctx, "data-history", "innerHTML")
    assert "Correction paid in" not in html
    assert ">Correction<" in html
    assert slot(ctx, "data-balance") == "$12.25"      # 12.15 + 0.50 - 0.40


def test_a_correction_is_not_a_person_who_chipped_in(corrected):
    html = slot(run_page("initYear", corrected, now="2026-04"),
                "data-year-summary", "innerHTML")
    assert "3 people chipped in" in html


def test_a_correction_expense_is_not_a_most_bought_item(corrected):
    for init, slot_name in (("initBudget", "data-most-bought"),
                            ("initYear", "data-year-items")):
        html = slot(run_page(init, corrected, now="2026-04"), slot_name, "innerHTML")
        assert "Correction" not in html and "Coffee beans" in html


def test_a_correction_expense_still_counts_in_categories(corrected):
    ctx = run_page("initYear", corrected, now="2026-04")
    assert "$8.90" in slot(ctx, "data-year-categories", "innerHTML")  # coffee 8.50 + 0.40


def test_a_correction_contribution_is_not_money_paid_in(corrected):
    """It comes off "spent" instead; the net, and the balance, do not move."""
    year = slot(run_page("initYear", corrected, now="2026-04"),
                "data-year-summary", "innerHTML")
    assert "+$25.00" in year                      # not 25.50
    assert "-$12.75" in year                      # 12.85 + 0.40 - 0.50
    assert "$12.25" in year                       # net as before: 25.50 - 13.25
    month = slot(run_page("initBudget", corrected), "data-month-summary", "innerHTML")
    assert "+$15.00" in month                     # not 15.50
    assert "-$4.25" in month                      # 4.35 + 0.40 - 0.50
    assert "$10.75" in month


def test_a_correction_is_left_out_of_the_group_header_but_stays_in_the_list(corrected):
    html = slot(run_page("initBudget", corrected), "data-history", "innerHTML")
    april = html[html.index("April 2026"):html.index("March 2026")]
    assert '<span class="is-in">+$15.00</span>' in april
    assert '<span class="is-out">-$4.25</span>' in april
    assert "$10.75 net" in april
    assert ">Correction<" in april and "+$0.50" in april   # the row itself


def test_a_correction_never_counts_as_paid_ahead_or_late(fixture_files):
    files = with_rows(fixture_files, contributions=(
        "2026-04-21,Correction,2026-05,0.50\n2026-04-22,Correction,2026-03,0.50\n"))
    html = slot(run_page("initBudget", files), "data-month-summary", "innerHTML")
    assert "Paid ahead" not in html and "Paid late" not in html


def test_the_index_spent_note_takes_corrections_off_too(corrected):
    note = slot(run_page("initIndex", corrected), "data-balance-note")
    assert "$4.25 spent this month" in note
