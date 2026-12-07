import os
import tempfile
import unittest
from datetime import datetime, date

from counter_pos import config, core, db
from counter_pos.money import allocate, round_half_up


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        config.OUTBOX_DIR = os.path.join(self.tmp, "outbox")
        self.conn = db.connect(":memory:")
        self.now = datetime(2026, 12, 7, 10, 0)   # Monday
        core.clock = lambda: self.now
        self.s = core.new_sale(self.conn)["id"]

    def tearDown(self):
        core.clock = core._now
        self.conn.close()

    def add(self, sku, **kw):
        return core.add_line(self.conn, self.s, sku, **kw)


class MoneyTests(unittest.TestCase):
    def test_round_half_up(self):
        self.assertEqual(round_half_up(5, 10), 1)
        self.assertEqual(round_half_up(4, 10), 0)
        self.assertEqual(round_half_up(15, 10), 2)   # not banker's rounding

    def test_allocate_exact(self):
        parts = allocate(100, [1, 1, 1])
        self.assertEqual(sum(parts), 100)
        self.assertEqual(sorted(parts), [33, 33, 34])
        self.assertEqual(allocate(0, [5, 5]), [0, 0])


class TaxTests(Base):
    def test_wi_example_rate_is_5_5(self):
        self.assertEqual(config.TAX_RATE_BP, 550)

    def test_tax_on_taxable_only(self):
        self.add("AMMO-9-115-50")       # 16.99 taxable
        s = self.add("SVC-BGFEE")       # 10.00 non-taxable pass-through
        self.assertEqual(s["subtotal_cents"], 2699)
        self.assertEqual(s["taxable_cents"], 1699)
        self.assertEqual(s["tax_cents"], 93)   # 16.99 * 5.5% = 0.93445
        self.assertEqual(s["total_cents"], 2792)

    def test_tax_after_discounts(self):
        s = self.add("ACC-OPTIC-RD")    # 229.99
        line = s["lines"][0]["id"]
        s = core.set_line_discount(self.conn, self.s, line, "pct", 1000)   # 10% -> 23.00
        self.assertEqual(s["discount_cents"], 2300)
        self.assertEqual(s["tax_cents"], round_half_up(20699 * 550, 10000))
        s = core.set_cart_discount(self.conn, self.s, "amt", 699)
        self.assertEqual(s["subtotal_cents"], 20000)
        self.assertEqual(s["tax_cents"], 1100)
        self.assertEqual(s["total_cents"], 21100)

    def test_discount_capped(self):
        s = self.add("ACC-TARGETS")
        s = core.set_cart_discount(self.conn, self.s, "amt", 99999)
        self.assertEqual(s["total_cents"], 0)
        with self.assertRaises(core.PosError):
            core.set_cart_discount(self.conn, self.s, "pct", 20000)


class CartTests(Base):
    def test_merge_qty_and_stock_limit(self):
        self.add("AMMO-22-40-500", qty=10)
        s = self.add("AMMO-22-40-500", qty=2)
        self.assertEqual(len(s["lines"]), 1)
        self.assertEqual(s["lines"][0]["qty"], 12)
        with self.assertRaises(core.PosError):
            self.add("AMMO-22-40-500")

    def test_serial_reserved_and_released(self):
        s = self.add("LG-SHOT-12")
        self.assertEqual(s["lines"][0]["serial"], "TEST-SG12-0001")
        with self.assertRaises(core.PosError):
            self.add("LG-SHOT-12")          # only one unit
        core.remove_line(self.conn, self.s, s["lines"][0]["id"])
        st = self.conn.execute("SELECT status FROM serial_items WHERE serial='TEST-SG12-0001'").fetchone()[0]
        self.assertEqual(st, "in_stock")

    def test_upc_and_serial_lookup(self):
        self.assertEqual(core.product_by_upc(self.conn, "000000400014")["sku"], "HG-9C-15")
        self.assertEqual(core.search_products(self.conn, "TEST-LWR-0002")[0]["sku"], "FR-AR15-LWR")
        with self.assertRaises(core.PosError):
            core.product_by_upc(self.conn, "999999999999")

    def test_cart_locked_after_payment(self):
        self.add("ACC-TARGETS")
        core.add_tender(self.conn, self.s, "cash", tendered_cents=100)
        with self.assertRaises(core.PosError):
            self.add("ACC-TARGETS")


