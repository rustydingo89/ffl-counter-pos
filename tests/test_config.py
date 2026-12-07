"""Shop config: loading, validation, and state rules driving the firearm checklist."""
import ast
import copy
import json
import os
import tempfile
import unittest
from datetime import datetime

from counter_pos import config, core, db

ROOT = config.ROOT
EXAMPLES = [os.path.join(ROOT, "config", "shop.example.json")] + sorted(
    os.path.join(ROOT, "config", "examples", f) for f in os.listdir(os.path.join(ROOT, "config", "examples")))



def raw_example():
    with open(EXAMPLES[0]) as f:
        return json.load(f)


class UsingConfig(unittest.TestCase):
    """Apply a different config for one test, then put the WI example back."""
    cfg_file = None

    def setUp(self):
        self.saved = copy.deepcopy(config.SETTINGS)
        if self.cfg_file:
            config.apply(config.load(os.path.join(ROOT, "config", "examples", self.cfg_file)))
        self.tmp = tempfile.mkdtemp()
        config.OUTBOX_DIR = os.path.join(self.tmp, "outbox")
        self.conn = db.connect(":memory:")
        self.now = datetime(2026, 12, 7, 10, 0)   # Monday
        core.clock = lambda: self.now
        self.s = core.new_sale(self.conn)["id"]

    def tearDown(self):
        config.apply(self.saved)
        core.clock = core._now
        self.conn.close()

    def gate(self, sku, **fields):
        lid = core.add_line(self.conn, self.s, sku)["lines"][-1]["id"]
        base = {"form_4473_done": 1, "id_verified": 1, "age_ok": 1}
        base.update(fields)
        return core.update_gate(self.conn, self.s, lid, base)["lines"][-1]["gate"]


