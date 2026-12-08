"""The command center: tools/admin.py and the pure logic in tools/admin/admin.js.

Nothing here touches the real ledger. The Python side runs against a miniature
project built under tmp_path -- the real assets/ (doctor.py cross-checks its sums
with pantry.js), and a small made-up config, ledger and catalog -- with admin.py
and doctor.py both pointed at it. The one test that commits does so in a
throwaway `git init` there. The JavaScript side is run in quickjs the way
test_ledger.py runs pantry.js.
"""

import http.client
import importlib.util
import json
import re
import shutil
import subprocess
import threading

import pytest
from conftest import ROOT

spec = importlib.util.spec_from_file_location("admin", ROOT / "tools/admin.py")
admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)

MONTH = "2026-04"
DATE = "2026-04-10"

CONFIG = {
    "fundName": "Test Pantry",
    "monthlyContribution": 5.00,
    "members": [
        {"name": "Alice", "from": "2026-01", "to": "active"},
        {"name": "Bob", "from": "2026-01", "to": "active"},
        {"name": "Cleo", "from": "2026-01", "to": "active"},
        {"name": "Dina", "from": "2026-06", "to": "active"},        # not yet
        {"name": "Edu", "from": "2026-01", "to": "2026-02"},        # gone
    ],
    "currencySymbol": "$",
    "taxName": "IVA",
    "taxRate": 15,
    "repoUrl": "https://example.invalid/pantry",
    "suggestionFormUrl": "https://example.invalid/form",
    "suggestionSheetCsvUrl": "https://example.invalid/sheet.csv",
    "categories": {"snacks": {"label": "Snacks", "emoji": "S"},
                   "drinks": {"label": "Drinks", "emoji": "D"},
                   "other": {"label": "Other", "emoji": "O"}},
}

CATALOG = {"items": [
    {"name": "Agua", "category": "drinks", "iva": True,
     "aliases": ["Water, snacks"]},
    {"name": "Café", "category": "other", "iva": False, "aliases": ["cafe viejo"]},
    {"name": "Papas", "category": "snacks", "iva": True, "aliases": []},
    {"name": "Sin uso", "category": "snacks", "iva": True, "aliases": []},
]}

CONTRIBUTIONS = """date,name,month,amount
2026-04-01,Alice,2026-04,5.00
2026-04-02,Bob,2026-04,3.00
"""

EXPENSES = """date,description,category,amount
2026-03-10,Agua,drinks,2.50
2026-03-12,"Water, snacks",drinks,3.25
2026-04-05,Papas,snacks,1.15
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A miniature project that admin.py and doctor.py both treat as the repo."""
    shutil.copytree(ROOT / "assets", tmp_path / "assets")
    (tmp_path / "tools" / "admin").mkdir(parents=True)
    (tmp_path / "tools" / "admin" / "index.html").write_text("<p>admin</p>")
    data = tmp_path / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps(CONFIG))
    (data / "contributions.csv").write_text(CONTRIBUTIONS)
    (data / "expenses.csv").write_text(EXPENSES)
    for mod in (admin, admin.doctor):
        monkeypatch.setattr(mod, "ROOT", tmp_path)
        monkeypatch.setattr(mod, "DATA", data)
    monkeypatch.setattr(admin.doctor, "current_month", lambda: MONTH)
    admin.save_catalog(CATALOG["items"])
    return tmp_path


def lines(project, name):
    return (project / "data" / name).read_text().splitlines()


# ------------------------------------------------------------------ the JS side

quickjs = pytest.importorskip("quickjs", reason="quickjs is needed to run admin.js")


@pytest.fixture(scope="module")
def js():
    ctx = quickjs.Context()
    ctx.eval("var console={error:function(){},log:function(){}};")
    ctx.eval((ROOT / "tools/admin/admin.js").read_text(encoding="utf-8"))
    return ctx


def call(js, expression, **values):
    """Evaluate a JS expression with Python values bound as JSON, return JSON."""
    prelude = "".join(f"var {k}=JSON.parse({json.dumps(json.dumps(v))});"
                      for k, v in values.items())
    return json.loads(js.eval(prelude + f"JSON.stringify({expression})"))


@pytest.mark.parametrize("text,cents", [
    ("1.25", 125), ("1,25", 125), ("$1.25", 125), (" 5 ", 500), ("5.5", 550),
    ("0.05", 5), (".5", 50), ("$ 2", 200), ("0", 0),
])
def test_parse_money_accepts(js, text, cents):
    assert call(js, "Admin.parseMoney(t)", t=text) == cents


@pytest.mark.parametrize("text", [
    "", " ", "$", "abc", "-1", "-1.00", "1.255", "1.2.3", "1,234.50", "5$", "1e3",
    "1.", "NaN",
])
def test_parse_money_rejects(js, text):
    assert call(js, "Admin.parseMoney(t)", t=text) is None


@pytest.mark.parametrize("qty,unit,iva,expected", [
    (3, 33, True, 114),        # 113.85 rounds up: the line is 0.99 + 15%
    (1, 199, True, 229),       # 228.85
    (1, 100, True, 115),
    (1, 10, True, 12),         # 11.5 rounds half up
    (2, 125, False, 250),
    (3, 33, False, 99),
    (4, 99, True, 455),        # 455.4
])
def test_line_cents(js, qty, unit, iva, expected):
    assert call(js, "Admin.lineCents(q,u,i,15)", q=qty, u=unit, i=iva) == expected


def test_line_cents_uses_the_rate_it_is_given(js):
    assert call(js, "Admin.lineCents(1,200,true,12)") == 224


def test_receipt_totals(js):
    lines_ = [{"qty": 3, "unitCents": 33, "iva": True},
              {"qty": 1, "unitCents": 199, "iva": True},
              {"qty": 2, "unitCents": 50, "iva": False}]
    totals = call(js, "Admin.receiptTotals(L,15)", L=lines_)
    assert totals == {"subtotalCents": 99 + 199 + 100,
                      "totalCents": 114 + 229 + 100,
                      "taxCents": 114 + 229 + 100 - (99 + 199 + 100)}


def test_receipt_totals_of_nothing(js):
    assert call(js, "Admin.receiptTotals([],15)") == {
        "subtotalCents": 0, "taxCents": 0, "totalCents": 0}


ITEMS = [
    {"name": "Agua", "aliases": [], "timesBought": 2},
    {"name": "Café Molido", "aliases": ["cafe viejo"], "timesBought": 1},
    {"name": "Tuti Gomitas", "aliases": ["Gomitas"], "timesBought": 5},
    {"name": "Gomitas Tiburones", "aliases": [], "timesBought": 9},
    {"name": "Galletas Wafer", "aliases": ["Tuti Galletas Waffer Leche"],
     "timesBought": 0},
]


def names(js, query):
    return [i["name"] for i in call(js, "Admin.searchCatalog(I,q)",
                                    I=ITEMS, q=query)]


