"""Checks what tools/doctor.py says about the monthly contributions.

doctor.py is the only thing that looks at a ledger edited through the GitHub web
UI, and the roster check is the half of it that reports a fact rather than a
fault: who still owes for the month. The distinction is what these tests hold
still -- an unpaid contribution must never fail the run, and a split payment that
adds up must never look like a duplicate.

Nothing here reads data/ or asks what month it is. doctor.py is pointed at a
throwaway ledger under tmp_path and told which month to check, so the suite says
the same thing in December as it does on the first of the month.
"""

import importlib.util
import json
import shutil

import pytest
from conftest import EXPENSES, ROOT

spec = importlib.util.spec_from_file_location("doctor", ROOT / "tools/doctor.py")
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)

MONTH = "2026-04"                    # the month the tests ask about
OTHER_MONTH = "2026-03"              # one they do not

CONFIG = {
    "fundName": "Test Pantry",
    "monthlyContribution": 5.00,
    "members": [{"name": name, "from": "2026-01", "to": "active"}
                for name in ["Alice", "Bob", "Cleo"]],
    "currencySymbol": "$",
    "repoUrl": "https://example.invalid/pantry",
    "suggestionFormUrl": "https://example.invalid/form",
    "suggestionSheetCsvUrl": "https://example.invalid/sheet.csv",
    # The keys conftest's EXPENSES uses; an unlisted category is an error.
    "categories": {"coffee": {}, "drinks": {}, "snacks": {}, "other": {}},
}

# Covers every description in conftest's EXPENSES, one of them through an alias,
# so a run with nothing else going on has nothing to say about the catalog.
CATALOG = {"items": [
    {"name": "Coffee beans", "category": "coffee", "iva": True, "aliases": []},
    {"name": "Water", "category": "drinks", "iva": True,
     "aliases": ["Water, snacks"]},
    {"name": "Mixed nuts", "category": "snacks", "iva": False, "aliases": []},
    {"name": "Bag clips", "category": "other", "iva": True, "aliases": []},
]}


def member(name, start="2026-01", end="active", **extra):
    """One roster entry, active from before either month the tests ask about."""
    return dict({"name": name, "from": start, "to": end}, **extra)


def roster(*extra):
    """The fixture's three members plus whoever the test adds."""
    return CONFIG["members"] + list(extra)


def contributions(*paid):
    """(name, month, amount) triples as a contributions.csv.

    The date is derived from the month so the two can never disagree, which is a
    separate check and not what any of this is about.
    """
    return "date,name,month,amount\n" + "".join(
        f"{month}-{day:02d},{name},{month},{amount}\n"
        for day, (name, month, amount) in enumerate(paid, start=1))


@pytest.fixture
def doctor_run(tmp_path, capsys, monkeypatch):
    """Point doctor.py at a ledger of the test's own and run it.

    A miniature copy of the project rather than a stubbed DATA: doctor.py reports
    paths relative to ROOT and cross-checks its arithmetic against the real
    assets/pantry.js, and both of those are worth keeping in the test.
    """
    shutil.copytree(ROOT / "assets", tmp_path / "assets")
    data = tmp_path / "data"
    data.mkdir()
    (data / "expenses.csv").write_text(EXPENSES)
    (data / "catalog.json").write_text(json.dumps(CATALOG))
    monkeypatch.setattr(doctor, "ROOT", tmp_path)
    monkeypatch.setattr(doctor, "DATA", data)

    def run(rows, month=MONTH, **config):
        (data / "contributions.csv").write_text(rows)
        (data / "config.json").write_text(json.dumps(dict(CONFIG, **config)))
        code = doctor.main(["--month", month])
        out, err = capsys.readouterr()
        return code, out + err

    run.data = data                       # for tests that edit the other files
    return run


def test_a_member_who_has_not_paid_is_named(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00")))
    assert code == 0                          # owing money is not a broken file
    assert "2 of 3 paid, $5.00 outstanding" in out
    assert "Cleo" in out and "nothing yet" in out


def test_a_partial_payment_reports_what_is_left(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "3.00")))
    assert code == 0
    assert "2 of 3 paid, $2.00 outstanding" in out
    assert "paid $3.00 of $5.00" in out