class TenderTests(Base):
    def test_cash_change(self):
        self.add("ACC-CLEAN-KIT")          # 29.99 + 1.65 tax = 31.64
        s = core.add_tender(self.conn, self.s, "cash", tendered_cents=4000)
        self.assertEqual(s["total_cents"], 3164)
        self.assertEqual(s["change_cents"], 836)
        self.assertEqual(s["due_cents"], 0)
        self.assertTrue(s["can_complete"])

    def test_split_tender(self):
        self.add("ACC-OPTIC-RD")           # 229.99 + 12.65 = 242.64
        core.add_tender(self.conn, self.s, "cash", tendered_cents=10000)
        s = core.add_tender(self.conn, self.s, "card_present", amount_cents=14264)
        self.assertEqual(s["paid_cents"], 24264)
        self.assertEqual(s["due_cents"], 0)
        s = core.complete_sale(self.conn, self.s)
        self.assertEqual(s["status"], "completed")

    def test_card_decline_and_overcharge(self):
        self.add("ACC-TARGETS")
        with self.assertRaises(core.PosError) as e:
            core.add_tender(self.conn, self.s, "card_present", test_result="decline")
        self.assertEqual(e.exception.code, 402)
        s = core.get_sale(self.conn, self.s)
        self.assertEqual(s["paid_cents"], 0)
        with self.assertRaises(core.PosError):
            core.add_tender(self.conn, self.s, "card_keyed", amount_cents=s["total_cents"] + 1)

    def test_live_card_mode_refused(self):
        self.add("ACC-TARGETS")
        old = config.CARD_TEST_MODE
        config.CARD_TEST_MODE = False
        try:
            with self.assertRaises(core.PosError) as e:
                core.add_tender(self.conn, self.s, "card_present")
            self.assertEqual(e.exception.code, 501)
        finally:
            config.CARD_TEST_MODE = old

    def test_complete_requires_payment(self):
        self.add("ACC-TARGETS")
        with self.assertRaises(core.PosError):
            core.complete_sale(self.conn, self.s)