def test_search_ignores_accents_and_case(js):
    assert names(js, "CAFE") == ["Café Molido"]
    assert names(js, "café") == ["Café Molido"]


def test_search_finds_an_alias(js):
    assert names(js, "waffer") == ["Galletas Wafer"]
    assert names(js, "viejo") == ["Café Molido"]


def test_search_ranks_prefix_matches_first(js):
    # "Gomitas Tiburones" starts with the query, "Tuti Gomitas" only contains it
    # -- even though the second has been bought less often than the first.
    assert names(js, "gomitas") == ["Gomitas Tiburones", "Tuti Gomitas"]


def test_search_needs_every_word(js):
    assert names(js, "tuti gom") == ["Tuti Gomitas"]
    assert names(js, "agua cafe") == []


def test_search_with_no_query_lists_the_most_bought_first(js):
    assert names(js, "")[:2] == ["Gomitas Tiburones", "Tuti Gomitas"]


def test_normalize_matches_the_doctor(js):
    for text in ["Galletás   RITZ", "  Ñandú ", "Crème brûlée", "plain"]:
        assert call(js, "Admin.normalize(t)", t=text) == \
            admin.doctor.normalize_name(text)


def test_absorb_difference_goes_into_the_largest_line(js):
    lines_ = [{"qty": 1, "unitCents": 100, "iva": False},
              {"qty": 2, "unitCents": 300, "iva": False},
              {"qty": 1, "unitCents": 200, "iva": False}]
    out = call(js, "Admin.absorbDifference(L,2,15)", L=lines_)
    assert [line.get("adjustCents", 0) for line in out] == [0, 2, 0]
    assert call(js, "Admin.receiptTotals(L,15)", L=out)["totalCents"] == 902
    # the input was not modified
    assert "adjustCents" not in lines_[1]


def test_absorb_difference_negative_and_with_tax(js):
    lines_ = [{"qty": 1, "unitCents": 100, "iva": True},       # 115
              {"qty": 1, "unitCents": 110, "iva": False}]      # 110
    out = call(js, "Admin.absorbDifference(L,-3,15)", L=lines_)
    assert [line.get("adjustCents", 0) for line in out] == [-3, 0]


def test_absorb_nothing_changes_nothing(js):
    lines_ = [{"qty": 1, "unitCents": 100, "iva": False}]
    assert call(js, "Admin.absorbDifference(L,0,15)", L=lines_) == lines_


MEMBERS = [{"name": "Nicole", "remainingCents": 500},
           {"name": "Daniel", "remainingCents": 500},
           {"name": "Ana", "remainingCents": 0}]


def test_reminder_text(js):
    text = call(js, "Admin.reminderText(a)",
                a={"fundName": "Office Pantry", "month": "2026-12",
                   "members": MEMBERS, "symbol": "$"})
    assert text == ("Office Pantry – December 2026: still missing Nicole, "
                    "Daniel ($5 each). Thanks!")


def test_reminder_text_shows_partials_and_nobody_owing(js):
    mixed = [{"name": "Nicole", "remainingCents": 300},
             {"name": "Daniel", "remainingCents": 500}]
    text = call(js, "Admin.reminderText(a)",
                a={"month": "2026-12", "members": mixed})
    assert "Nicole ($3), Daniel ($5)" in text
    done = call(js, "Admin.reminderText(a)",
                a={"month": "2026-12", "members": [MEMBERS[2]]})
    assert "everyone has paid" in done


def test_the_page_script_is_inert_without_a_document(js):
    assert js.eval("typeof Admin.init") == "function"
    js.eval("Admin.init()")                  # must not throw with no DOM


# ----------------------------------------------------------------- contributions

def pay(entries, date=DATE, month=MONTH):
    return admin.post_contributions({"date": date, "month": month,
                                     "entries": entries})


def test_payment_is_appended_and_the_ledger_stays_clean(project):
    before = (project / "data/contributions.csv").read_bytes()
    out = pay([{"name": "Cleo", "cents": 500}])
    after = (project / "data/contributions.csv").read_bytes()
    assert after.startswith(before)
    assert after[len(before):] == b"2026-04-10,Cleo,2026-04,5.00\n"
    assert out["written"] == 1 and out["warnings"] == []
    assert out["state"]["analysis"]["ok"] is True
    cleo = next(m for m in out["state"]["analysis"]["members"]
                if m["name"] == "Cleo")
    assert cleo["remainingCents"] == 0


def test_missing_final_newline_is_repaired_not_glued(project):
    path = project / "data/contributions.csv"
    path.write_text(CONTRIBUTIONS.rstrip("\n"))
    pay([{"name": "Cleo", "cents": 500}])
    assert lines(project, "contributions.csv")[-2:] == [
        "2026-04-02,Bob,2026-04,3.00", "2026-04-10,Cleo,2026-04,5.00"]


def test_a_partial_payment_is_cents_not_dollars(project):
    pay([{"name": "Bob", "cents": 200}])
    assert lines(project, "contributions.csv")[-1] == "2026-04-10,Bob,2026-04,2.00"
    pay([{"name": "Cleo", "cents": 5}], date="2026-04-11")
    assert lines(project, "contributions.csv")[-1] == "2026-04-11,Cleo,2026-04,0.05"


def test_member_names_match_loosely_and_are_written_canonically(project):
    pay([{"name": "  cleo ", "cents": 500}])
    assert lines(project, "contributions.csv")[-1].split(",")[1] == "Cleo"


def test_payment_in_advance(project):
    out = pay([{"name": "Dina", "cents": 500}], date=DATE, month="2026-06")
    assert out["written"] == 1
    assert lines(project, "contributions.csv")[-1] == "2026-04-10,Dina,2026-06,5.00"


@pytest.mark.parametrize("entry", [
    {"name": "Nobody", "cents": 500},        # not on the roster
    {"name": "Dina", "cents": 500},          # joins in June
    {"name": "Edu", "cents": 500},           # left in February
    {"name": "Alice", "cents": 0},
    {"name": "Alice", "cents": -500},
    {"name": "Alice", "cents": 5.5},
    {"name": "Alice", "cents": "500"},
    {"name": "Alice", "cents": True},
    {"name": "Alice", "cents": 100_001},
    {"name": "Alice"},
    "Alice",
])
def test_bad_payments_are_refused_and_write_nothing(project, entry):
    before = (project / "data/contributions.csv").read_bytes()
    with pytest.raises(admin.ApiError):
        pay([entry])
    assert (project / "data/contributions.csv").read_bytes() == before


def test_one_bad_entry_writes_none_of_the_request(project):
    before = (project / "data/contributions.csv").read_bytes()
    with pytest.raises(admin.ApiError):
        pay([{"name": "Cleo", "cents": 500}, {"name": "Nobody", "cents": 500}])
    assert (project / "data/contributions.csv").read_bytes() == before


def test_the_same_person_twice_in_one_request_is_refused(project):
    with pytest.raises(admin.ApiError, match="twice"):
        pay([{"name": "Cleo", "cents": 200}, {"name": "cleo", "cents": 300}])


