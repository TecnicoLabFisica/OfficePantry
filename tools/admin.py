#!/usr/bin/env python3
"""The fund admin's local command center.

    python tools/admin.py [--port 8765] [--no-browser]

Starts a server on 127.0.0.1 only and opens tools/admin/ in the browser. It is how
payments and shopping receipts get into data/ quickly and correctly -- validated
against the roster and the item catalog, appended (never rewritten), checked by
tools/doctor.py -- and then committed and pushed. GitHub Pages stays static: this
server never deploys anything.

Standard library only. The money is integer cents end to end; a page sends cents
and this file formats them as 5.00. The ledger CSVs are append-only, so nothing
here edits or deletes a row that is already there.

Every /api request must carry a Host of 127.0.0.1 or localhost on this port (a
page on another site reaching in through DNS rebinding would not), and every POST
must carry `X-Pantry: 1` and a JSON content type -- which a web page on another
origin cannot send without a CORS preflight this server never approves.

To stop it, click Exit on the page (it calls POST /api/shutdown, with the same guards)
or press Ctrl+C. The stop waits for any write in progress to finish.
"""

import argparse
import collections
import csv
import datetime
import io
import json
import mimetypes
import os
import pathlib
import subprocess
import sys
import threading
import webbrowser
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import doctor

ROOT = doctor.ROOT
DATA = doctor.DATA

LOCK = threading.Lock()          # one write or git operation at a time
MAX_BODY = 1_000_000
MAX_PAYMENT_CENTS = 100_000      # $1000.00 -- anything above is a typo
MAX_LINE_CENTS = 1_000_000
PAGE = "/tools/admin/"


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- small helpers

def norm(text):
    return doctor.normalize_name(text)


def analyse(month):
    return doctor.analyse(month)


def fmt(cents):
    """Integer cents as the ledger writes them: 5.00."""
    return f"{cents // 100}.{cents % 100:02d}"


def short(cents):
    """Cents as people say them in a commit message: 5, 2.5, 2.55."""
    text = fmt(cents)
    return text.rstrip("0").rstrip(".") if "." in text else text


def to_cents(text):
    try:
        return int((Decimal(str(text).strip()) * 100).to_integral_value())
    except (ArithmeticError, ValueError):
        return 0