class GateTests(Base):
    def pay(self):
        return core.add_tender(self.conn, self.s, "card_present")

    def test_check_systems(self):
        s = self.add("LG-AR15-16"); s = self.add("HG-9C-15"); s = self.add("FR-AR15-LWR"); s = self.add("NFA-CAN-9")
        systems = {l["category"]: l["gate"]["check_system"] for l in s["lines"]}
        self.assertEqual(systems, {"long_gun": "NICS", "handgun": "STATE", "frame_receiver": "NICS", "nfa": "NFA_FORM4"})
        ages = {l["category"]: l["gate"]["min_age"] for l in s["lines"]}
        self.assertEqual(ages["long_gun"], 18)
        self.assertEqual(ages["handgun"], 21)

    def test_paid_firearm_sale_is_held_until_cleared(self):
        s = self.add("HG-9C-15")
        lid = s["lines"][0]["id"]
        s = self.pay()
        self.assertEqual(s["status"], "held")
        self.assertEqual(s["tenders"][0]["status"], "authorized")   # auth-only: not charged
        self.assertEqual(s["captured_cents"], 0)
        self.assertFalse(s["can_complete"])
        with self.assertRaises(core.PosError):
            core.complete_sale(self.conn, self.s)
        base = {"form_4473_done": True, "id_verified": True, "age_ok": True,
                "check_initiated_date": "2026-12-07", "transaction_number": "C123"}
        s = core.update_gate(self.conn, self.s, lid, {**base, "result": "proceed"})
        self.assertIn("Enter the WI DOJ approval #", s["lines"][0]["gate"]["blockers"])
        s = core.update_gate(self.conn, self.s, lid, {"approval_number": "A456"})
        self.assertTrue(s["gates_clear"])
        self.assertEqual(s["status"], "held")      # held is sticky until released
        self.assertTrue(s["can_complete"])
        s = core.complete_sale(self.conn, self.s)
        self.assertEqual(s["status"], "completed")
        self.assertEqual([t["status"] for t in s["tenders"]], ["approved"])   # captured on release
        self.assertEqual(s["captured_cents"], s["total_cents"])
        st = self.conn.execute("SELECT status FROM serial_items WHERE serial=?", (s["lines"][0]["serial"],)).fetchone()[0]
        self.assertEqual(st, "sold")
        drafts = os.listdir(config.OUTBOX_DIR)
        self.assertEqual(len(drafts), 1)
        self.assertIn("book-draft", drafts[0])

    def test_handgun_further_review_blocks(self):
        lid = self.add("HG-22-REV")["lines"][0]["id"]
        s = core.update_gate(self.conn, self.s, lid, {"form_4473_done": 1, "id_verified": 1, "age_ok": 1,
                             "check_initiated_date": "2026-11-01", "transaction_number": "C1", "result": "delayed"})
        self.assertFalse(s["gates_clear"])   # handguns never auto-release on delay

    def test_nics_delay_three_business_days(self):
        lid = self.add("LG-SHOT-12")["lines"][0]["id"]
        f = {"form_4473_done": 1, "id_verified": 1, "age_ok": 1, "check_initiated_date": "2026-12-04",  # Friday
             "transaction_number": "NTN1", "result": "delayed"}
        s = core.update_gate(self.conn, self.s, lid, f)       # today Mon 12/7
        g = s["lines"][0]["gate"]
        self.assertFalse(g["cleared"])
        self.assertEqual(g["earliest_transfer"], "2026-12-09")  # Mon, Tue, Wed
        self.now = datetime(2026, 12, 9, 9, 0)
        self.assertTrue(core.get_sale(self.conn, self.s)["gates_clear"])

    def test_denied_blocks(self):
        lid = self.add("FR-AR15-LWR")["lines"][0]["id"]
        s = core.update_gate(self.conn, self.s, lid, {"form_4473_done": 1, "id_verified": 1, "age_ok": 1,
                             "check_initiated_date": "2026-12-07", "transaction_number": "N", "result": "denied"})
        self.assertTrue(any("DENIED" in b for b in s["lines"][0]["gate"]["blockers"]))

    def test_stale_check(self):
        lid = self.add("LG-BOLT-308")["lines"][0]["id"]
        s = core.update_gate(self.conn, self.s, lid, {"form_4473_done": 1, "id_verified": 1, "age_ok": 1,
                             "check_initiated_date": "2026-10-01", "transaction_number": "N", "result": "proceed"})
        self.assertFalse(s["gates_clear"])

    def test_nfa_needs_form4(self):
        lid = self.add("NFA-CAN-556")["lines"][0]["id"]
        s = core.update_gate(self.conn, self.s, lid, {"form_4473_done": 1, "id_verified": 1, "age_ok": 1})
        self.assertFalse(s["gates_clear"])
        s = core.update_gate(self.conn, self.s, lid, {"form4_approved": 1})
        self.assertTrue(s["gates_clear"])

    def test_void_releases_serial_and_tenders(self):
        self.add("HG-9C-15")
        self.pay()
        s = core.void_sale(self.conn, self.s)
        self.assertEqual(s["status"], "voided")
        self.assertEqual(s["paid_cents"], 0)
        n = self.conn.execute("SELECT COUNT(*) FROM serial_items WHERE sku='HG-9C-15' AND status='in_stock'").fetchone()[0]
        self.assertEqual(n, 3)