def test_two_rows_that_add_up_are_a_paid_contribution(doctor_run):
    """The reason the duplicate-row warning had to go.

    Paying $3.00 now and $2.00 next week is how the money actually arrives, and
    a tool that grumbles about the correct way to record it is a tool people
    stop reading.
    """
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "3.00"),
                                         ("Cleo", MONTH, "2.00")))
    assert code == 0
    assert "everyone has paid" in out
    assert "warn" not in out


def test_rows_adding_up_to_more_than_the_contribution_warn(doctor_run):
    """What a payment entered twice looks like from outside."""
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "5.00"),
                                         ("Cleo", MONTH, "5.00")))
    assert code == 0
    assert "Cleo adds up to $10.00" in out
    assert "more than the $5.00 contribution" in out


def test_a_payer_who_is_not_on_the_roster_warns(doctor_run):
    """The shape of a misspelt name: a stranger who paid, and a member who
    did not."""
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "5.00"),
                                         ("Dana", MONTH, "5.00")))
    assert code == 0
    assert "Dana paid for 2026-04 but is not in the members list" in out


def test_a_one_off_contributor_in_another_month_is_left_alone(doctor_run):
    """Somebody handing over the last administration's float is a permanent row.

    Warning about it every run forever would teach everyone to skip warnings, so
    the roster is only held against the month being asked about.
    """
    code, out = doctor_run(contributions(("Dana", OTHER_MONTH, "3.00"),
                                         ("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "5.00")))
    assert code == 0
    assert "Dana" not in out
    assert "everyone has paid" in out


def test_an_empty_roster_warns_and_checks_nobody(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")), members=[])
    assert code == 0
    assert "members is empty" in out
    assert "paid" not in out.split("Ledger is clean")[1]


def test_a_full_name_on_the_roster_is_an_error(doctor_run):
    """Same rule as the ledger itself. The repository is public."""
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")),
                           members=[member("Alice Fernandez")])
    assert code == 1
    assert "first names only" in out


def test_the_month_asked_about_is_the_month_reported(doctor_run):
    """A past month can be asked about, which is also what keeps this suite from
    depending on the day it runs."""
    code, out = doctor_run(contributions(("Alice", OTHER_MONTH, "5.00")),
                           month=OTHER_MONTH)
    assert code == 0
    assert "March 2026 -- 1 of 3 paid" in out


def test_a_member_who_starts_later_is_not_owing_yet(doctor_run):
    """The reason the roster has dates: joining in October must not mean owing
    for September and every month before it."""
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "5.00")),
                           members=roster(member("Dana", start="2026-05")))
    assert code == 0
    assert "Dana" not in out
    assert "everyone has paid" in out


def test_a_member_owes_from_their_first_month(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "5.00")),
                           members=roster(member("Dana", start=MONTH)))
    assert code == 0
    assert "3 of 4 paid, $5.00 outstanding" in out
    assert "Dana" in out and "nothing yet" in out


def test_a_member_who_left_is_not_owing_afterwards(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "5.00")),
                           members=roster(member("Dana", end=OTHER_MONTH)))
    assert code == 0
    assert "Dana" not in out
    assert "everyone has paid" in out


def test_the_last_month_is_still_owed(doctor_run):
    """"to" is the last month somebody pays for, not the first they do not."""
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00"),
                                         ("Bob", MONTH, "5.00"),
                                         ("Cleo", MONTH, "5.00")),
                           members=roster(member("Dana", end=MONTH)))
    assert code == 0
    assert "3 of 4 paid" in out
    assert "Dana" in out


def test_a_one_time_contributor_is_never_owing(doctor_run):
    """Somebody who chipped in $3.00 once gave what they meant to give."""
    code, out = doctor_run(
        contributions(("Alice", MONTH, "5.00"),
                      ("Bob", MONTH, "5.00"),
                      ("Cleo", MONTH, "5.00"),
                      ("Dana", MONTH, "3.00")),
        members=roster(member("Dana", MONTH, MONTH, oneTime=True)))
    assert code == 0
    assert "everyone has paid" in out
    assert "warn" not in out


def test_paying_outside_the_membership_warns(doctor_run):
    code, out = doctor_run(
        contributions(("Dana", OTHER_MONTH, "5.00"),
                      ("Alice", MONTH, "5.00"),
                      ("Bob", MONTH, "5.00"),
                      ("Cleo", MONTH, "5.00"),
                      ("Dana", MONTH, "5.00")),
        members=roster(member("Dana", start=MONTH)))
    assert code == 0
    assert ("Dana paid for 2026-03 but their membership runs 2026-04 to "
            "active") in out


