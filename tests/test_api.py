"""End-to-end over HTTP against a throwaway DB."""
import json
import os
import tempfile
import threading
import unittest
import urllib.request
import urllib.error

from counter_pos import config, server


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        config.OUTBOX_DIR = os.path.join(cls.tmp, "outbox")
        cls.srv, cls.dbconn = server.make_server("127.0.0.1", 0, os.path.join(cls.tmp, "t.sqlite3"), auth=None)   # auth off: covered in test_auth
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.dbconn.close()

    def call(self, method, path, body=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if r.headers["Content-Type"].startswith("application/json") else raw.decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_flow(self):
        code, page = self.call("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn("Example Firearms", page)
        code, cfg = self.call("GET", "/api/config")
        self.assertTrue(cfg["card_test_mode"])
        code, p = self.call("GET", "/api/products/upc/000000200010")
        self.assertEqual(p["sku"], "AMMO-9-115-50")
        _, s = self.call("POST", "/api/sales")
        sid = s["id"]
        _, s = self.call("POST", f"/api/sales/{sid}/lines", {"sku": "AMMO-9-115-50", "qty": 2})
        self.assertEqual(s["subtotal_cents"], 3398)
        code, s = self.call("POST", f"/api/sales/{sid}/tenders", {"type": "cash", "tendered_cents": 5000})
        self.assertEqual(code, 200)
        code, s = self.call("POST", f"/api/sales/{sid}/complete")
        self.assertEqual(s["status"], "completed")
        code, html = self.call("GET", f"/receipt/{sid}")
        self.assertIn("Thank you for shopping with Example Firearms", html)
        code, eod = self.call("GET", "/api/eod")
        self.assertGreaterEqual(eod["sales_completed"], 1)

    def test_branding_and_disclaimer(self):
        code, page = self.call("GET", "/")
        self.assertNotIn("{{", page)                       # every placeholder filled
        self.assertIn('<span class="logo">EF</span>', page)
        self.assertIn("Not legal or compliance advice", page)
        code, cfg = self.call("GET", "/api/config")
        self.assertEqual(cfg["state"], "WI")
        self.assertEqual(cfg["tax_rate_bp"], 550)
        self.assertEqual(cfg["state_check"]["name"], "WI DOJ Handgun Hotline")
        self.assertIn("dealer is responsible", cfg["disclaimer"])

    def test_brand_escapes_html(self):
        old = server.config.SHOP_NAME
        server.config.SHOP_NAME = "A&B <Guns>"
        try:
            out = server._brand(b"{{SHOP_NAME}}|{{SHOP_INITIALS}}").decode()
        finally:
            server.config.SHOP_NAME = old
        self.assertEqual(out, "A&amp;B &lt;Guns&gt;|ABG")

    def test_errors(self):
        code, e = self.call("GET", "/api/products/upc/123456789012")
        self.assertEqual(code, 404)
        code, e = self.call("POST", "/api/sales/99999/complete")
        self.assertEqual(code, 404)
        code, e = self.call("GET", "/../counter_pos/config.py")
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
