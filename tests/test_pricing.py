import json
import unittest
from datetime import date, datetime

from ccsl import attribution, cache, checks, invoices as inv, plan_history, refresh, rules
from tests.helpers import Sandbox
from tests.test_sources import PROFILE, usage

# Last real invoice 12 Sep, so its span of 30 days ends with 11 Oct.
INVOICES = [{"date": "2026-08-12", "amount": 107.10, "plan": "Max 5x"},
            {"date": "2026-09-12", "amount": 214.20, "plan": "Max 20x"}]
PRICES = {"Max 5x": 90, "Max 20x": 180}
ULTRA = (date(2026, 11, 27), ("Ultra", "Max 20x"))


def pricing(history=None, prices=None, vat=19.0):
    return inv.Pricing(PRICES if prices is None else prices, vat, history)


class TestFeeForDay(unittest.TestCase):
    def test_days_an_invoice_covers_keep_the_invoice(self):
        fee, priced = inv.fee_for_day(date(2026, 9, 20), INVOICES, pricing())
        self.assertFalse(priced)
        self.assertAlmostEqual(fee, 214.20 / 30)

    def test_day_after_the_span_uses_price_with_tax_over_days_of_month(self):
        fee, priced = inv.fee_for_day(date(2026, 10, 12), INVOICES, pricing())
        self.assertTrue(priced)
        self.assertAlmostEqual(fee, 180 * 1.19 / 31)           # October has 31 days
        fee, _ = inv.fee_for_day(date(2026, 11, 5), INVOICES, pricing())
        self.assertAlmostEqual(fee, 180 * 1.19 / 30)

    def test_a_whole_month_adds_up_to_the_monthly_price(self):
        total = sum(inv.fee_for_day(date(2026, 11, d), INVOICES, pricing())[0]
                    for d in range(1, 31))
        self.assertAlmostEqual(total, 214.20)

    def test_newest_invoice_gives_the_plan_when_nothing_is_noted(self):
        # The invoice says Max 20x, the table has no "Ultra": still found.
        fee, priced = inv.fee_for_day(date(2026, 11, 5), INVOICES, pricing())
        self.assertTrue(priced)
        self.assertAlmostEqual(fee, 214.20 / 30)

    def test_plan_is_found_under_its_shown_name_or_its_tier(self):
        by_name = pricing([ULTRA], prices={"Ultra": 100})
        by_tier = pricing([ULTRA], prices={"Max 20x": 100})
        for p in (by_name, by_tier):
            fee, priced = inv.fee_for_day(date(2026, 12, 1), INVOICES, p)
            self.assertTrue(priced)
            self.assertAlmostEqual(fee, 119 / 31)

    def test_a_switch_back_does_not_reprice_the_months_before(self):
        history = [(date(2026, 11, 27), ("Ultra", "Max 20x")),
                   (date(2026, 12, 20), ("Max", "Max 5x"))]    # label "Max" has no price
        p = pricing(history)
        before = inv.fee_for_day(date(2026, 12, 19), INVOICES, p)[0]
        after = inv.fee_for_day(date(2026, 12, 20), INVOICES, p)[0]
        self.assertAlmostEqual(before, 180 * 1.19 / 31)
        self.assertAlmostEqual(after, 90 * 1.19 / 31)
        self.assertAlmostEqual(inv.fee_for_day(date(2026, 10, 20), INVOICES, p)[0],
                               180 * 1.19 / 31)

    def test_a_real_invoice_ends_the_pricing(self):
        invoices = INVOICES + [{"date": "2026-11-12", "amount": 200.0, "plan": "Max 20x"}]
        fee, priced = inv.fee_for_day(date(2026, 11, 20), invoices, pricing())
        self.assertFalse(priced)
        self.assertAlmostEqual(fee, 200.0 / 30)

    def test_without_a_price_for_the_plan_the_invoice_carries_on(self):
        for p in (None, pricing(prices={}), pricing(prices={"Pro": 18})):
            fee, priced = inv.fee_for_day(date(2026, 11, 5), INVOICES, p)
            self.assertFalse(priced)
            self.assertAlmostEqual(fee, 214.20 / 30)

    def test_no_invoice_at_all_stays_free(self):
        self.assertEqual(inv.fee_for_day(date(2026, 11, 5), [], pricing()), (0.0, False))

    def test_unusable_prices_are_ignored(self):
        p = pricing(prices={"Max 20x": -5, "Max 5x": "x", "Pro": True}, vat=500)
        self.assertFalse(p)