@pytest.mark.parametrize("fields", [
    {"date": "2026-02-30"}, {"date": "10/04/2026"}, {"date": None},
    {"month": "2026-13"}, {"month": "April"}, {"month": "2025-03"},
    {"entries": []}, {"entries": None},
])
def test_bad_dates_months_and_empty_requests(project, fields):
    payload = {"date": DATE, "month": MONTH,
               "entries": [{"name": "Cleo", "cents": 500}]} | fields
    with pytest.raises(admin.ApiError):
        admin.post_contributions(payload)


def test_overpaying_is_written_but_warned_about(project):
    out = pay([{"name": "Alice", "cents": 100}, {"name": "Bob", "cents": 200}])
    # Alice already paid 5.00 in the fixture; Bob 3.00 + 2.00 is exactly 5.00.
    assert out["written"] == 2
    assert len(out["warnings"]) == 1
    assert "Alice" in out["warnings"][0] and "$6.00" in out["warnings"][0]
    assert lines(project, "contributions.csv")[-2] == "2026-04-10,Alice,2026-04,1.00"


# --------------------------------------------------------------------- expenses

def buy(lines_, date=DATE):
    return admin.post_expenses({"date": date, "lines": lines_,
                                "stateMonth": MONTH})


def test_expenses_take_their_category_from_the_catalog(project):
    before = (project / "data/expenses.csv").read_bytes()
    out = buy([{"name": "Papas", "cents": 115}, {"name": "Agua", "cents": 250}])
    after = (project / "data/expenses.csv").read_bytes()
    assert after.startswith(before)
    assert after[len(before):].decode().splitlines() == [
        "2026-04-10,Papas,snacks,1.15", "2026-04-10,Agua,drinks,2.50"]
    assert out["written"] == 2 and out["state"]["analysis"]["ok"] is True


def test_a_description_with_a_comma_is_quoted(project):
    admin.post_catalog({"name": "Agua, fría", "category": "drinks",
                        "iva": True, "aliases": []})
    out = buy([{"name": "Agua, fría", "cents": 250}])
    assert lines(project, "expenses.csv")[-1] == '2026-04-10,"Agua, fría",drinks,2.50'
    # and it still has four fields as the page and the doctor read it
    assert out["state"]["analysis"]["ok"] is True
    assert not out["state"]["analysis"]["errors"]


def test_missing_final_newline_in_expenses_is_repaired(project):
    (project / "data/expenses.csv").write_text(EXPENSES.rstrip("\n"))
    buy([{"name": "Papas", "cents": 115}])
    assert lines(project, "expenses.csv")[-2:] == [
        "2026-04-05,Papas,snacks,1.15", "2026-04-10,Papas,snacks,1.15"]


@pytest.mark.parametrize("line", [
    {"name": "Galletas", "cents": 100},          # not in the catalog
    {"name": "agua", "cents": 100},              # not the canonical spelling
    {"name": "Water, snacks", "cents": 100},     # an alias is not a name
    {"name": "Papas", "cents": 0},
    {"name": "Papas", "cents": -5},
    {"name": "Papas", "cents": 1.5},
    {"name": "Papas"},
])
def test_bad_expense_lines_are_refused(project, line):
    before = (project / "data/expenses.csv").read_bytes()
    with pytest.raises(admin.ApiError):
        buy([line])
    assert (project / "data/expenses.csv").read_bytes() == before


def test_expense_date_must_be_real(project):
    with pytest.raises(admin.ApiError):
        buy([{"name": "Papas", "cents": 100}], date="2026-11-31")


# ---------------------------------------------------------------------- catalog

def edit(original, **fields):
    item = {"name": original, "category": "snacks", "iva": True, "aliases": []}
    return admin.post_catalog({"originalName": original, **item, **fields})


def catalog_names(project):
    return [i["name"] for i in
            json.loads((project / "data/catalog.json").read_text())["items"]]


def test_catalog_is_written_sorted_one_item_per_line(project):
    admin.post_catalog({"name": "bizcocho", "category": "snacks", "iva": True,
                        "aliases": []})
    text = (project / "data/catalog.json").read_text()
    assert text.startswith('{\n  "items": [\n    {"name": "Agua"')
    assert text.endswith("\n  ]\n}\n")
    assert catalog_names(project) == ["Agua", "bizcocho", "Café", "Papas",
                                      "Sin uso"]
    body = text.splitlines()[2:-2]
    assert all(line.startswith("    {") for line in body)
    assert '{"name": "Café", "category": "other", "iva": false, ' \
           '"aliases": ["cafe viejo"]}' in body[2]


def test_renaming_a_used_item_keeps_the_old_name_as_an_alias(project):
    out = edit("Papas", name="Papas Fritas")
    assert out["item"]["aliases"] == ["Papas"]
    state = out["state"]
    fritas = next(i for i in state["catalog"] if i["name"] == "Papas Fritas")
    assert fritas["timesBought"] == 1 and fritas["lastCents"] == 115


def test_renaming_an_unused_item_leaves_no_alias(project):
    assert edit("Sin uso", name="Nuevo nombre")["item"]["aliases"] == []


def test_removing_an_alias_that_history_still_uses_is_refused_quietly(project):
    out = edit("Agua", name="Agua", category="drinks", aliases=[])
    assert out["item"]["aliases"] == ["Water, snacks"]


def test_changing_only_the_case_of_a_name_adds_no_alias(project):
    out = edit("Papas", name="PAPAS")
    assert out["item"]["aliases"] == []


def test_a_spelling_can_belong_to_only_one_item(project):
    with pytest.raises(admin.ApiError, match="already belongs"):
        admin.post_catalog({"name": "CAFE", "category": "other", "iva": False,
                            "aliases": []})
    with pytest.raises(admin.ApiError, match="already belongs"):
        edit("Papas", name="Papas", aliases=["Cafe Viejo"])


def test_catalog_validation(project):
    base = {"name": "Nuevo", "category": "snacks", "iva": True, "aliases": []}
    for bad in [{"name": "  "}, {"category": "nope"}, {"iva": "yes"},
                {"aliases": "x"}, {"name": "a\nb"}]:
        with pytest.raises(admin.ApiError):
            admin.post_catalog(base | bad)
    with pytest.raises(admin.ApiError, match="no catalog item"):
        edit("Ghost", name="Ghost")


def test_delete_is_refused_when_history_uses_the_item(project):
    with pytest.raises(admin.ApiError, match="past expenses"):
        admin.post_catalog_delete({"name": "Papas"})
    with pytest.raises(admin.ApiError, match="past expenses"):
        admin.post_catalog_delete({"name": "Agua"})     # used through its alias
    assert "Papas" in catalog_names(project)


def test_an_unused_item_can_be_deleted(project):
    admin.post_catalog_delete({"name": "Sin uso"})
    assert "Sin uso" not in catalog_names(project)


# ------------------------------------------------------------------------ state