class ReceiptAndEodTests(Base):
    def test_receipt_branding_from_config(self):
        self.add("ACC-TARGETS")
        core.add_tender(self.conn, self.s, "cash", tendered_cents=2000)
        s = core.complete_sale(self.conn, self.s)
        html = core.receipt_html(s)
        self.assertIn("Example Firearms", html)
        self.assertIn("TEST MODE", html)
        self.assertIn("Anytown, WI", html)
        self.assertIn(config.RECEIPT_FOOTER, html)
        r = core.queue_receipt(self.conn, self.s, "email")
        self.assertTrue(os.path.exists(r["path"]))

    def test_eod_and_z(self):
        self.add("ACC-TARGETS")                        # 8.99 + .49 = 9.48
        core.add_tender(self.conn, self.s, "cash", tendered_cents=1000)
        core.complete_sale(self.conn, self.s)
        s2 = core.new_sale(self.conn)["id"]
        core.add_line(self.conn, s2, "LG-AR15-16")      # held
        core.add_tender(self.conn, s2, "card_present")
        s3 = core.new_sale(self.conn)["id"]
        core.add_line(self.conn, s3, "ACC-EARPRO")
        core.void_sale(self.conn, s3)
        rep = core.eod_report(self.conn, counted_cash_cents=948)
        self.assertEqual(rep["sales_completed"], 1)
        self.assertEqual(rep["sales_held"], 1)
        self.assertEqual(rep["sales_voided"], 1)
        self.assertEqual(rep["tax_cents"], 49)
        self.assertEqual(rep["tenders"]["cash"], 948)
        self.assertEqual(rep["held_auth_cents"], 52999 + round_half_up(52999 * 550, 10000))   # authorized, not charged
        self.assertEqual(rep["held_cash_cents"], 0)
        self.assertEqual(rep["tenders"]["card_present"], 0)           # nothing captured on the held sale
        self.assertEqual(rep["accounting_preview"]["uncaptured_card_authorizations_not_booked"], rep["held_auth_cents"] / 100)
        self.assertEqual(rep["over_short_cents"], 0)
        self.assertEqual(rep["accounting_preview"]["sales_receipt"]["sales_tax"], 0.49)
        z = core.close_day(self.conn, counted_cash_cents=948)
        self.assertTrue(z["closed"])
        with self.assertRaises(core.PosError):
            core.close_day(self.conn)
        with self.assertRaises(core.PosError):
            core.new_sale(self.conn)

    def test_close_blocked_by_open_sale(self):
        self.add("ACC-TARGETS")
        with self.assertRaises(core.PosError):
            core.close_day(self.conn)


class CardPathTests(Base):
    def test_present_and_keyed_capture_immediately_on_normal_sale(self):
        self.add("ACC-TARGETS")
        s = core.add_tender(self.conn, self.s, "card_present", amount_cents=500)
        s = core.add_tender(self.conn, self.s, "card_keyed")
        self.assertEqual([t["type"] for t in s["tenders"]], ["card_present", "card_keyed"])
        self.assertTrue(all(t["status"] == "approved" for t in s["tenders"]))
        self.assertEqual(s["due_cents"], 0)

    def test_reader_error_falls_back_to_keyed(self):
        self.add("ACC-TARGETS")
        with self.assertRaises(core.PosError) as e:
            core.add_tender(self.conn, self.s, "card_present", test_result="reader_error")
        self.assertEqual(e.exception.code, 503)
        self.assertEqual(core.get_sale(self.conn, self.s)["tenders"], [])      # no transaction was created
        s = core.add_tender(self.conn, self.s, "card_keyed")
        self.assertEqual(s["due_cents"], 0)

    def test_no_card_data_columns(self):
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(tenders)")}
        self.assertFalse(cols & {"pan", "card_number", "cvv", "exp", "name", "zip"})

    def test_cash_on_held_sale_is_captured_card_is_auth(self):
        lid = self.add("HG-9C-15")["lines"][0]["id"]
        s = core.add_tender(self.conn, self.s, "cash", tendered_cents=20000)
        s = core.add_tender(self.conn, self.s, "card_keyed")
        kinds = {t["type"]: t["status"] for t in s["tenders"]}
        self.assertEqual(kinds, {"cash": "approved", "card_keyed": "authorized"})
        self.assertEqual(s["status"], "held")