class TestPlanHistory(Sandbox):
    PLAN = {"name": "Ultra plan", "tier": "default_claude_max_20x", "kind": "max"}

    def test_names_of_an_ultra_plan_keep_the_tier_name(self):
        self.assertEqual(plan_history.names_of(self.PLAN), ("Ultra", "Max 20x"))
        self.assertEqual(plan_history.names_of(
            {"name": "Max plan", "tier": "default_claude_max_5x", "kind": "max"}),
            ("Max", "Max 5x"))          # the server's label wins, the tier stays beside it
        self.assertEqual(plan_history.names_of(
            {"name": None, "tier": "default_claude_max_5x", "kind": "max"}), ("Max 5x", None))
        self.assertIsNone(plan_history.names_of({}))
        self.assertIsNone(plan_history.names_of(None))

    def test_note_writes_changes_only(self):
        path = self.root / "h.json"
        self.assertTrue(plan_history.note(self.PLAN, date(2026, 11, 27), path=path))
        self.assertFalse(plan_history.note(self.PLAN, date(2026, 11, 28), path=path))
        small = {"name": "Max plan", "tier": "default_claude_max_5x", "kind": "max"}
        self.assertTrue(plan_history.note(small, date(2026, 12, 20), path=path))
        self.assertEqual(plan_history.load(path), [
            (date(2026, 11, 27), ("Ultra", "Max 20x")), (date(2026, 12, 20), ("Max", "Max 5x"))])

    def test_two_changes_on_one_day_keep_the_later(self):
        path = self.root / "h.json"
        small = {"name": "Max plan", "tier": "default_claude_max_5x", "kind": "max"}
        plan_history.note(small, date(2026, 12, 1), path=path)
        plan_history.note(self.PLAN, date(2026, 12, 1), path=path)
        self.assertEqual(plan_history.load(path), [(date(2026, 12, 1), ("Ultra", "Max 20x"))])

    def test_a_broken_file_is_empty_and_note_does_not_raise(self):
        path = self.root / "h.json"
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(plan_history.load(path), [])
        self.assertTrue(plan_history.note(self.PLAN, date(2026, 11, 27), path=path))
        self.assertFalse(plan_history.note("kaputt", path=self.root / "x" / "y.json"))

    def test_refresh_notes_the_plan_next_to_plan_json(self):
        refresh.run_once(cache.default_path(), "t", fetch=usage,
                         fetch_profile=lambda t, timeout=10: PROFILE)
        names = [n for _, n in plan_history.load(self.data / "plan-history.json")]
        self.assertEqual(names, [("Ultra", "Max 20x")])


class TestPricingInTheReport(Sandbox):
    def setUp(self):
        super().setUp()
        self.app = self.repo("app")
        self.ctx = rules.Context([])

    def record(self, day, usd):
        ms = int(datetime(day.year, day.month, day.day, 12).timestamp() * 1000)
        return {"session": "s" + day.isoformat(), "start_ms": ms, "usd": usd, "api_ms": 3_600_000,
                "cwd": {self.app: 1}}

    def test_evaluate_reports_how_much_comes_from_prices(self):
        records = [self.record(date(2026, 9, 20), 10), self.record(date(2026, 11, 2), 10)]
        result = attribution.evaluate(records, self.ctx, INVOICES, pricing=pricing())
        sub = result["subscription"]
        # Every day from 20 Sep to 2 Nov counts; only days after 11 Oct are priced.
        self.assertGreater(sub["from_prices"], 0)
        priced_days = (date(2026, 11, 2) - date(2026, 10, 12)).days + 1
        self.assertLess(sub["from_prices"], priced_days * 180 * 1.19 / 30 + 1)
        self.assertLess(sub["from_prices"], sub["paid"])

    def test_without_pricing_nothing_changes(self):
        records = [self.record(date(2026, 11, 2), 10)]
        sub = attribution.evaluate(records, self.ctx, INVOICES)["subscription"]
        self.assertEqual(sub["from_prices"], 0)
        self.assertAlmostEqual(sub["paid"], 214.20 / 30)

    def test_an_old_invoice_with_prices_is_no_warning(self):
        result = {"subscription": {"paid": 300, "assigned": 300, "unused": 0, "from_prices": 80}}
        findings = checks.run(result, INVOICES, today=date(2026, 11, 27), currency="EUR")
        invoice_finding = [f for f in findings if "Last subscription invoice" in f["text"]][0]
        self.assertTrue(invoice_finding["ok"])
        self.assertIn("plan price", invoice_finding["text"])

    def test_an_old_invoice_without_prices_stays_a_warning(self):
        result = {"subscription": {"paid": 300, "assigned": 300, "unused": 0}}
        findings = checks.run(result, INVOICES, today=date(2026, 11, 27), currency="EUR")
        invoice_finding = [f for f in findings if "Last subscription invoice" in f["text"]][0]
        self.assertFalse(invoice_finding["ok"])


class TestPriceFile(Sandbox):
    def test_load_pricing_reads_prices_tax_and_history(self):
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "invoices.json").write_text(json.dumps(
            {"currency": "EUR", "vat_percent": 19, "prices": PRICES, "invoices": INVOICES}),
            encoding="utf-8")
        plan_history.note({"name": "Ultra plan", "tier": "default_claude_max_20x"},
                          date(2026, 11, 27))
        p = inv.load_pricing()
        self.assertEqual(p.prices, {"Max 5x": 90.0, "Max 20x": 180.0})
        self.assertAlmostEqual(p.fee(date(2026, 12, 1)), 180 * 1.19 / 31)

    def test_a_missing_file_means_no_prices(self):
        self.assertFalse(inv.load_pricing())

    def test_save_keeps_prices_and_tax(self):
        self.data.mkdir(parents=True, exist_ok=True)
        path = self.data / "invoices.json"
        path.write_text(json.dumps({"currency": "EUR", "vat_percent": 19, "prices": PRICES,
                                    "invoices": []}), encoding="utf-8")
        inv.save(INVOICES, "EUR")
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["prices"], PRICES)
        self.assertEqual(saved["vat_percent"], 19)
        self.assertEqual(len(saved["invoices"]), 2)


if __name__ == "__main__":
    unittest.main()