def need_date(value):
    if not isinstance(value, str) or not doctor.DATE_RE.match(value):
        raise ApiError(f"date {value!r} is not YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise ApiError(f"date {value!r} is not a real date") from None
    return value


def need_month(value):
    if (not isinstance(value, str) or not doctor.MONTH_RE.match(value)
            or not 1 <= int(value[5:]) <= 12):
        raise ApiError(f"month {value!r} is not YYYY-MM")
    return value


def need_cents(value, limit):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ApiError(f"amount {value!r} must be a positive whole number of cents")
    if value > limit:
        raise ApiError(f"amount {fmt(value)} is above the {fmt(limit)} limit")
    return value


def month_text(month):
    ok = doctor.MONTH_RE.match(month) and 1 <= int(month[5:]) <= 12
    return doctor.month_label(month) if ok else month


def month_word(month):
    """"2026-12" -> "december" for a commit subject; an odd month stays as typed."""
    return doctor.MONTHS[int(month[5:7]) - 1].lower() if doctor.valid_month(month) \
        else month


def add_months(month, n):
    index = int(month[:4]) * 12 + int(month[5:]) - 1 + n
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def read_json(name):
    path = DATA / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ApiError(f"data/{name} is missing") from None
    except json.JSONDecodeError as exc:
        raise ApiError(f"data/{name} is not valid JSON ({exc.msg})") from None


def read_csv(name):
    """A ledger CSV as a list of dicts, read the way pantry.js reads it."""
    try:
        with open(DATA / name, newline="", encoding="utf-8") as fh:
            rows = [r for r in csv.reader(fh)
                    if any(c.strip() for c in r) and not r[0].strip().startswith("#")]
    except FileNotFoundError:
        raise ApiError(f"data/{name} is missing") from None
    if not rows:
        return []
    header = [c.strip() for c in rows[0]]
    return [dict(zip(header, (c.strip() for c in r), strict=True))
            for r in rows[1:] if len(r) == len(header)]


def append_rows(name, rows):
    """Append CSV rows to a ledger file, repairing a missing final newline.

    The only way the ledger changes: bytes go on the end, nothing before them is
    touched. csv.writer quotes a description containing a comma -- unquoted, it
    would shift the columns and the expense would silently vanish from the page.
    """
    path = DATA / name
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    data = buf.getvalue().encode("utf-8")
    with open(path, "ab+") as fh:
        end = fh.seek(0, os.SEEK_END)
        if end:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                data = b"\n" + data
        fh.write(data)


def roster_of(cfg):
    roster = []
    for m in cfg.get("members") or []:
        if isinstance(m, dict) and isinstance(m.get("name"), str):
            roster.append({"name": m["name"].strip(), "from": m.get("from", ""),
                           "to": m.get("to", ""),
                           "oneTime": m.get("oneTime") is True})
    return roster


def cuota_cents(cfg):
    return round(Decimal(str(cfg.get("monthlyContribution", 0))) * 100)


# --------------------------------------------------------------------- catalog

def aliases_of(item):
    aliases = item.get("aliases")
    return [a for a in aliases if isinstance(a, str)] \
        if isinstance(aliases, list) else []


def catalog_keys(item):
    return {norm(item["name"])} | {norm(a) for a in aliases_of(item)}


def load_catalog(strict=False):
    """The catalog's items.

    Reading state is tolerant: bad JSON, a wrong top level, or an item without
    a name just means fewer items (tools/doctor.py reports the fault), so the
    page never fails to load over a catalog problem. A write that would save
    the catalog back is strict -- saving only the usable items would silently
    delete the rest.
    """
    if not (DATA / "catalog.json").exists():
        return []
    try:
        data = read_json("catalog.json")
    except ApiError:
        if strict:
            raise
        return []
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        if strict:
            raise ApiError('data/catalog.json must be {"items": [...]} -- fix '
                           "it before editing the catalog here")
        return []
    good = [i for i in items if isinstance(i, dict)
            and isinstance(i.get("name"), str) and i["name"].strip()]
    if strict and len(good) != len(items):
        raise ApiError("data/catalog.json has an item without a name -- fix it "
                       "before editing the catalog here")
    return good


def save_catalog(items):
    """Sorted, one item per line, so a diff of the catalog stays readable."""
    items = sorted(items, key=lambda i: i["name"].casefold())
    body = ",\n".join("    " + json.dumps(i, ensure_ascii=False) for i in items)
    text = '{\n  "items": [\n' + body + ('\n' if body else '') + "  ]\n}\n"
    tmp = DATA / "catalog.json.tmp"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(DATA / "catalog.json")


def catalog_usage(items, expenses):
    """Per item: the latest row's amount and date, and how often it was bought.

    Derived on every call from the ledger -- never stored.
    """
    owner = {}
    for index, item in enumerate(items):
        for key in catalog_keys(item):
            owner.setdefault(key, index)
    usage = [{"lastCents": None, "lastDate": None, "timesBought": 0}
             for _ in items]
    for row in expenses:
        index = owner.get(norm(row.get("description", "")))
        if index is None:
            continue
        u = usage[index]
        u["timesBought"] += 1
        date = row.get("date", "")
        if u["lastDate"] is None or date >= u["lastDate"]:
            u["lastDate"], u["lastCents"] = date, to_cents(row.get("amount", "0"))
    return usage


def item_is_used(item_keys, expenses):
    return any(norm(r.get("description", "")) in item_keys for r in expenses)


def clean_item(payload, categories):
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ApiError("the item needs a name")
    if len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ApiError("the name is too long or has control characters")
    name = " ".join(name.split())
    category = payload.get("category")
    if not isinstance(category, str) or category not in categories:
        raise ApiError(f"category {category!r} is not in data/config.json "
                       f"({', '.join(categories)})")
    iva = payload.get("iva")
    if not isinstance(iva, bool):
        raise ApiError("iva must be true or false")
    raw = payload.get("aliases", [])
    if not isinstance(raw, list) or not all(isinstance(a, str) for a in raw):
        raise ApiError("aliases must be a list of text")
    aliases, seen = [], {norm(name)}
    for alias in (" ".join(a.split()) for a in raw):
        if alias and norm(alias) not in seen:
            seen.add(norm(alias))
            aliases.append(alias)
    return {"name": name, "category": category, "iva": iva, "aliases": aliases}


def post_catalog(payload):
    state_month(payload.get("month"))
    cfg = read_json("config.json")
    item = clean_item(payload, cfg.get("categories", {}))
    items = load_catalog(strict=True)
    expenses = read_csv("expenses.csv")

    original = payload.get("originalName")
    position = None
    if original is not None:
        position = next((i for i, it in enumerate(items)
                         if it["name"] == original), None)
        if position is None:
            raise ApiError(f"there is no catalog item named {original!r}")

    mine = catalog_keys(item)
    for i, other in enumerate(items):
        clash = mine & catalog_keys(other)
        if i != position and clash:
            raise ApiError(f"{min(clash)!r} already belongs to "
                           f"{other['name']!r} -- every spelling points to one item")

    if position is not None:
        # History keeps grouping: any spelling that old rows still use and the
        # edit would drop stays behind as an alias.
        old = items[position]
        for spelling in [old["name"], *aliases_of(old)]:
            key = norm(spelling)
            if key not in mine and item_is_used({key}, expenses):
                item["aliases"].append(spelling)
                mine.add(key)
        items[position] = item
    else:
        items.append(item)
    save_catalog(items)
    return with_state({"item": item, "warnings": []}, payload.get("month"),
                      "the catalog")


def post_catalog_delete(payload):
    state_month(payload.get("month"))
    name = payload.get("name")
    items = load_catalog(strict=True)
    item = next((i for i in items if i["name"] == name), None)
    if item is None:
        raise ApiError(f"there is no catalog item named {name!r}")
    if item_is_used(catalog_keys(item), read_csv("expenses.csv")):
        raise ApiError(f"{name!r} is in past expenses -- the history would stop "
                       "grouping. Rename it or edit its aliases instead.")
    save_catalog([i for i in items if i is not item])
    return with_state({"deleted": name, "warnings": []}, payload.get("month"),
                      "the catalog")


# ---------------------------------------------------------------------- writes

def state_month(value):
    """Refuse a bad month for the state reply before anything is written."""
    return need_month(value) if value else value


def with_state(result, month, what):
    """Attach the fresh state to the result of a write that already happened.

    The file is changed by now. If rebuilding the state fails, an error here
    would make the admin save again and write the rows twice -- so the write is
    reported as done, with a warning and no state, and the page keeps its old one.
    """
    try:
        result["state"] = get_state(month)
    except Exception as exc:                # noqa: BLE001 -- anything, see above
        result["state"] = None
        note = (f"Saved {what}, but the page could not refresh: {exc}. "
                "Reload before saving again.")
        result["warnings"] = [*result["warnings"], note]
    return result


def post_contributions(payload):
    state_month(payload.get("stateMonth"))
    date = need_date(payload.get("date"))
    month = need_month(payload.get("month"))
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ApiError("there is nothing to record")
    if month < date[:7] and doctor.months_between(month, date[:7]) \
            > doctor.LATE_MONTHS_MAX:
        raise ApiError(f"month {month} is more than {doctor.LATE_MONTHS_MAX} "
                       f"months before the date {date} -- tools/doctor.py "
                       "reads that as a typo. A late payment can be up to a "
                       "year behind.")

    cfg = read_json("config.json")
    cuota = cuota_cents(cfg)
    symbol = cfg.get("currencySymbol") or "$"
    active = {norm(n): n for n in
              doctor.active_members(roster_of(cfg), month)}
    paid = {}
    for row in read_csv("contributions.csv"):
        if row.get("month") == month:
            key = norm(row.get("name", ""))
            paid[key] = paid.get(key, 0) + to_cents(row.get("amount", "0"))

    rows, seen, warnings = [], set(), []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ApiError("each entry needs a name and cents")
        if not isinstance(entry.get("name"), str):
            raise ApiError("each entry needs a name (text) and cents")
        key = norm(entry["name"])
        if key == norm(doctor.CORRECTION):
            raise ApiError(f"{doctor.CORRECTION!r} is not a member -- it is the "
                           "name for a row that offsets a mistake, written in "
                           "the CSV by hand")
        if key not in active:
            raise ApiError(f"{entry.get('name')!r} is not an active member for "
                           f"{month} in data/config.json")
        if key in seen:
            raise ApiError(f"{active[key]} appears twice in one request -- "
                           "enter one amount per person")
        seen.add(key)
        cents = need_cents(entry.get("cents"), MAX_PAYMENT_CENTS)
        total = paid.get(key, 0) + cents
        if total > cuota:
            warnings.append(
                f"{active[key]} adds up to {doctor.money(total, symbol)} for "
                f"{month}, more than the {doctor.money(cuota, symbol)} "
                "contribution")
        rows.append([date, active[key], month, fmt(cents)])

    append_rows("contributions.csv", rows)
    return with_state({"written": len(rows), "warnings": warnings},
                      payload.get("stateMonth") or month,
                      f"{len(rows)} row{'s' if len(rows) != 1 else ''}")


def post_expenses(payload):
    state_month(payload.get("stateMonth"))
    date = need_date(payload.get("date"))
    lines = payload.get("lines")
    if not isinstance(lines, list) or not lines:
        raise ApiError("there is nothing to record")
    by_name = {i["name"]: i for i in load_catalog()}
    rows = []
    for line in lines:
        if not isinstance(line, dict):
            raise ApiError("each line needs a name and cents")
        name = line.get("name")
        item = by_name.get(name) if isinstance(name, str) else None
        if item is None:
            raise ApiError(f"{line.get('name')!r} is not in the catalog -- add it "
                           "there first so the history groups under one name")
        if not isinstance(item.get("category"), str):
            raise ApiError(f"{name!r} has no category in data/catalog.json")
        cents = need_cents(line.get("cents"), MAX_LINE_CENTS)
        rows.append([date, item["name"], item["category"], fmt(cents)])
    append_rows("expenses.csv", rows)
    return with_state({"written": len(rows), "warnings": []},
                      payload.get("stateMonth"),
                      f"{len(rows)} row{'s' if len(rows) != 1 else ''}")


# ----------------------------------------------------------------------- state

def git(*args, timeout=30):
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True,
        timeout=timeout, check=False, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})