def test_nobody_active_in_the_month_says_so(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")),
                           members=[member("Alice", start=MONTH)],
                           month=OTHER_MONTH)
    assert code == 0
    assert "nobody on the roster pays for this month" in out


@pytest.mark.parametrize("entry", [
    "Alice",                                         # the old plain-name shape
    {"name": "Alice"},                               # no months at all
    member("Alice", start="2026-4"),
    member("Alice", end="soon"),
    member("Alice", start=MONTH, end=OTHER_MONTH),   # ends before it starts
    member("Alice", oneTime="yes"),
])
def test_a_malformed_roster_entry_is_an_error(doctor_run, entry):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")),
                           members=[entry])
    assert code == 1
    assert "config.json" in out


LATER_MONTH = "2026-05"              # one still to come


def test_paying_in_advance_is_listed_not_an_error(doctor_run):
    """Paid in April for May: in the balance now, owed nothing until May."""
    rows = contributions(("Alice", MONTH, "5.00"),
                         ("Bob", MONTH, "5.00"),
                         ("Cleo", MONTH, "5.00"))
    rows += f"{MONTH}-20,Cleo,{LATER_MONTH},5.00\n"
    code, out = doctor_run(rows)
    assert code == 0
    assert "everyone has paid" in out
    assert "Paid in advance -- $5.00 already in the balance" in out
    assert "Cleo  $5.00 for May 2026" in out


def test_an_advance_payment_counts_toward_its_own_month(doctor_run):
    rows = f"{MONTH}-20,Cleo,{LATER_MONTH},5.00\n"
    code, out = doctor_run("date,name,month,amount\n" + rows,
                           month=LATER_MONTH)
    assert code == 0
    assert "May 2026 -- 1 of 3 paid" in out
    assert "Paid in advance" not in out       # May has come, nothing is ahead


def test_a_late_payment_is_accepted_and_counts_toward_its_month(doctor_run):
    """Paid in May for April: late, fine, and April is then paid by Alice."""
    code, out = doctor_run(
        f"date,name,month,amount\n{LATER_MONTH}-02,Alice,{MONTH},5.00\n")
    assert code == 0
    assert "April 2026 -- 1 of 3 paid" in out         # Bob and Cleo still owe
    assert "Alice" not in out.split("outstanding.")[1]
    assert "Paid in advance" not in out


def test_a_payment_twelve_months_late_is_still_fine(doctor_run):
    code, out = doctor_run("date,name,month,amount\n2027-04-02,Alice,2026-04,5.00\n")
    assert code == 0, out


def test_a_payment_thirteen_months_late_is_an_error(doctor_run):
    code, out = doctor_run("date,name,month,amount\n2027-05-02,Alice,2026-04,5.00\n")
    assert code == 1
    assert "month '2026-04' is more than 12 months before date '2027-05-02'" in out


def test_a_late_row_for_a_month_outside_membership_still_warns(doctor_run):
    code, out = doctor_run(
        "date,name,month,amount\n2026-04-02,Dana,2026-03,5.00\n",
        members=roster(member("Dana", start="2026-04")))
    assert code == 0
    assert "Dana paid for 2026-03 but their membership runs 2026-04" in out


def test_a_late_overpayment_still_warns(doctor_run):
    code, out = doctor_run(
        f"date,name,month,amount\n{MONTH}-01,Alice,{OTHER_MONTH},5.00\n"
        f"{MONTH}-02,Alice,{OTHER_MONTH},5.00\n")
    assert code == 0
    assert "Alice adds up to $10.00 for 2026-03" in out


# --- corrections --------------------------------------------------------------

def test_a_negative_amount_is_still_an_error(doctor_run):
    code, out = doctor_run(
        f"date,name,month,amount\n{MONTH}-01,Correction,{MONTH},-0.50\n")
    assert code == 1
    assert "amount '-0.50' is not a plain number" in out