class AuthExpiryTests(Base):
    def held_sale(self):
        self.add("HG-9C-15")
        return core.add_tender(self.conn, self.s, "card_present")

    def clear_gate(self, lid):
        core.update_gate(self.conn, self.s, lid, {"form_4473_done": 1, "id_verified": 1, "age_ok": 1,
                         "check_initiated_date": self.now.date().isoformat(), "transaction_number": "C1",
                         "result": "proceed", "approval_number": "A1"})

    def test_auth_lifetime_is_30_days(self):
        s = self.held_sale()
        t = s["tenders"][0]
        self.assertEqual(config.AUTH_LIFE_DAYS, 30)
        self.assertEqual(core._parse(t["auth_expires_at"]) - core._parse(t["auth_at"]), __import__("datetime").timedelta(days=30))

    def test_states_ok_expiring_critical_expired(self):
        from datetime import timedelta
        self.held_sale()
        base = self.now
        def state_at(days):
            self.now = base + timedelta(days=days)
            return core.get_sale(self.conn, self.s)["tenders"][0]
        self.assertEqual(state_at(10)["auth"]["state"], "ok")
        self.assertEqual(state_at(22.5)["auth"]["state"], "expiring")     # 6.5d to the 29-day deadline
        self.assertEqual(state_at(27.5)["auth"]["state"], "critical")
        self.assertEqual(state_at(29.1)["status"], "expired")              # past our 1-day safety margin

    def test_auth_report_lists_only_attention_and_sorts(self):
        from datetime import timedelta
        self.held_sale()
        self.assertEqual(core.auth_report(self.conn), [])                 # fresh auth: nothing to warn about
        self.now += timedelta(days=24)
        rep = core.auth_report(self.conn)
        self.assertEqual(len(rep), 1)
        self.assertEqual(rep[0]["state"], "expiring")
        self.assertEqual(len(core.auth_report(self.conn, only_attention=False)), 1)
        self.now += timedelta(days=6)
        rep = core.auth_report(self.conn)
        self.assertEqual(rep[0]["state"], "expired")
        self.assertIn("Re-authorize", rep[0]["action"])

    def test_expired_auth_no_longer_counts_and_blocks_release(self):
        from datetime import timedelta
        lid = self.add("HG-9C-15")["lines"][0]["id"]
        core.add_tender(self.conn, self.s, "card_present")
        self.clear_gate(lid)
        self.now += timedelta(days=30)
        s = core.get_sale(self.conn, self.s)
        self.assertEqual(s["paid_cents"], 0)
        self.assertEqual(s["expired_auth_cents"], s["total_cents"])
        self.assertEqual(s["status"], "held")
        self.assertFalse(s["can_complete"])
        with self.assertRaises(core.PosError) as e:
            core.complete_sale(self.conn, self.s)
        self.assertIn("expired", str(e.exception))
        row = self.conn.execute("SELECT status FROM tenders").fetchone()[0]
        self.assertEqual(row, "expired")                                  # swept to the database

    def test_reauthorize_replaces_old_and_resets_clock(self):
        from datetime import timedelta
        lid = self.add("HG-9C-15")["lines"][0]["id"]
        s = core.add_tender(self.conn, self.s, "card_present")
        old = s["tenders"][0]["id"]
        self.now += timedelta(days=25)
        s = core.reauth_tender(self.conn, self.s, old, "card_keyed")
        by = {t["id"]: t for t in s["tenders"]}
        self.assertEqual(by[old]["status"], "voided")
        new = [t for t in s["tenders"] if t["id"] != old and t["status"] == "authorized"][0]
        self.assertEqual(new["auth"]["state"], "ok")
        self.assertEqual(s["paid_cents"], s["total_cents"])               # counted once, not twice
        self.assertEqual(s["due_cents"], 0)
        self.clear_gate(lid)
        s = core.complete_sale(self.conn, self.s)
        self.assertEqual(s["captured_cents"], s["total_cents"])

    def test_reauthorize_after_expiry(self):
        from datetime import timedelta
        self.held_sale()
        tid = self.conn.execute("SELECT id FROM tenders").fetchone()[0]
        self.now += timedelta(days=31)
        s = core.reauth_tender(self.conn, self.s, tid)
        self.assertEqual(s["paid_cents"], s["total_cents"])
        self.assertEqual(s["expired_auth_cents"], 0)

    def test_failed_reauth_leaves_old_auth_alone(self):
        s = self.held_sale()
        tid = s["tenders"][0]["id"]
        with self.assertRaises(core.PosError):
            core.reauth_tender(self.conn, self.s, tid, "card_present", "decline")
        s = core.get_sale(self.conn, self.s)
        self.assertEqual(self.conn.execute("SELECT status FROM tenders WHERE id=?", (tid,)).fetchone()[0], "authorized")
        self.assertEqual(s["paid_cents"], s["total_cents"])

    def test_void_auth_then_pay_another_way(self):
        s = self.held_sale()
        tid = s["tenders"][0]["id"]
        out = core.void_auth(self.conn, self.s, tid)
        self.assertEqual(out["paid_cents"], 0)
        self.assertIn("bank", out["note"])
        with self.assertRaises(core.PosError):
            core.void_auth(self.conn, self.s, tid)                       # already voided
        out = core.add_tender(self.conn, self.s, "cash", tendered_cents=out["due_cents"])
        self.assertEqual(out["due_cents"], 0)

    def test_capture_failure_keeps_sale_held(self):
        lid = self.add("HG-9C-15")["lines"][0]["id"]
        core.add_tender(self.conn, self.s, "card_present")
        self.clear_gate(lid)
        with self.assertRaises(core.PosError) as e:
            core.complete_sale(self.conn, self.s, capture_result="fail")
        self.assertEqual(e.exception.code, 402)
        s = core.get_sale(self.conn, self.s)
        self.assertEqual(s["status"], "held")
        self.assertEqual(s["captured_cents"], 0)
        self.assertEqual(s["expired_auth_cents"], s["total_cents"])
        for k in ("serial",):
            st = self.conn.execute("SELECT status FROM serial_items WHERE serial=?", (s["lines"][0]["serial"],)).fetchone()[0]
            self.assertEqual(st, "reserved")                              # gun not released

    def test_void_sale_voids_auths(self):
        self.held_sale()
        s = core.void_sale(self.conn, self.s)
        self.assertEqual(s["tenders"][0]["status"], "voided")
        self.assertIn("authorization", s["note"].lower())
        self.assertEqual(core.auth_report(self.conn, only_attention=False), [])

    def test_receipt_says_authorized_not_charged(self):
        self.held_sale()
        html = core.receipt_html(core.get_sale(self.conn, self.s))
        self.assertIn("AUTHORIZED, not charged", html)
        self.assertIn("ON HOLD", html)

    def test_eod_does_not_count_auth_as_card_sales(self):
        self.held_sale()
        rep = core.eod_report(self.conn)
        self.assertEqual(rep["tenders"]["card_present"], 0)
        self.assertGreater(rep["held_auth_cents"], 0)


if __name__ == "__main__":
    unittest.main()