class LoadAndValidate(unittest.TestCase):
    def test_every_shipped_example_loads(self):
        for p in EXAMPLES:
            with self.subTest(p=os.path.basename(p)):
                cfg = config.load(p)
                self.assertTrue(cfg["shop"]["name"])
                self.assertEqual(cfg["state_rules"]["check_system"]["nfa"], "NFA_FORM4")

    def test_wi_is_the_default_example(self):
        self.assertEqual(config.RULES["state"], "WI")
        self.assertEqual(config.TAX_RATE_BP, 550)
        self.assertEqual(config.SHOP_NAME, "Example Firearms")
        self.assertEqual(config.RULES["check_system"]["handgun"], "STATE")

    def test_tax_rate_is_sum_of_components(self):
        raw = raw_example()
        raw["tax"]["components"] = [{"name": "A", "rate_bp": 400}, {"name": "B", "rate_bp": 125},
                                    {"name": "C", "rate_bp": 0}]
        raw["tax"].pop("label")
        cfg = config.validate(raw)
        self.assertEqual(cfg["tax"]["rate_bp"], 525)
        self.assertEqual(cfg["tax"]["label"], "A 4% + B 1.25% + C 0%")

    def test_bad_configs_give_plain_errors(self):
        cases = [
            (lambda r: r["shop"].pop("name"), "shop.name"),
            (lambda r: r["tax"].update(components=[]), "tax.components"),
            (lambda r: r["tax"]["components"].append({"name": "x", "rate_bp": -1}), "rate_bp"),
            (lambda r: r["tax"]["components"].append({"name": "x", "rate_bp": "5"}), "rate_bp"),
            (lambda r: r["tax"].update(components=[{"name": "a", "rate_bp": 2000}, {"name": "b", "rate_bp": 2000}]), "30%"),
            (lambda r: r["state_rules"]["check_system"].update(handgun="WI_DOJ"), "check_system.handgun"),
            (lambda r: r["state_rules"]["check_system"].update(nfa="NICS"), "NFA_FORM4"),
            (lambda r: r["state_rules"].pop("state_check"), "state_check.name"),
            (lambda r: r["state_rules"]["min_age"].update(handgun=16), "handgun"),
            (lambda r: r["state_rules"].pop("state"), "state_rules.state"),
            (lambda r: r["cards"].update(auth_life_days=0), "auth_life_days"),
        ]
        for mutate, needle in cases:
            raw = raw_example()
            mutate(raw)
            with self.subTest(needle=needle):
                with self.assertRaises(config.ConfigError) as cm:
                    config.validate(raw)
                self.assertIn(needle, str(cm.exception))

    def test_load_reports_file_problems(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("{not json")
        with self.assertRaises(config.ConfigError) as cm:
            config.load(f.name)
        self.assertIn("not valid JSON", str(cm.exception))
        with self.assertRaises(config.ConfigError):
            config.load(f.name + ".missing")

    def test_pos_config_env_wins(self):
        self.assertTrue(config.config_path().endswith("shop.example.json"))
        old = os.environ.get("POS_CONFIG")
        os.environ["POS_CONFIG"] = "/tmp/elsewhere.json"
        try:
            self.assertEqual(config.config_path(), "/tmp/elsewhere.json")
        finally:
            os.environ["POS_CONFIG"] = old

    def test_disclaimer_says_dealer_is_responsible(self):
        self.assertIn("Not legal or compliance advice", config.DISCLAIMER)
        for word in ("4473", "NICS", "state"):
            self.assertIn(word, config.DISCLAIMER)


class WisconsinRules(UsingConfig):
    def test_state_check_needs_approval_number(self):
        g = self.gate("HG-9C-15", check_initiated_date="2026-12-07", transaction_number="C1", result="proceed")
        self.assertEqual(g["check_system"], "STATE")
        self.assertIn("Enter the WI DOJ approval #", g["blockers"])

    def test_state_delay_never_auto_releases(self):
        g = self.gate("HG-9C-15", check_initiated_date="2026-11-20", transaction_number="C1", result="delayed")
        self.assertFalse(g["cleared"])
        self.assertTrue(any("wait for a final approval" in b for b in g["blockers"]))


class NicsOnlyState(UsingConfig):
    cfg_file = "nics-only.json"

    def test_handgun_goes_through_nics(self):
        g = self.gate("HG-9C-15", check_initiated_date="2026-12-07", transaction_number="NTN9", result="proceed")
        self.assertEqual(g["check_system"], "NICS")
        self.assertTrue(g["cleared"])     # no state approval number needed

    def test_handgun_nics_delay_uses_business_days(self):
        g = self.gate("HG-9C-15", check_initiated_date="2026-12-04", transaction_number="NTN9", result="delayed")
        self.assertEqual(g["earliest_transfer"], "2026-12-09")
        self.assertFalse(g["cleared"])

    def test_tax_uses_this_config(self):
        s = core.add_line(self.conn, self.s, "AMMO-9-115-50")   # $16.99 at 7%
        self.assertEqual(s["tax_rate_bp"], 700)
        self.assertEqual(s["tax_cents"], 119)


class StateWithWaitingPeriod(UsingConfig):
    cfg_file = "state-poc-waiting-period.json"

    def test_waiting_period_blocks_until_day_n(self):
        g = self.gate("LG-SHOT-12", check_initiated_date="2026-12-01", transaction_number="S1",
                      result="proceed", approval_number="A1")
        self.assertFalse(g["cleared"])
        self.assertEqual(g["earliest_transfer"], "2026-12-11")
        self.assertTrue(any("YY waiting period" in b for b in g["blockers"]))
        self.now = datetime(2026, 12, 11, 9, 0)
        sale = core.get_sale(self.conn, self.s)
        self.assertTrue(sale["lines"][-1]["gate"]["cleared"])

    def test_min_age_from_config(self):
        g = self.gate("LG-SHOT-12")
        self.assertEqual(g["min_age"], 21)


class NoNetworkCode(unittest.TestCase):
    """The core never imports anything that can talk to a processor, a book or an accounting system."""
    BANNED = {"urllib", "http", "socket", "ssl", "requests", "smtplib", "ftplib", "httpx", "aiohttp"}

    def test_core_modules_import_no_network_libraries(self):
        for mod in ("core.py", "db.py", "config.py", "money.py", "auth.py"):
            with open(os.path.join(ROOT, "counter_pos", mod)) as f:
                tree = ast.parse(f.read())
            names = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names |= {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    names.add(node.module.split(".")[0])
            with self.subTest(mod=mod):
                self.assertFalse(names & self.BANNED, names & self.BANNED)

    def test_server_only_uses_http_server(self):
        with open(os.path.join(ROOT, "counter_pos", "server.py")) as f:
            src = f.read()
        for bad in ("urlopen", "http.client", "requests", "smtplib", "socket.create_connection"):
            self.assertNotIn(bad, src)