def test_the_correction_name_is_accepted_without_a_roster_entry(doctor_run):
    rows = contributions(("Alice", MONTH, "5.00"), ("Bob", MONTH, "5.00"),
                         ("Cleo", MONTH, "5.00"))
    rows += f"{MONTH}-20,Correction,{MONTH},0.50\n"
    code, out = doctor_run(rows)
    assert code == 0
    assert "everyone has paid" in out
    assert "Correction" not in out            # no warning, not owed
    result = doctor.analyse(MONTH)
    assert [m["name"] for m in result["members"]] == ["Alice", "Bob", "Cleo"]
    # ...and it is money in: 15.50 contributed, 12.85 spent
    assert result["balanceCents"] == 1550 - 1285


def test_a_correction_is_never_an_advance_payment_or_an_overpayment(doctor_run):
    rows = (contributions(("Alice", MONTH, "5.00"))
            + f"{MONTH}-20,Correction,{LATER_MONTH},9.00\n"
            + f"{MONTH}-21,Correction,{MONTH},9.00\n")
    doctor_run(rows)
    result = doctor.analyse(MONTH)
    assert result["advance"] == []
    assert not [w for w in result["warnings"] if "Correction" in w]


def test_the_correction_name_is_case_sensitive(doctor_run):
    code, out = doctor_run(
        f"date,name,month,amount\n{MONTH}-01,correction,{MONTH},0.50\n")
    assert code == 0
    assert "correction paid for 2026-04 but is not in the members list" in out


def test_a_correction_expense_is_exempt_from_the_catalog_warning(doctor_run):
    doctor_run(contributions(("Alice", MONTH, "5.00")))
    (doctor_run.data / "expenses.csv").write_text(
        EXPENSES + "2026-04-08,Correction: Water 2026-04-07,drinks,0.75\n"
                   "2026-04-09,Corrections,drinks,0.75\n")
    result = doctor.analyse(MONTH)
    assert result["ok"] is True
    unmatched = [w for w in result["warnings"] if "catalog.json" in w]
    assert len(unmatched) == 1 and "'Corrections'" in unmatched[0]


# --- analyse(): the same facts as data, for tools/admin.py --------------------

def analyse(doctor_run, rows, month=MONTH, **config):
    """doctor_run has already built the tmp ledger; ask analyse() about it."""
    doctor_run(rows, month=month, **config)
    return doctor.analyse(month)


def test_analyse_has_exactly_the_contract_shape(doctor_run, capsys):
    rows = contributions(("Alice", MONTH, "5.00"), ("Cleo", MONTH, "3.00"))
    rows += f"{MONTH}-20,Bob,{LATER_MONTH},5.00\n"
    result = analyse(doctor_run, rows)
    capsys.readouterr()
    assert set(result) == {"ok", "errors", "warnings", "month", "balanceCents",
                           "cuotaCents", "symbol", "members", "advance"}
    assert result["ok"] is True and result["errors"] == []
    assert result["month"] == MONTH
    assert result["cuotaCents"] == 500 and result["symbol"] == "$"
    # contributions 5.00 + 3.00 + 5.00, expenses 8.50 + 3.25 + 1.00 + 0.10
    assert result["balanceCents"] == 1300 - 1285
    assert result["members"] == [
        {"name": "Alice", "paidCents": 500, "remainingCents": 0},
        {"name": "Bob", "paidCents": 0, "remainingCents": 500},
        {"name": "Cleo", "paidCents": 300, "remainingCents": 200},
    ]
    assert result["advance"] == [{"name": "Bob", "month": LATER_MONTH,
                                  "cents": 500}]


def test_analyse_does_not_print(doctor_run, capsys):
    doctor_run(contributions(("Alice", MONTH, "5.00")))
    doctor.analyse(MONTH)
    out, err = capsys.readouterr()
    assert out == "" and err == ""


def test_analyse_remaining_never_goes_negative(doctor_run):
    result = analyse(doctor_run, contributions(("Alice", MONTH, "5.00"),
                                               ("Alice", MONTH, "5.00")))
    alice = result["members"][0]
    assert alice == {"name": "Alice", "paidCents": 1000, "remainingCents": 0}
    assert any("Alice adds up to $10.00" in w for w in result["warnings"])
    assert result["ok"] is True


def test_analyse_sums_split_payments(doctor_run):
    result = analyse(doctor_run, contributions(("Cleo", MONTH, "3.00"),
                                               ("Cleo", MONTH, "1.50")))
    cleo = result["members"][2]
    assert cleo == {"name": "Cleo", "paidCents": 450, "remainingCents": 50}