def test_state_derives_everything_and_stores_nothing(project):
    state = admin.get_state(MONTH)
    assert state["month"] == MONTH
    assert state["config"]["monthlyContributionCents"] == 500
    assert state["config"]["taxRate"] == 15 and state["config"]["taxName"] == "IVA"
    assert "members" not in state["config"]            # the roster is not config
    agua = next(i for i in state["catalog"] if i["name"] == "Agua")
    assert (agua["timesBought"], agua["lastCents"], agua["lastDate"]) == (
        2, 325, "2026-03-12")                          # one row via its alias
    unused = next(i for i in state["catalog"] if i["name"] == "Sin uso")
    assert unused["timesBought"] == 0 and unused["lastCents"] is None
    assert state["analysis"]["balanceCents"] == 800 - (250 + 325 + 115)
    assert state["recent"][0]["title"] == "Papas"
    assert not (project / "data" / "state.json").exists()


def test_runway_uses_the_formula_of_the_public_page(project):
    # current month is 2026-04, so the complete months are 2026-01..03 and the
    # ledger only has spending from March: 2.50 + 3.25 = 5.75 over one month.
    state = admin.get_state(MONTH)
    run, balance = state["runway"], state["analysis"]["balanceCents"]
    assert run["months"] == ["2026-03"]
    assert run["avgMonthlyCents"] == 575
    assert run["weeks"] == balance * 52 // (575 * 12)


def test_runway_without_history(project):
    (project / "data/expenses.csv").write_text("date,description,category,amount\n")
    assert admin.get_state(MONTH)["runway"]["weeks"] is None


def test_state_outside_a_git_repo_reports_no_git(project):
    git = admin.get_state(MONTH)["git"]
    assert git["dirtyFiles"] == [] and git["ahead"] is None


# --------------------------------------------------------------- commit messages

CONTRIB_HEADER = """diff --git a/data/contributions.csv b/data/contributions.csv
index 1111111..2222222 100644
--- a/data/contributions.csv
+++ b/data/contributions.csv
@@ -30,3 +30,{n} @@
 2026-11-30,Old,2026-11,5.00
"""
EXPENSE_HEADER = CONTRIB_HEADER.replace("contributions", "expenses")


def contrib_diff(*rows):
    return CONTRIB_HEADER.format(n=3 + len(rows)) + "".join(
        f"+{row}\n" for row in rows)


def expense_diff(*rows):
    return EXPENSE_HEADER.format(n=3 + len(rows)) + "".join(
        f"+{row}\n" for row in rows)


def test_message_for_several_people_paying_the_same(project):
    diff = contrib_diff("2026-12-01,Juan,2026-12,5.00",
                        "2026-12-01,Esteban,2026-12,5.00")
    assert admin.build_commit_message(diff) == \
        "paid(december): Juan, Esteban paid 5 each"


def test_message_for_one_person(project):
    assert admin.build_commit_message(
        contrib_diff("2026-12-01,Juan,2026-12,5.00")) == \
        "paid(december): Juan paid 5"


def test_message_for_different_amounts(project):
    diff = contrib_diff("2026-12-01,Juan,2026-12,5.00",
                        "2026-12-02,Daniel,2026-12,2.50")
    assert admin.build_commit_message(diff) == \
        "paid(december): Juan 5, Daniel 2.5"


def test_message_for_a_partial_that_completes_is_one_person(project):
    diff = contrib_diff("2026-12-01,Juan,2026-12,3.00",
                        "2026-12-05,Juan,2026-12,2.00")
    assert admin.build_commit_message(diff) == "paid(december): Juan paid 5"


def test_message_marks_payment_in_advance_only_when_all_are(project):
    ahead = contrib_diff("2026-11-28,Dennis,2026-12,5.00")
    assert admin.build_commit_message(ahead) == \
        "paid(december): Dennis paid 5 in advance"
    two = contrib_diff("2026-11-28,Dennis,2026-12,5.00",
                       "2026-12-02,Juan,2026-12,5.00")
    assert admin.build_commit_message(two) == \
        "paid(december): Dennis, Juan paid 5 each"


def test_message_for_a_few_purchases_lists_names(project):
    diff = expense_diff("2026-12-01,Agua,drinks,2.50",
                        "2026-12-01,Yucas Picantes,snacks,1.15")
    assert admin.build_commit_message(diff) == \
        "bought(drinks, snacks): Agua, Yucas Picantes on 2026-12-01"


def test_message_for_a_big_shop_counts_items_and_orders_categories_by_spend(project):
    rows = ["2026-11-30,Agua,drinks,1.00"] + [
        f"2026-11-30,Item {i},snacks,6.00" for i in range(11)] + [
        "2026-11-30,Pilas,other,0.40"]
    # 12 + 1 = 13 rows; 1.00 + 66.00 + 0.40 = 67.40
    out = admin.build_commit_message(expense_diff(*rows))
    assert out == "bought(snacks, drinks, other): 13 items, $67.40 on 2026-11-30"


def test_message_for_a_single_category(project):
    rows = [f"2026-11-30,Item {i},snacks,2.00" for i in range(4)]
    assert admin.build_commit_message(expense_diff(*rows)) == \
        "bought(snacks): 4 items, $8.00 on 2026-11-30"


def test_message_with_a_quoted_comma_description(project):
    out = admin.build_commit_message(
        expense_diff('2026-12-01,"Agua, fría",drinks,2.50'))
    assert out == "bought(drinks): Agua, fría on 2026-12-01"


def test_several_groups_make_a_subject_and_a_body(project):
    diff = contrib_diff("2026-12-01,Juan,2026-12,5.00") + expense_diff(
        "2026-12-01,Agua,drinks,2.50")
    assert admin.build_commit_message(diff) == (
        "paid(december): Juan paid 5\n\n"
        "bought(drinks): Agua on 2026-12-01")


def test_catalog_only_change(project):
    diff = ("diff --git a/data/catalog.json b/data/catalog.json\n"
            "--- a/data/catalog.json\n+++ b/data/catalog.json\n"
            '@@ -1 +1 @@\n-{"a": 1}\n+{"a": 2}\n')
    assert admin.build_commit_message(diff) == "catalog: update items"


def test_a_diff_with_nothing_recognisable_has_no_message(project):
    assert admin.build_commit_message("") == ""


def test_rewritten_ledger_rows_are_detected(project):
    diff = CONTRIB_HEADER.format(n=3) + "-2026-11-30,Old,2026-11,5.00\n" \
        "+2026-11-30,Old,2026-11,6.00\n"
    assert admin.parse_diff(diff)[2] == 1
    assert admin.parse_diff(contrib_diff("2026-12-01,Juan,2026-12,5.00"))[2] == 0


def test_a_newline_only_change_is_not_a_rewrite_nor_a_new_row(project):
    diff = (CONTRIB_HEADER.format(n=3) + "-2026-11-30,Old,2026-11,5.00\n"
            "\\ No newline at end of file\n+2026-11-30,Old,2026-11,5.00\n"
            "+2026-12-01,Juan,2026-12,5.00\n")
    added, _, removed = admin.parse_diff(diff)
    assert removed == 0
    assert added["contributions.csv"] == [["2026-12-01", "Juan", "2026-12", "5.00"]]


