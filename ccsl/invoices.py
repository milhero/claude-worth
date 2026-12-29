"""Spread the subscription fee over projects, day by day.

The basis are the real invoices, not an assumed monthly price. Every invoice
covers the time until the next one, and its amount is fixed. That keeps
prorated amounts right when a plan changes mid-month, and a moved billing
day is no trouble.

Days without work carry their fee as unused. That is on purpose: spreading
the fee over active days only would hide exactly the question whether the
plan is worth it.

File format (invoices.json):

    {"currency": "EUR",
     "invoices": [{"date": "2026-01-24", "amount": 21.42, "plan": "Pro"},
                  {"date": "2026-02-02", "amount": 5.00, "kind": "extra"}]}

"kind": "extra" marks a one-off purchase (extra usage) instead of a
subscription invoice. "months": 12 marks one that pays for a year ahead.

Days after the newest invoice's span have no invoice yet. If the file has
plan prices, those days are priced from the plan that was in force, so the
balance keeps up with a plan change without typing in every invoice:

    {"currency": "EUR", "vat_percent": 19,
     "prices": {"Max 5x": 90, "Max 20x": 180},
     "invoices": [...]}

"prices" are per month and before tax, "vat_percent" is added on top. A plan
is looked up under the name the server shows ("Ultra") and under its tier
("Max 20x"). A real invoice always wins over a price.
"""

import calendar
import json
import re
from datetime import date, timedelta
from pathlib import Path

from . import paths, plan_history

# The newest invoice has no successor, so its span is unknown; a usual
# billing month is assumed. The gap before it is no predictor, because
# exactly there sit the prorated invoices of a plan change.
OPEN_SPAN_DAYS = 30


def default_path(env=None):
    return paths.data_file("invoices.json", env)


def as_date(value):
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    try:
        y, m, d = (int(x) for x in value.strip().split("-"))
        return date(y, m, d)
    except (ValueError, TypeError):
        return None


def canonical_plan(name):
    """A plan name in the spelling the rates use ("Max 20x", "Pro").

    Invoices are also written by hand. "Claude Max (20x)" or "claude pro"
    must count as the plan they name, or the rate of an unmeasured plan
    cannot be derived from a measured one. Anything else stays as written.
    """
    if not isinstance(name, str) or not name.strip():
        return None
    text = re.sub(r"claude|plan|abo|subscription", " ", name.lower())
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    compact = text.replace(" ", "")
    if "20x" in compact or compact.startswith("max20"):
        return "Max 20x"
    if "5x" in compact or compact.startswith("max5"):
        return "Max 5x"
    named = {"pro": "Pro", "team": "Team", "teams": "Team", "free": "Free", "ultra": "Ultra"}
    return named.get(text, name)


def _span(day, months):
    """Days an invoice pays for, while no later one says so."""
    if not isinstance(months, int) or isinstance(months, bool) or months < 2:
        return OPEN_SPAN_DAYS
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    last = calendar.monthrange(year, month)[1]
    return (date(year, month, min(day.day, last)) - day).days


def _entries(invoices, kind=None):
    """Valid entries sorted by date, optionally of one kind only.

    Without a kind in the entry it counts as a subscription invoice, the
    usual case.
    """
    valid = []
    for entry in invoices or []:
        if not isinstance(entry, dict):
            continue
        day = as_date(entry.get("date"))
        amount = entry.get("amount")
        if day is None or not isinstance(amount, (int, float)) or isinstance(amount, bool):
            continue
        own = entry.get("kind") or "subscription"
        if kind is not None and own != kind:
            continue
        valid.append((day, float(amount), canonical_plan(entry.get("plan")),
                      _span(day, entry.get("months"))))
    valid.sort(key=lambda e: e[0])
    return valid


def ordered(invoices):
    """Subscription invoices only, one per date. Extras cover no span.

    Two invoices on the same day (an upgrade and the monthly one) are added
    up. Otherwise the first would cover zero days and its amount would drop
    out of every daily fee.
    """
    merged = []
    for day, amount, plan, span in _entries(invoices, kind="subscription"):
        if merged and merged[-1][0] == day:
            merged[-1] = (day, merged[-1][1] + amount, plan or merged[-1][2],
                          max(span, merged[-1][3]))
        else:
            merged.append((day, amount, plan, span))
    return merged


def extras_total(invoices, start=None, end=None):
    """Sum of one-off purchases in the period. They pay for usage, not time,
    so they are not spread over days."""
    total = 0.0
    for day, amount, *_ in _entries(invoices, kind="extra"):
        if start and day < start:
            continue
        if end and day > end:
            continue
        total += amount
    return total


def _covering(day, merged):
    """The invoice covering this day, with its length in days."""
    for i, (when, amount, plan, span) in enumerate(merged):
        if when > day:
            break
        nxt = merged[i + 1][0] if i + 1 < len(merged) else None
        length = (nxt - when).days if nxt else span
        if nxt is not None and day >= nxt:
            continue
        return amount, max(1, length), plan
    return None, 0, None


def daily_fee(day, invoices):
    """The part of the invoice that falls on this day."""
    amount, length, _ = _covering(day, ordered(invoices))
    if amount is None or not length:
        return 0.0
    return amount / length