def test_analyse_lists_only_members_active_that_month(doctor_run):
    result = analyse(doctor_run, contributions(("Alice", MONTH, "5.00")),
                     members=roster(member("Dana", start=LATER_MONTH),
                                    member("Eve", MONTH, MONTH, oneTime=True)))
    assert [m["name"] for m in result["members"]] == ["Alice", "Bob", "Cleo"]


def test_analyse_reports_errors_and_still_gives_a_balance(doctor_run):
    """A bad amount is an error, but the balance is best effort, not absent."""
    result = analyse(doctor_run, contributions(("Alice", MONTH, "$5.00"),
                                               ("Bob", MONTH, "5.00")))
    assert result["ok"] is False
    assert any("amount '$5.00'" in e for e in result["errors"])
    assert result["balanceCents"] == 500 - 1285


def test_analyse_rejects_a_month_that_is_not_one():
    with pytest.raises(ValueError):
        doctor.analyse("2026-13")


def test_main_output_is_built_from_analyse(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")))
    assert code == 0
    assert "Ledger is clean. Balance -$" in out         # 5.00 - 12.85
    assert "1 of 3 paid, $10.00 outstanding" in out


# --- a missing final newline ---------------------------------------------------

@pytest.mark.parametrize("name", ["contributions.csv", "expenses.csv"])
def test_a_missing_final_newline_warns(doctor_run, name):
    doctor_run(contributions(("Alice", MONTH, "5.00")))
    path = doctor_run.data / name
    path.write_text(path.read_text().rstrip("\n"))
    result = doctor.analyse(MONTH)
    assert result["ok"] is True                   # a warning, never an error
    assert any(name in w and "does not end with a newline" in w
               and "echo >>" in w for w in result["warnings"])


def test_a_file_that_ends_with_a_newline_does_not_warn(doctor_run):
    _, out = doctor_run(contributions(("Alice", MONTH, "5.00")))
    assert "newline" not in out


# --- data/catalog.json ---------------------------------------------------------

def catalog_run(doctor_run, catalog, rows=None):
    """Replace the fixture's catalog (a dict, or raw text) and analyse."""
    text = catalog if isinstance(catalog, str) else json.dumps(catalog)
    doctor_run(rows or contributions(("Alice", MONTH, "5.00")))
    (doctor_run.data / "catalog.json").write_text(text)
    return doctor.analyse(MONTH)


def item(name="Water", category="drinks", iva=True, aliases=(), **extra):
    return dict({"name": name, "category": category, "iva": iva,
                 "aliases": list(aliases)}, **extra)


def test_a_catalog_that_covers_the_expenses_says_nothing(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")))
    assert code == 0
    assert "catalog" not in out


def test_a_missing_catalog_is_one_warning_and_nothing_else(doctor_run):
    doctor_run(contributions(("Alice", MONTH, "5.00")))
    (doctor_run.data / "catalog.json").unlink()
    result = doctor.analyse(MONTH)
    assert result["ok"] is True
    assert len(result["warnings"]) == 1
    assert "catalog.json" in result["warnings"][0]
    assert "file is missing" in result["warnings"][0]


def test_an_invalid_json_catalog_is_an_error(doctor_run):
    result = catalog_run(doctor_run, '{"items": [')
    assert result["ok"] is False
    assert any("catalog.json" in e and "not valid JSON" in e
               for e in result["errors"])


@pytest.mark.parametrize("catalog", [{"items": {}}, {"items": "Agua"}, {},
                                     [item()]])
def test_a_catalog_whose_items_is_not_a_list_is_an_error(doctor_run, catalog):
    result = catalog_run(doctor_run, catalog)
    assert result["ok"] is False
    assert any("items a list" in e for e in result["errors"])


@pytest.mark.parametrize("bad, expected", [
    (item(name=""), "non-empty string name"),
    (item(name=7), "non-empty string name"),
    (item(category="snaks"), "category 'snaks'"),
    (item(iva="yes"), "iva 'yes'"),
    (item(iva=1), "iva 1"),
    (dict(item(), aliases="Agua"), "list of non-empty strings"),
    (item(aliases=[3]), "list of non-empty strings"),
    ("Water", "is not an object"),
])
def test_a_malformed_catalog_item_is_an_error(doctor_run, bad, expected):
    result = catalog_run(doctor_run, {"items": [item("Mixed nuts", "snacks"),
                                                bad]})
    assert result["ok"] is False
    assert any(expected in e for e in result["errors"]), result["errors"]


@pytest.mark.parametrize("second", [
    item("water"),                                   # same name, other case
    item("Wáter "),                                  # accent and padding
    item("Agua", aliases=["WATER"]),                 # an alias of another
    item("Agua", aliases=["Bar", "bar"]),            # twice in one item
])
def test_duplicate_names_and_aliases_are_an_error(doctor_run, second):
    result = catalog_run(doctor_run, {"items": [item("Water"), second]})
    assert result["ok"] is False
    assert any("duplicates" in e for e in result["errors"]), result["errors"]


def test_a_description_missing_from_the_catalog_warns_once_with_a_count(
        doctor_run):
    doctor_run(contributions(("Alice", MONTH, "5.00")))
    (doctor_run.data / "expenses.csv").write_text(
        EXPENSES + "2026-04-08,Tea,drinks,2.00\n2026-04-09,Tea,drinks,2.00\n"
                   "2026-04-10,Sugar,other,1.00\n")
    result = doctor.analyse(MONTH)
    assert result["ok"] is True
    unmatched = [w for w in result["warnings"] if "catalog.json" in w]
    assert len(unmatched) == 2
    assert any("'Tea' (2 rows)" in w for w in unmatched)
    assert any("'Sugar' (1 row)" in w for w in unmatched)


def test_descriptions_match_names_and_aliases_after_normalization(doctor_run):
    doctor_run(contributions(("Alice", MONTH, "5.00")))
    (doctor_run.data / "expenses.csv").write_text(
        "date,description,category,amount\n"
        "2026-04-08,  WATER ,drinks,1.00\n"
        "2026-04-09,wáter  old   spelling,drinks,1.00\n"
        "2026-04-10,Cafe   Beans,coffee,1.00\n")
    catalog = {"items": [item("Water", aliases=["Water Old Spelling"]),
                         item("Café Beans", "coffee")]}
    (doctor_run.data / "catalog.json").write_text(json.dumps(catalog))
    assert doctor.analyse(MONTH)["warnings"] == []


def test_a_broken_catalog_does_not_also_flag_every_description(doctor_run):
    result = catalog_run(doctor_run, '{"items": [')
    assert not any("matches no item" in w for w in result["warnings"])


def test_normalize_name():
    assert doctor.normalize_name("  Galletás\t RITZ \n con  Queso ") == \
        "galletas ritz con queso"
    # Combining marks typed as a separate code point are dropped too.
    assert doctor.normalize_name("Cafe\u0301") == "cafe"
    assert doctor.normalize_name("Ñandú") == "nandu"


def test_normalize_name_drops_every_mark_not_only_the_combining_ones():
    # U+20D7 (Mn) and U+0903 (Mc, a spacing mark) are both category M.
    assert doctor.normalize_name("a\u20d7b\u0903c") == "abc"


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "2026-99"])
def test_a_contribution_month_outside_01_to_12_is_an_error(doctor_run, month):
    rows = ("date,name,month,amount\n"
            f"2026-04-01,Alice,{month},5.00\n")
    code, out = doctor_run(rows)
    assert code == 1
    assert f"month '{month}' is not YYYY-MM" in out
    assert "Traceback" not in out


def test_names_are_matched_the_way_normalize_name_does(doctor_run):
    """Accents, case and spacing do not make a second person."""
    members = [member("José")]
    rows = contributions(("jose\u0301", MONTH, "5.00"))
    code, out = doctor_run(rows, members=members)
    assert code == 0 and "everyone has paid" in out


# --- taxName and taxRate -------------------------------------------------------

def test_tax_settings_are_optional(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")))
    assert code == 0 and "tax" not in out


def test_valid_tax_settings_pass(doctor_run):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")),
                           taxName="IVA", taxRate=15)
    assert code == 0 and "tax" not in out


@pytest.mark.parametrize("config", [
    {"taxName": ""}, {"taxName": 15}, {"taxName": None},
    {"taxRate": "15"}, {"taxRate": -1}, {"taxRate": 100.5},
    {"taxRate": True}, {"taxRate": None},
])
def test_invalid_tax_settings_are_an_error(doctor_run, config):
    code, out = doctor_run(contributions(("Alice", MONTH, "5.00")), **config)
    assert code == 1
    assert "tax" in out and "config.json" in out