def dirty_files():
    out = git("status", "--porcelain", "--untracked-files=all", "--", "data/")
    return [{"status": line[:2].strip(), "path": line[3:]}
            for line in out.stdout.splitlines() if line.strip()]


def git_info():
    try:
        branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or None
        ahead = git("rev-list", "--count", "@{u}..HEAD")
        return {"branch": branch, "dirtyFiles": dirty_files(),
                "ahead": int(ahead.stdout) if ahead.returncode == 0 else None}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"branch": None, "dirtyFiles": [], "ahead": None}


def runway(expenses, balance_cents, this_month):
    """Weeks the balance lasts at the recent pace of spending.

    Same formula as the public page: weeks = floor(balance * 52 / (avg * 12)),
    with the average taken over the last three complete months that the ledger
    already covers.
    """
    spent = {}
    for row in expenses:
        month = row.get("date", "")[:7]
        spent[month] = spent.get(month, 0) + to_cents(row.get("amount", "0"))
    first = min(spent, default=None)
    months = [m for m in (add_months(this_month, -k) for k in (3, 2, 1))
              if first and m >= first]
    total = sum(spent.get(m, 0) for m in months)
    if not months or total <= 0:
        return {"avgMonthlyCents": None, "weeks": None, "months": months}
    weeks = max(0, balance_cents * 52 * len(months) // (total * 12))
    return {"avgMonthlyCents": round(total / len(months)), "weeks": weeks,
            "months": months}


def recent_entries(contributions, expenses, symbol_labels, limit=5):
    entries = []
    for order, row in enumerate(contributions):
        advance = row.get("month", "") > row.get("date", "")[:7]
        late = row.get("month", "") < row.get("date", "")[:7]
        name = row.get("name", "")
        entries.append({"kind": "in", "date": row.get("date", ""), "order": order,
                        "title": ("Correction" if name == doctor.CORRECTION
                                  else f"{name} paid in"),
                        "meta": "for " + month_text(row.get("month", ""))
                        + (" · in advance" if advance else "")
                        + (" · late" if late else ""),
                        "cents": to_cents(row.get("amount", "0"))})
    for order, row in enumerate(expenses, start=len(contributions)):
        entries.append({"kind": "out", "date": row.get("date", ""), "order": order,
                        "title": row.get("description", ""),
                        "meta": symbol_labels.get(row.get("category", ""),
                                                  row.get("category", "")),
                        "cents": to_cents(row.get("amount", "0"))})
    entries.sort(key=lambda e: (e["date"], e["order"]), reverse=True)
    for e in entries:
        del e["order"]
    return entries[:limit]


def get_state(month=None):
    month = need_month(month or doctor.current_month())
    cfg = read_json("config.json")
    analysis = analyse(month)
    contributions, expenses = read_csv("contributions.csv"), read_csv("expenses.csv")
    items = load_catalog()
    catalog = [{**item, **use}
               for item, use in zip(items, catalog_usage(items, expenses),
                                    strict=True)]
    categories = cfg.get("categories", {})
    labels = {k: f"{v.get('emoji', '')} {v.get('label', k)}".strip()
              for k, v in categories.items()}
    return {
        "month": month,
        "today": datetime.datetime.now(datetime.UTC).astimezone().date().isoformat(),
        "config": {"fundName": cfg.get("fundName", "Office Pantry"),
                   "monthlyContributionCents": cuota_cents(cfg),
                   "currencySymbol": cfg.get("currencySymbol") or "$",
                   "taxName": cfg.get("taxName", "Tax"),
                   "taxRate": cfg.get("taxRate", 0),
                   "categories": categories},
        "analysis": analysis,
        "catalog": catalog,
        "git": git_info(),
        "runway": runway(expenses, analysis.get("balanceCents", 0),
                         doctor.current_month()),
        "recent": recent_entries(contributions, expenses, labels),
    }


# ------------------------------------------------------------- commit messages

def parse_diff(diff_text):
    """The rows a diff adds to each ledger file, which files it touches, and
    how many existing rows it removes or changes.

    A removed line that is added back unchanged is not a change: appending to a
    file whose last line had no final newline shows up as that line removed and
    re-added.
    """
    plus = {"contributions.csv": [], "expenses.csv": []}
    minus = {name: [] for name in plus}
    touched, current = set(), None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
            name = pathlib.PurePosixPath(current).name if current else None
            if name:
                touched.add(name)
            current = name
        elif line.startswith(("--- ", "diff ")):
            continue
        elif line.startswith("+") and current in plus:
            plus[current].append(line[1:])
        elif line.startswith("-") and current in minus and line[1:].strip():
            minus[current].append(line[1:])

    added, removed = {}, 0
    for name, rows in plus.items():
        gone = collections.Counter(minus[name])
        new = []
        for text in rows:
            if gone[text] > 0:
                gone[text] -= 1
            else:
                new.append(text)
        removed += sum(gone.values())
        added[name] = [[c.strip() for c in row] for row in csv.reader(new)
                       if len(row) == 4 and row[0] != "date"]
    return added, touched, removed


def build_commit_message(diff_text, symbol="$"):
    """A commit message in the style of the history, from the rows a diff adds."""
    added, touched, _ = parse_diff(diff_text)
    groups = []

    pays = {}                                   # month -> [(date, name, cents)]
    fixes = {}                                  # month -> cents, Correction rows
    for date, name, month, amount in added["contributions.csv"]:
        if name == doctor.CORRECTION:
            fixes[month] = fixes.get(month, 0) + to_cents(amount)
        else:
            pays.setdefault(month, []).append((date, name, to_cents(amount)))
    for month in sorted(fixes):
        label = month_word(month)
        groups.append(f"correction({label}): {fmt(fixes[month])}")
    for month in sorted(pays):
        people = {}
        for _, name, cents in pays[month]:
            people[name] = people.get(name, 0) + cents
        ahead = all(month > date[:7] for date, _, _ in pays[month])
        late = all(month < date[:7] for date, _, _ in pays[month])
        amounts = set(people.values())
        if len(amounts) == 1:
            names = ", ".join(people)
            cents = amounts.pop()
            what = f"{names} paid {short(cents)}" + (" each"
                                                     if len(people) > 1 else "")
        else:
            what = ", ".join(f"{n} {short(c)}" for n, c in people.items())
        label = month_word(month)
        groups.append(f"paid({label}): {what}" + (" in advance" if ahead else "")
                      + (" late" if late else ""))

    buys = {}                                   # date -> [(description, cat, cents)]
    for date, description, category, amount in added["expenses.csv"]:
        buys.setdefault(date, []).append((description, category, to_cents(amount)))
    for date in sorted(buys):
        spend = {}
        for _, category, cents in buys[date]:
            spend[category] = spend.get(category, 0) + cents
        cats = ", ".join(sorted(spend, key=lambda c: -spend[c]))
        rows = buys[date]
        if len(rows) <= 3:
            names = ", ".join(dict.fromkeys(d for d, _, _ in rows))
            groups.append(f"bought({cats}): {names} on {date}")
        else:
            total = sum(c for _, _, c in rows)
            groups.append(f"bought({cats}): {len(rows)} items, "
                          f"{doctor.money(total, symbol)} on {date}")

    if "catalog.json" in touched:
        groups.append("catalog: update items")
    if "config.json" in touched:
        groups.append("config: update settings")
    if not groups:
        return ""
    if len(groups) == 1:
        return groups[0]
    return groups[0] + "\n\n" + "\n".join(groups[1:])


def get_diff(_=None):
    tracked = git("diff", "HEAD", "--", "data/").stdout
    untracked = git("ls-files", "--others", "--exclude-standard", "--",
                    "data/").stdout.split()
    parts = [tracked]
    for path in untracked:
        # --no-index exits 1 when the files differ, which here is the point.
        parts.append(git("diff", "--no-index", "--", os.devnull, path).stdout)
    diff = "".join(parts)
    cfg = read_json("config.json")
    return {"diff": diff, "untracked": untracked,
            "rewrites": parse_diff(diff)[2],
            "suggestedMessage": build_commit_message(
                diff, cfg.get("currencySymbol") or "$")}


# ------------------------------------------------------------------ git actions

def post_commit(payload):
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        raise ApiError("the commit needs a message")
    if not dirty_files():
        raise ApiError("there is nothing to commit under data/")
    analysis = analyse(doctor.current_month())
    if not analysis.get("ok"):
        raise ApiError("the ledger has errors -- fix them first: "
                       + "; ".join(analysis.get("errors", [])))
    rewrites = get_diff()["rewrites"]
    if rewrites:
        raise ApiError(f"{rewrites} existing ledger row(s) were changed or "
                       "removed. The ledger is append-only: add a correcting row "
                       "instead, or discard the change.")
    for args in (["add", "data/"], ["commit", "-m", message.strip(), "--", "data/"]):
        done = git(*args)
        if done.returncode:
            raise ApiError((done.stderr or done.stdout).strip() or "git failed")
    short_hash = git("rev-parse", "--short", "HEAD").stdout.strip()
    return {"output": done.stdout.strip(), "hash": short_hash,
            "state": get_state(payload.get("month"))}


def post_push(_):
    upstream = git("rev-parse", "--abbrev-ref", "@{u}").returncode == 0
    args = ["push"] if upstream else ["push", "-u", "origin", "HEAD"]
    try:
        done = git(*args, timeout=90)
    except subprocess.TimeoutExpired:
        raise ApiError("git push timed out after 90 seconds") from None
    return {"code": done.returncode, "stdout": done.stdout, "stderr": done.stderr,
            "branch": git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip(),
            "state": get_state()}


def post_discard(payload):
    if payload.get("confirm") != "discard":
        raise ApiError('type "discard" to confirm')
    done = git("restore", "--staged", "--worktree", "--", "data/")
    if done.returncode:
        raise ApiError(done.stderr.strip() or "nothing tracked to restore")
    return {"untrackedKept": git("ls-files", "--others", "--exclude-standard",
                                 "--", "data/").stdout.split(),
            "state": get_state()}


GET_ROUTES = {
    "/api/state": lambda q: get_state((q.get("month") or [None])[0]),
    "/api/diff": lambda q: get_diff(),
}
POST_ROUTES = {
    "/api/contributions": post_contributions,
    "/api/expenses": post_expenses,
    "/api/catalog": post_catalog,
    "/api/catalog/delete": post_catalog_delete,
    "/api/commit": post_commit,
    "/api/push": post_push,
    "/api/discard": post_discard,
}


# ------------------------------------------------------------------------ HTTP

TEXT_TYPES = {".html": "text/html", ".js": "text/javascript",
              ".css": "text/css", ".json": "application/json",
              ".csv": "text/csv", ".md": "text/plain", ".svg": "image/svg+xml"}


class Handler(BaseHTTPRequestHandler):
    server_version = "PantryAdmin"

    def log_message(self, _format, *args):     # the terminal is for the admin
        if self.path.startswith("/api/") and self.command == "POST":
            sys.stderr.write(f"{self.command} {self.path} -> {args[1]}\n")

    # -- responses

    def send_bytes(self, status, body, ctype, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_bytes(status, body, "application/json; charset=utf-8")

    # -- guards

    def host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host", "").lower() in (
            f"127.0.0.1:{port}", f"localhost:{port}")

    def guard(self, post):
        if not self.host_ok():
            return "unexpected Host header"
        if post:
            if self.headers.get("X-Pantry") != "1":
                return "missing X-Pantry header"
            if not self.headers.get("Content-Type", "").lower().startswith(
                    "application/json"):
                return "content type must be application/json"
        return None

    # -- verbs

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/":
            self.send_bytes(302, b"", "text/plain", [("Location", PAGE)])
        elif url.path.startswith("/api/"):
            self.api(url, post=False)
        else:
            self.static(url.path)

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path.startswith("/api/"):
            self.api(url, post=True)
        else:
            self.send_json(404, {"error": "not found"})

    def api(self, url, post):
        problem = self.guard(post)
        if problem:
            return self.send_json(403, {"error": problem})
        if post and url.path.rstrip("/") == "/api/shutdown":
            return self.shutdown_server()
        routes = POST_ROUTES if post else GET_ROUTES
        route = routes.get(url.path.rstrip("/"))
        if route is None:
            return self.send_json(404, {"error": f"no such endpoint {url.path}"})
        try:
            if post:
                size = int(self.headers.get("Content-Length") or 0)
                if size > MAX_BODY:
                    raise ApiError("request body is too large", 413)
                payload = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(payload, dict):
                    raise ApiError("the request body must be a JSON object")
                argument = payload
            else:
                argument = parse_qs(url.query)
            with LOCK:
                result = route(argument)
            self.send_json(200, result)
        except ApiError as exc:
            self.send_json(exc.status, {"error": str(exc)})
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            self.send_json(400, {"error": f"bad request: {exc}"})
        except subprocess.TimeoutExpired:
            self.send_json(500, {"error": "git took too long"})
        except Exception as exc:  # noqa: BLE001 -- a bug here must still answer in JSON
            self.send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def shutdown_server(self):
        """Answer, then stop serve_forever -- never in the middle of a write."""
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                return self.send_json(413, {"error": "request body is too large"})
            self.rfile.read(size)
        except ValueError as exc:
            return self.send_json(400, {"error": f"bad request: {exc}"})
        with LOCK:
            self.send_json(200, {"ok": True})
            # shutdown() blocks until serve_forever returns, so it needs its own thread
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def static(self, url_path):
        parts = [unquote(p) for p in url_path.split("/") if p]
        if any(p.startswith(".") or "/" in p or "\\" in p or "\0" in p
               for p in parts):
            return self.send_json(403, {"error": "forbidden"})
        root = ROOT.resolve()
        target = root.joinpath(*parts).resolve()
        if target != root and root not in target.parents:
            return self.send_json(403, {"error": "forbidden"})
        if target.is_dir():
            if not url_path.endswith("/"):
                return self.send_bytes(302, b"", "text/plain",
                                       [("Location", url_path + "/")])
            target = target / "index.html"
        if not target.is_file():
            return self.send_json(404, {"error": "not found"})
        ctype = TEXT_TYPES.get(target.suffix.lower()) or \
            mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith(("text/", "application/json")):
            ctype += "; charset=utf-8"
        self.send_bytes(200, target.read_bytes(), ctype)


def make_server(port=8765):
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Local command center for the Office Pantry admin.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true",
                        help="do not open the page in a browser")
    args = parser.parse_args(argv)

    try:
        server = make_server(args.port)
    except OSError as exc:
        print(f"Cannot listen on 127.0.0.1:{args.port}: {exc}", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{server.server_address[1]}{PAGE}"
    print(f"Office Pantry command center: {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    print("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