# ------------------------------------------------------------------ git (in tmp)

def git_in(path, *args):
    return subprocess.run(["git", *args], cwd=path, capture_output=True,
                          text=True, check=True).stdout


@pytest.fixture
def repo(project):
    if shutil.which("git") is None:
        pytest.skip("git is needed")
    git_in(project, "init", "-q", "-b", "main")
    git_in(project, "config", "user.email", "t@example.invalid")
    git_in(project, "config", "user.name", "Test")
    git_in(project, "add", "-A")
    git_in(project, "commit", "-q", "-m", "start")
    return project


def test_the_whole_publish_path_in_a_throwaway_repo(repo):
    assert admin.get_state(MONTH)["git"]["dirtyFiles"] == []

    pay([{"name": "Cleo", "cents": 500}])
    buy([{"name": "Papas", "cents": 115}])
    state = admin.get_state(MONTH)
    assert state["git"]["branch"] == "main"
    assert {f["path"] for f in state["git"]["dirtyFiles"]} == {
        "data/contributions.csv", "data/expenses.csv"}

    diff = admin.get_diff()
    assert "+2026-04-10,Cleo,2026-04,5.00" in diff["diff"]
    assert diff["rewrites"] == 0
    assert diff["suggestedMessage"].startswith("paid(april): Cleo paid 5")
    assert "bought(snacks): Papas on 2026-04-10" in diff["suggestedMessage"]

    (repo / "unrelated.txt").write_text("not part of the fund")
    git_in(repo, "add", "unrelated.txt")
    out = admin.post_commit({"message": diff["suggestedMessage"]})
    assert len(out["hash"]) >= 7
    assert git_in(repo, "log", "-1", "--format=%s").strip() == \
        "paid(april): Cleo paid 5"
    # only data/ was committed: the unrelated staged file is still staged
    assert git_in(repo, "show", "--name-only", "--format=").split() == [
        "data/contributions.csv", "data/expenses.csv"]
    assert "unrelated.txt" in git_in(repo, "diff", "--cached", "--name-only")
    assert admin.get_state(MONTH)["git"]["dirtyFiles"] == []

    with pytest.raises(admin.ApiError, match="nothing to commit"):
        admin.post_commit({"message": "again"})


def test_untracked_files_appear_in_the_diff(repo):
    (repo / "data/notes.txt").write_text("hello\n")
    diff = admin.get_diff()
    assert diff["untracked"] == ["data/notes.txt"]
    assert "+hello" in diff["diff"]


def test_commit_refuses_a_rewritten_ledger_row(repo):
    path = repo / "data/contributions.csv"
    path.write_text(path.read_text().replace("3.00", "4.00"))
    with pytest.raises(admin.ApiError, match="append-only"):
        admin.post_commit({"message": "fix"})


def test_commit_refuses_a_broken_ledger(repo):
    with open(repo / "data/expenses.csv", "a") as fh:
        fh.write("2026-04-11,Agua, fria,drinks,2.50\n")      # unquoted comma
    with pytest.raises(admin.ApiError, match="errors"):
        admin.post_commit({"message": "oops"})


def test_commit_needs_a_message(repo):
    pay([{"name": "Cleo", "cents": 500}])
    with pytest.raises(admin.ApiError, match="message"):
        admin.post_commit({"message": "  "})


def test_discard_needs_the_word_and_keeps_untracked_files(repo):
    pay([{"name": "Cleo", "cents": 500}])
    (repo / "data/extra.json").write_text("{}")
    with pytest.raises(admin.ApiError):
        admin.post_discard({"confirm": "yes"})
    assert "Cleo" in (repo / "data/contributions.csv").read_text()
    out = admin.post_discard({"confirm": "discard"})
    assert "Cleo" not in (repo / "data/contributions.csv").read_text()
    assert out["untrackedKept"] == ["data/extra.json"]
    assert (repo / "data/extra.json").exists()


def test_push_without_a_remote_reports_failure_instead_of_raising(repo):
    out = admin.post_push({})
    assert out["code"] != 0 and out["branch"] == "main"


# ------------------------------------------------------------------------- HTTP