def paid_until(invoices):
    """(date, days it pays for) of the newest subscription invoice, or None."""
    merged = ordered(invoices)
    return (merged[-1][0], merged[-1][3]) if merged else None


def plan_on(day, invoices):
    """Name of the plan in force on this day, or None."""
    return _covering(day, ordered(invoices))[2]


def _number(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value) if ok else None


class Pricing:
    """What a day without an invoice costs.

    The monthly price of the plan in force on that day, with tax, spread over
    the days of that month. Which plan was in force comes from the changes the
    status line noted; before the first note it is the plan of the newest
    invoice, because nothing says it changed since.

    Every login has its own subscription. Once logins are told apart, a day
    costs the sum of those that were running: a subscription keeps being
    billed while someone works with the other login.
    """

    def __init__(self, prices=None, vat_percent=0.0, history=None, accounts=None):
        self.prices = {}
        for name, value in (prices or {}).items():
            key, amount = canonical_plan(name), _number(value)
            if key and amount and amount > 0:
                self.prices[key] = amount
        self.vat = vat_percent if 0 <= vat_percent < 100 else 0.0
        self.history = self._timeline(history)
        self.accounts = [(self._timeline(entry["changes"]), entry["seen"])
                         for entry in (accounts or {}).values() if entry.get("changes")]

    @staticmethod
    def _timeline(changes):
        return sorted(((day, tuple(canonical_plan(n) for n in names if n))
                       for day, names in changes or []), key=lambda e: e[0])

    def __bool__(self):
        return bool(self.prices)

    def _running(self, day):
        """The plan names of every login's subscription on this day.

        A login counts from its first day until a billing month after it was
        last seen. After a longer break the one used last still counts.
        """
        begun = [(changes, seen) for changes, seen in self.accounts if changes[0][0] <= day]
        if not begun:
            return []
        running = [c for c, seen in begun if day <= seen + timedelta(days=OPEN_SPAN_DAYS)]
        running = running or [max(begun, key=lambda b: b[1])[0]]
        return [[names for when, names in c if when <= day][-1] for c in running]

    def _names_on(self, day, newest_plan):
        """Names the plan on this day goes by, most specific first."""
        known = [names for when, names in self.history if when <= day]
        if known:
            return known[-1]
        if newest_plan:
            return (newest_plan,)
        return self.history[0][1] if self.history else ()

    def fee(self, day, newest_plan=None):
        """The fee of this day, or None when no price is known for its plan."""
        plans = self._running(day) or [self._names_on(day, newest_plan)]
        known = [next((self.prices[n] for n in names if n in self.prices), None)
                 for names in plans]
        known = [price for price in known if price]
        if not known:
            return None
        month = sum(known) * (1 + self.vat / 100)
        return month / calendar.monthrange(day.year, day.month)[1]


def fee_for_day(day, invoices, pricing=None):
    """(fee, from_price): the fee of this day and whether a price made it.

    A day an invoice covers costs what the invoice says. Only days after the
    newest invoice's span fall back to the plan price. Without a price for the
    plan, the newest invoice carries on as before.
    """
    merged = ordered(invoices)
    if pricing and merged and day >= merged[-1][0] + timedelta(days=merged[-1][3]):
        fee = pricing.fee(day, canonical_plan(merged[-1][2]))
        if fee is not None:
            return fee, True
    amount, length, _ = _covering(day, merged)
    if amount is None or not length:
        return 0.0, False
    return amount / length, False


def spread(shares, fee):
    """Spread a daily fee. Returns (per project, unused rest)."""
    total = sum(v for v in (shares or {}).values() if isinstance(v, (int, float)))
    if total <= 0:
        return {}, fee
    return {name: fee * value / total for name, value in shares.items()}, 0.0


def load(path=None, env=None):
    """(invoices, currency). No file means no subscription share, not an error."""
    target = Path(path) if path else default_path(env)
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except Exception:
        return [], None
    if isinstance(data, list):
        return [e for e in data if isinstance(e, dict) and e.get("date")], None
    if not isinstance(data, dict):
        return [], None
    currency = data.get("currency") if isinstance(data.get("currency"), str) else None
    raw = data.get("invoices")
    if not isinstance(raw, list):
        return [], currency
    return [e for e in raw if isinstance(e, dict) and e.get("date")], currency


def load_pricing(path=None, env=None):
    """The price table of invoices.json plus the plan changes noted so far."""
    target = Path(path) if path else default_path(env)
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    prices = data.get("prices") if isinstance(data.get("prices"), dict) else {}
    return Pricing(prices, _number(data.get("vat_percent")) or 0.0, plan_history.load(env=env),
                   plan_history.load_accounts(env=env))


def save(invoices, currency, path=None, env=None):
    """Writes the invoices. Prices and tax rate already in the file stay."""
    target = Path(path) if path else default_path(env)
    content = {"currency": currency}
    try:
        old = json.loads(target.read_text(encoding="utf-8-sig"))
    except Exception:
        old = None
    if isinstance(old, dict):
        content.update({k: old[k] for k in ("vat_percent", "prices") if k in old})
    content["invoices"] = sorted(invoices, key=lambda e: str(e.get("date")))
    paths.write_atomic(target, json.dumps(content, indent=2, ensure_ascii=False) + "\n")