@pytest.fixture
def server(project):
    srv = admin.make_server(0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request(method, path, body=body, headers=headers or {})
    res = conn.getresponse()
    data = res.read()
    conn.close()
    return res.status, res, data


POST_HEADERS = {"Content-Type": "application/json", "X-Pantry": "1"}
PAYLOAD = json.dumps({"date": DATE, "month": MONTH,
                      "entries": [{"name": "Cleo", "cents": 500}]})


def test_a_post_without_the_header_is_refused_and_writes_nothing(server, project):
    before = (project / "data/contributions.csv").read_bytes()
    status, _, body = request(server, "POST", "/api/contributions", PAYLOAD,
                              {"Content-Type": "application/json"})
    assert status == 403 and "error" in json.loads(body)
    assert (project / "data/contributions.csv").read_bytes() == before


def test_a_post_that_is_not_json_is_refused(server, project):
    for ctype in ["text/plain", "application/x-www-form-urlencoded"]:
        status, _, _ = request(server, "POST", "/api/contributions", PAYLOAD,
                               {"Content-Type": ctype, "X-Pantry": "1"})
        assert status == 403


def test_a_foreign_host_is_refused_even_for_reads(server):
    for path in ["/api/state", "/api/diff"]:
        status, _, _ = request(server, "GET", path, headers={"Host": "evil.example"})
        assert status == 403
    status, _, _ = request(server, "GET", "/api/state",
                           headers={"Host": f"evil.example:{server}"})
    assert status == 403


def test_localhost_is_an_accepted_host(server):
    status, _, _ = request(server, "GET", "/api/state?month=" + MONTH,
                           headers={"Host": f"localhost:{server}"})
    assert status == 200


def test_a_good_post_writes_through_the_api(server, project):
    status, _, body = request(server, "POST", "/api/contributions", PAYLOAD,
                              POST_HEADERS)
    assert status == 200 and json.loads(body)["written"] == 1
    assert lines(project, "contributions.csv")[-1] == "2026-04-10,Cleo,2026-04,5.00"


def test_errors_are_json_with_a_400(server):
    bad = json.dumps({"date": DATE, "month": MONTH,
                      "entries": [{"name": "Nobody", "cents": 500}]})
    status, res, body = request(server, "POST", "/api/contributions", bad,
                                POST_HEADERS)
    assert status == 400
    assert "application/json" in res.getheader("Content-Type")
    assert "not an active member" in json.loads(body)["error"]
    status, _, body = request(server, "POST", "/api/contributions", "{nope",
                              POST_HEADERS)
    assert status == 400 and "error" in json.loads(body)
    status, _, _ = request(server, "POST", "/api/contributions", "[1]",
                           POST_HEADERS)
    assert status == 400


def test_state_over_http_and_no_store(server):
    status, res, body = request(server, "GET", "/api/state?month=" + MONTH)
    assert status == 200
    assert res.getheader("Cache-Control") == "no-store"
    assert json.loads(body)["month"] == MONTH
    status, _, body = request(server, "GET", "/api/state?month=nope")
    assert status == 400


def test_unknown_endpoints_are_404(server):
    assert request(server, "GET", "/api/nope")[0] == 404
    assert request(server, "POST", "/api/nope", "{}", POST_HEADERS)[0] == 404


@pytest.mark.parametrize("path", [
    "/.git/config", "/.git/", "/data/.hidden", "/.env",
    "/../etc/passwd", "/tools/../../etc/passwd", "/%2e%2e/etc/passwd",
    "/tools/%2e%2e/%2e%2e/etc/passwd", "/data%2f..%2f..%2fetc/passwd",
])
def test_dotfiles_and_traversal_are_refused(server, path):
    status, _, body = request(server, "GET", path)
    assert status in (403, 404)
    assert b"root:" not in body


def test_static_files_and_the_redirects(server):
    status, res, _ = request(server, "GET", "/")
    assert status == 302 and res.getheader("Location") == "/tools/admin/"
    status, res, body = request(server, "GET", "/tools/admin/")
    assert status == 200 and body == b"<p>admin</p>"
    assert "text/html" in res.getheader("Content-Type")
    status, res, _ = request(server, "GET", "/tools/admin")
    assert status == 302 and res.getheader("Location") == "/tools/admin/"
    status, res, _ = request(server, "GET", "/assets/pantry.js")
    assert status == 200 and "javascript" in res.getheader("Content-Type")
    assert request(server, "GET", "/data/nothing.csv")[0] == 404


# ------------------------------------------------------------ the static files

def test_the_published_admin_page_contains_no_roster_and_is_not_indexable():
    html = (ROOT / "tools/admin/index.html").read_text(encoding="utf-8")
    js = (ROOT / "tools/admin/admin.js").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex' in html
    assert "This page runs locally: <code>python tools/admin.py</code>" in html
    css = (ROOT / "tools/admin/admin.css").read_text(encoding="utf-8")
    for text in (html, js, css):
        assert '"to": "active"' not in text and '"from":' not in text


# ------------------------------------------- late payments and correction rows

def test_a_late_month_is_accepted_up_to_twelve_months_back(project):
    out = admin.post_contributions({"date": "2027-01-10", "month": "2026-01",
                                    "entries": [{"name": "Cleo", "cents": 500}]})
    assert out["written"] == 1
    assert lines(project, "contributions.csv")[-1] == "2027-01-10,Cleo,2026-01,5.00"


def test_a_month_thirteen_months_back_is_refused(project):
    before = (project / "data/contributions.csv").read_bytes()
    with pytest.raises(admin.ApiError, match="more than 12 months before"):
        admin.post_contributions({"date": DATE, "month": "2025-03",
                                  "entries": [{"name": "Cleo", "cents": 500}]})
    assert (project / "data/contributions.csv").read_bytes() == before


def test_a_late_payment_is_not_double_counted_against_the_wrong_month(project):
    out = admin.post_contributions({"date": DATE, "month": "2026-03",
                                    "entries": [{"name": "Alice", "cents": 500}]})
    assert out["warnings"] == []          # Alice paid April, March is fresh


def test_correction_is_refused_as_a_payer(project):
    before = (project / "data/contributions.csv").read_bytes()
    for name in ("Correction", "correction"):
        with pytest.raises(admin.ApiError, match="not a member"):
            admin.post_contributions({"date": DATE, "month": MONTH,
                                      "entries": [{"name": name, "cents": 50}]})
    assert (project / "data/contributions.csv").read_bytes() == before


def test_a_correction_row_in_the_ledger_breaks_nothing(project):
    with open(project / "data/contributions.csv", "a") as fh:
        fh.write("2026-04-09,Correction,2026-04,0.50\n"
                 "2026-04-11,Cleo,2026-03,5.00\n")
    state = admin.get_state(MONTH)
    assert state["analysis"]["ok"] is True
    assert [m["name"] for m in state["analysis"]["members"]] == \
        ["Alice", "Bob", "Cleo"]
    titles = {e["title"]: e["meta"] for e in admin.recent_entries(
        admin.read_csv("contributions.csv"), [], {}, limit=10)}
    assert titles["Correction"] == "for April 2026"
    assert titles["Cleo paid in"] == "for March 2026 · late"
    # the roster still sees only the three members who owe
    assert all(m["name"] != "Correction" for m in state["analysis"]["members"])


def test_message_marks_a_late_payment_only_when_all_are(project):
    late = contrib_diff("2026-12-02,Nicole,2026-11,5.00")
    assert admin.build_commit_message(late) == "paid(november): Nicole paid 5 late"
    mixed = contrib_diff("2026-12-02,Nicole,2026-11,5.00",
                         "2026-11-20,Juan,2026-11,5.00")
    assert admin.build_commit_message(mixed) == \
        "paid(november): Nicole, Juan paid 5 each"


def test_message_for_a_correction_row(project):
    diff = contrib_diff("2026-12-02,Correction,2026-12,0.50")
    assert admin.build_commit_message(diff) == "correction(december): 0.50"
    both = contrib_diff("2026-12-01,Juan,2026-12,5.00",
                        "2026-12-02,Correction,2026-12,0.50")
    assert admin.build_commit_message(both) == \
        "correction(december): 0.50\n\npaid(december): Juan paid 5"


# ------------------------------------------------------- the info slides (info.js)

INFO_TABS = {"dashboard": "Home", "payments": "Payments", "receipt": "Receipt",
             "catalog": "Catalog", "publish": "Publish"}
INFO_TITLES = ["How to use", "What you see", "How it's computed"]

INFO_STATE = {
    "month": "2026-12",
    "config": {"fundName": "Test Pantry", "monthlyContributionCents": 500,
               "currencySymbol": "$", "taxName": "IVA", "taxRate": 15},
    "analysis": {"balanceCents": 2026, "errors": [], "warnings": ["a warning"],
                 "members": [
                     {"name": "Alice", "paidCents": 500, "remainingCents": 0},
                     {"name": "Bob", "paidCents": 200, "remainingCents": 300},
                     {"name": "Cleo", "paidCents": 0, "remainingCents": 500}]},
    "runway": {"avgMonthlyCents": 4425, "weeks": 1, "months": ["2026-09", "2026-10", "2026-11"]},
    "catalog": [{"name": "Agua", "timesBought": 3}, {"name": "Sin uso", "timesBought": 0}],
    "git": {"branch": "command-center", "dirtyFiles": [{"path": "data/expenses.csv"}], "ahead": 2},
}

INFO_HELPERS = ("var h={esc:function(s){return String(s==null?'':s).replace(/[&<>\"']/g,"
                "function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]})},"
                "money:function(c){return '$'+(c/100).toFixed(2)}};")


@pytest.fixture(scope="module")
def info():
    ctx = quickjs.Context()
    ctx.eval((ROOT / "tools/admin/info.js").read_text(encoding="utf-8"))
    ctx.eval(INFO_HELPERS)
    return ctx


def info_slides(info, tab, state=None):
    return call(info, "AdminInfo.slides(tab, state, h)", tab=tab, state=state or INFO_STATE)


@pytest.mark.parametrize("tab", INFO_TABS)
def test_every_tab_has_three_slides_in_order(info, tab):
    slides = info_slides(info, tab)
    assert [s["title"] for s in slides] == INFO_TITLES
    assert all(s["html"].strip() for s in slides)
    assert call(info, "AdminInfo.TABS") == INFO_TABS


def test_the_home_slides_use_the_live_numbers(info):
    html = " ".join(s["html"] for s in info_slides(info, "dashboard"))
    assert "$20.26" in html and "$44.25" in html
    assert "1 week" in html and "1.98" in html
    assert "$2.50 of $5.00" in html and "1 of 3 paid" in html
    assert "1 warning" in html and "2 commits not pushed" in html


def test_home_says_so_when_there_is_no_runway_yet(info):
    state = {**INFO_STATE, "runway": {"avgMonthlyCents": None, "weeks": None, "months": []}}
    html = " ".join(s["html"] for s in info_slides(info, "dashboard", state))
    assert "not enough spending history" in html


def test_the_receipt_example_follows_the_tax_rate(info):
    html = " ".join(s["html"] for s in info_slides(info, "receipt"))
    assert "3 × $0.33 + 15% = $1.14" in html                    # round(113.85)
    state = {**INFO_STATE, "config": {**INFO_STATE["config"], "taxRate": 0}}
    assert "3 × $0.33 = $0.99" in " ".join(s["html"] for s in info_slides(info, "receipt", state))


def test_the_other_tabs_show_their_live_figures(info):
    assert "$5.00" in info_slides(info, "payments")[2]["html"]
    assert "2 items now, 1 never bought" in info_slides(info, "catalog")[1]["html"]
    assert "command-center" in info_slides(info, "publish")[1]["html"]


def test_info_escapes_every_interpolated_value(info):
    evil = "<script>alert(1)</script>"
    state = {**INFO_STATE,
             "config": {**INFO_STATE["config"], "fundName": evil, "taxName": evil},
             "git": {"branch": evil, "dirtyFiles": [], "ahead": 0}}
    for tab in INFO_TABS:
        html = " ".join(s["html"] for s in info_slides(info, tab, state))
        assert "<script>" not in html
    assert "&lt;script&gt;" in " ".join(
        s["html"] for tab in INFO_TABS for s in info_slides(info, tab, state))


def test_an_unknown_tab_has_no_slides(info):
    assert info_slides(info, "nope") == []
    assert info_slides(info, "constructor") == []


def test_info_survives_a_nearly_empty_state(info):
    for tab in INFO_TABS:
        assert len(call(info, "AdminInfo.slides(tab, {}, h)", tab=tab)) == 3


def test_the_info_button_and_sheet_are_in_the_page():
    html = (ROOT / "tools/admin/index.html").read_text(encoding="utf-8")
    button = re.search(r"<button[^>]*data-info-btn[^>]*>", html)
    assert button and 'aria-label="How this tab works"' in button.group(0)
    assert 'popovertarget="info-sheet"' in button.group(0)
    assert " hidden" in button.group(0)                         # offline: no button
    assert re.search(r'<aside[^>]*id="info-sheet"[^>]* popover', html)
    assert html.count("data-info-dot=") == 3
    assert html.index('src="info.js"') < html.index('src="admin.js"')
    assert '"from":' not in (ROOT / "tools/admin/info.js").read_text(encoding="utf-8")


# ------------------------------------------------- review fixes: write then refresh

BAD_CATALOGS = [
    "{not json", "[]", '"text"', "null", '{"items": 5}',
    '{"items": [5, null, "x", [], {"category": "snacks"}, {"name": ""}, {"name": 7}]}',
    '{"items": [{"name": "Papas", "category": "snacks", "iva": true, "aliases": 5}]}',
    '{"items": [{"name": "Papas", "category": "snacks", "aliases": [1, null, "p"]}]}',
]


@pytest.mark.parametrize("text", BAD_CATALOGS)
def test_a_malformed_catalog_never_breaks_reading_state(project, text):
    (project / "data/catalog.json").write_text(text)
    state = admin.get_state(MONTH)
    assert isinstance(state["catalog"], list)
    assert state["analysis"]["ok"] is True or state["analysis"]["errors"]


@pytest.mark.parametrize("text", BAD_CATALOGS[:5])
def test_expenses_refuse_names_when_the_catalog_has_no_valid_items(project, text):
    (project / "data/catalog.json").write_text(text)
    before = (project / "data/expenses.csv").read_bytes()
    with pytest.raises(admin.ApiError, match="not in the catalog"):
        buy([{"name": "Papas", "cents": 100}])
    assert (project / "data/expenses.csv").read_bytes() == before


def test_expenses_still_use_the_valid_items_of_a_partly_bad_catalog(project):
    (project / "data/catalog.json").write_text(
        '{"items": [{"name": "Papas", "category": "snacks", "iva": true}, 5, {}]}')
    out = buy([{"name": "Papas", "cents": 100}])
    assert out["written"] == 1
    with pytest.raises(admin.ApiError, match="not in the catalog"):
        buy([{"name": "Agua", "cents": 100}])


@pytest.mark.parametrize("text", BAD_CATALOGS[:6])
def test_editing_a_malformed_catalog_is_refused_not_rewritten(project, text):
    """Saving back only the usable items would silently delete the rest."""
    path = project / "data/catalog.json"
    path.write_text(text)
    with pytest.raises(admin.ApiError):
        admin.post_catalog({"name": "Nuevo", "category": "snacks", "iva": True})
    with pytest.raises(admin.ApiError):
        admin.post_catalog_delete({"name": "Papas"})
    assert path.read_text() == text


def broken_state(monkeypatch):
    def boom(month=None):
        raise RuntimeError("state exploded")
    monkeypatch.setattr(admin, "get_state", boom)


def test_a_failed_refresh_after_paying_reports_the_write_once(project, monkeypatch):
    broken_state(monkeypatch)
    out = pay([{"name": "Cleo", "cents": 500}])
    assert out["written"] == 1 and out["state"] is None
    assert out["warnings"][-1].startswith("Saved 1 row, but the page could not "
                                          "refresh: state exploded.")
    assert "Reload before saving again" in out["warnings"][-1]
    assert lines(project, "contributions.csv").count("2026-04-10,Cleo,2026-04,5.00") == 1


def test_a_failed_refresh_after_buying_reports_the_write_once(project, monkeypatch):
    broken_state(monkeypatch)
    out = buy([{"name": "Papas", "cents": 115}, {"name": "Agua", "cents": 250}])
    assert out["written"] == 2 and out["state"] is None
    assert "Saved 2 rows, but the page could not refresh" in out["warnings"][0]
    assert lines(project, "expenses.csv").count("2026-04-10,Papas,snacks,1.15") == 1


def test_a_failed_refresh_after_a_catalog_write_keeps_the_write(project, monkeypatch):
    broken_state(monkeypatch)
    out = admin.post_catalog({"name": "Nuevo", "category": "snacks", "iva": True})
    assert out["item"]["name"] == "Nuevo" and out["state"] is None
    assert "could not refresh" in out["warnings"][0]
    out = admin.post_catalog_delete({"name": "Nuevo"})
    assert out["deleted"] == "Nuevo" and out["state"] is None
    assert "Nuevo" not in [i["name"] for i in admin.load_catalog()]


def test_a_bad_state_month_is_refused_before_anything_is_written(project):
    before = (project / "data/expenses.csv").read_bytes()
    with pytest.raises(admin.ApiError):
        admin.post_expenses({"date": DATE, "stateMonth": "2026-13",
                             "lines": [{"name": "Papas", "cents": 100}]})
    assert (project / "data/expenses.csv").read_bytes() == before


def test_the_page_script_handles_a_write_without_state():
    src = (ROOT / "tools/admin/admin.js").read_text(encoding="utf-8")
    assert src.count("refreshFailed(res)") >= 5


# ------------------------------------------------------------ odd months, names

@pytest.mark.parametrize("month", ["2026-13", "2026-00", "2026-99", "garbage"])
def test_commit_message_survives_an_odd_month(project, month):
    msg = admin.build_commit_message(contrib_diff(f"2026-12-02,Nicole,{month},5.00"))
    assert msg.startswith(f"paid({month}): Nicole paid 5")
    assert admin.build_commit_message(
        contrib_diff(f"2026-12-02,Correction,{month},0.50")
    ).startswith(f"correction({month}): ")


@pytest.mark.parametrize("month", ["2026-00", "2026-13", "2026-1", "2026-009"])
def test_payments_for_a_month_outside_01_to_12_are_refused(project, month):
    before = (project / "data/contributions.csv").read_bytes()
    with pytest.raises(admin.ApiError):
        pay([{"name": "Alice", "cents": 100}], month=month)
    assert (project / "data/contributions.csv").read_bytes() == before


@pytest.mark.parametrize("name", [5, None, ["Cleo"], {"a": 1}, True, 1.5])
def test_a_non_text_name_is_a_400_not_a_crash(project, name):
    before = (project / "data/contributions.csv").read_bytes()
    with pytest.raises(admin.ApiError):
        pay([{"name": name, "cents": 100}])
    assert (project / "data/contributions.csv").read_bytes() == before
    before = (project / "data/expenses.csv").read_bytes()
    with pytest.raises(admin.ApiError):
        buy([{"name": name, "cents": 100}])
    assert (project / "data/expenses.csv").read_bytes() == before


@pytest.mark.parametrize("field,value", [
    ("name", 5), ("name", ["x"]), ("category", ["snacks"]), ("category", {"a": 1}),
    ("category", None), ("iva", "yes"), ("aliases", "a"), ("aliases", [1]),
])
def test_a_badly_typed_catalog_field_is_a_400(project, field, value):
    item = {"name": "Nuevo", "category": "snacks", "iva": True, "aliases": []}
    with pytest.raises(admin.ApiError):
        admin.post_catalog({**item, field: value})


def test_a_non_text_name_over_http_is_a_400(server, project):
    conn = http.client.HTTPConnection("127.0.0.1", server)
    body = json.dumps({"date": DATE, "month": MONTH,
                       "entries": [{"name": 5, "cents": 100}]})
    conn.request("POST", "/api/contributions", body,
                 {"Content-Type": "application/json", "X-Pantry": "1"})
    assert conn.getresponse().status == 400


# ----------------------------------------------------- hint wording, normalising

def test_the_last_price_hints_say_line_not_unit_price():
    src = (ROOT / "tools/admin/admin.js").read_text(encoding="utf-8")
    assert "last paid" not in src
    assert "`last line ${$m(it.lastCents)}`" in src
    assert "last line ${$m(it.lastCents)} on ${esc(it.lastDate)} · bought" in src
    info = (ROOT / "tools/admin/info.js").read_text(encoding="utf-8")
    assert "last paid" not in info and "“last line $1.15" in info


TRICKY = ["Gallet\u00e1s   RITZ", "  \u00d1and\u00fa ", "Cr\u00e8me br\u00fbl\u00e9e", "plain", "a\u20d7b",
          "Cafe\u0301", "\u0915\u0903x", "du\u0903ble  space", "\u0e01\u0e34 \u0e47",
          "\u01c5", "\u0130stanbul", "Nicole\u00a0 M"]


def test_all_three_normalizers_agree(js):
    pantry = quickjs.Context()
    pantry.eval((ROOT / "assets/pantry.js").read_text(encoding="utf-8"))
    for text in TRICKY:
        expected = admin.doctor.normalize_name(text)
        assert call(js, "Admin.normalize(t)", t=text) == expected, text
        got = json.loads(pantry.eval(
            f"JSON.stringify(Pantry.normalizeName({json.dumps(text)}))"))
        assert got == expected, text
    assert admin.doctor.normalize_name("a⃗bःc") == "abc"


def test_who_paid_is_keyed_by_the_shared_normalizer(project):
    """An accented spelling in the ledger counts toward the same member."""
    (project / "data/config.json").write_text(json.dumps(
        CONFIG | {"members": [{"name": "José", "from": "2026-01", "to": "active"}]}))
    (project / "data/contributions.csv").write_text(
        "date,name,month,amount\n2026-04-01,Jose\u0301,2026-04,3.00\n")
    out = pay([{"name": "José", "cents": 300}])
    # 3.00 + 3.00 is over 5.00 only if both spellings are the same person
    assert len(out["warnings"]) == 1 and "adds up to $6.00" in out["warnings"][0]


def test_shutdown_without_the_header_is_refused_and_the_server_keeps_running(server):
    status, _, body = request(server, "POST", "/api/shutdown", "{}",
                              {"Content-Type": "application/json"})
    assert status == 403 and "error" in json.loads(body)
    status, _, _ = request(server, "GET", "/api/state?month=" + MONTH)
    assert status == 200


def test_shutdown_from_a_foreign_host_is_refused(server):
    status, _, _ = request(server, "POST", "/api/shutdown", "{}",
                           {**POST_HEADERS, "Host": "evil.example"})
    assert status == 403
    status, _, _ = request(server, "GET", "/api/state?month=" + MONTH)
    assert status == 200


def test_shutdown_answers_then_stops_the_server(project):
    srv = admin.make_server(0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, body = request(srv.server_address[1], "POST", "/api/shutdown",
                                  "{}", POST_HEADERS)
        assert status == 200 and json.loads(body) == {"ok": True}
        thread.join(5)
        assert not thread.is_alive()
    finally:
        srv.shutdown()
        srv.server_close()
