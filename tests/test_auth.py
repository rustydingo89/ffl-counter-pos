"""PIN login, roles, and the HTTP API with auth on."""
import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.request
import urllib.error

from counter_pos import auth as authmod, config, server


class AuthUnit(unittest.TestCase):
    def test_pin_file_created_600_and_valid(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "owner.pin")
        self.assertTrue(authmod.ensure_pin_file(p))
        self.assertFalse(authmod.ensure_pin_file(p))               # never overwrites
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        pin = authmod.load_pin(p)
        self.assertEqual(len(pin), 6)
        self.assertTrue(pin.isdigit())

    def test_login_lockout_and_idle(self):
        t = [1000.0]
        a = authmod.Auth({"owner": "123456"}, {"owner"}, idle_seconds=60, clock=lambda: t[0])
        for _ in range(authmod.MAX_FAILS):
            self.assertIsNone(a.login("000000")[0])
        res, err = a.login("123456")                                 # right PIN is refused while locked
        self.assertIsNone(res)
        self.assertIn("Too many", err)
        t[0] += authmod.LOCKOUT_SECONDS + 1
        res, err = a.login("123456")
        self.assertEqual(res["role"], "owner")
        self.assertIsNotNone(a.check(res["token"]))
        t[0] += 61
        self.assertIsNone(a.check(res["token"]))                     # idle lock

    def test_clerk_disabled_even_with_pin(self):
        a = authmod.Auth({"owner": "123456", "clerk": "654321"}, {"owner"})
        self.assertIsNone(a.login("654321")[0])
        self.assertEqual(config.ENABLED_ROLES, {"owner"})

    def test_clerk_permissions_defined(self):
        self.assertTrue(authmod.can("owner", "close_day"))
        self.assertTrue(authmod.can("clerk", "tender"))
        for perm in ("close_day", "void_paid", "discount", "settings"):
            self.assertFalse(authmod.can("clerk", perm))
        self.assertFalse(authmod.can("ghost", "sell"))


class HttpBase(unittest.TestCase):
    ENABLED = {"owner"}
    PINS = {"owner": "424242", "clerk": "135790"}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        config.OUTBOX_DIR = os.path.join(cls.tmp, "outbox")
        a = authmod.Auth(cls.PINS, cls.ENABLED, idle_seconds=900)
        cls.srv, cls.dbconn = server.make_server("127.0.0.1", 0, os.path.join(cls.tmp, "t.sqlite3"), auth=a)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.dbconn.close()

    def call(self, method, path, body=None, cookie=None, csrf=True):
        h = {"Content-Type": "application/json"}
        if csrf:
            h["X-Requested-With"] = "counter-pos"
        if cookie:
            h["Cookie"] = cookie
        req = urllib.request.Request(self.base + path, method=method, headers=h,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req) as r:
                raw = r.read()
                ck = r.headers.get("Set-Cookie")
                ct = r.headers["Content-Type"]
                return r.status, (json.loads(raw) if ct.startswith("application/json") else raw.decode()), ck
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), None

    def login(self, pin):
        code, body, ck = self.call("POST", "/api/login", {"pin": pin})
        return code, body, (ck.split(";")[0] if ck else None)


class OwnerPinHttp(HttpBase):
    def test_everything_needs_pin(self):
        for m, p in (("GET", "/api/products"), ("POST", "/api/sales"), ("GET", "/api/eod"), ("GET", "/api/auths"),
                     ("GET", "/receipt/1")):
            code, body, _ = self.call(m, p)
            self.assertEqual(code, 401, p)
        code, page, _ = self.call("GET", "/")
        self.assertEqual(code, 200)                               # login page is public, holds no data
        self.assertNotIn("000000", page)

    def test_wrong_pin_and_csrf(self):
        code, body, ck = self.login("999999")
        self.assertEqual(code, 401)
        self.assertIsNone(ck)
        code, _, _ = self.call("POST", "/api/login", {"pin": "424242"}, csrf=False)
        self.assertEqual(code, 403)

    def test_login_cookie_flags_and_full_held_flow(self):
        code, body, cookie = self.login("424242")
        self.assertEqual(code, 200)
        self.assertEqual(body["role"], "owner")
        raw = urllib.request.Request(self.base + "/api/login", method="POST", data=b'{"pin":"424242"}',
                                     headers={"X-Requested-With": "counter-pos", "X-Forwarded-Proto": "https"})
        with urllib.request.urlopen(raw) as r:
            sc = r.headers["Set-Cookie"]
        for flag in ("HttpOnly", "SameSite=Strict", "Secure"):
            self.assertIn(flag, sc)
        code, s, _ = self.call("POST", "/api/sales", cookie=cookie)
        sid = s["id"]
        code, s, _ = self.call("POST", f"/api/sales/{sid}/lines", {"sku": "HG-22-REV"}, cookie)
        lid = s["lines"][0]["id"]
        code, s, _ = self.call("POST", f"/api/sales/{sid}/tenders", {"type": "card_present"}, cookie)
        self.assertEqual(s["tenders"][0]["status"], "authorized")
        self.assertEqual(s["status"], "held")
        code, a, _ = self.call("GET", "/api/auths?all=1", cookie=cookie)
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["state"], "ok")
        code, s, _ = self.call("POST", f"/api/sales/{sid}/tenders/{s['tenders'][0]['id']}/reauth",
                               {"entry": "card_keyed"}, cookie)
        self.assertEqual(code, 200)
        code, e, _ = self.call("POST", f"/api/sales/{sid}/complete", cookie=cookie)
        self.assertEqual(code, 409)                                # gate not cleared
        self.call("POST", f"/api/sales/{sid}/gate/{lid}", {"form_4473_done": 1, "id_verified": 1, "age_ok": 1,
                  "check_initiated_date": config and __import__("counter_pos.core", fromlist=["x"]).today().isoformat(),
                  "transaction_number": "C9", "result": "proceed", "approval_number": "A9"}, cookie)
        code, s, _ = self.call("POST", f"/api/sales/{sid}/complete", cookie=cookie)
        self.assertEqual(s["status"], "completed")
        self.assertEqual(s["captured_cents"], s["total_cents"])
        code, _, _ = self.call("POST", "/api/logout", cookie=cookie)
        code, _, _ = self.call("GET", "/api/products", cookie=cookie)
        self.assertEqual(code, 401)

    def test_host_allowlist(self):
        config.ALLOW_HOSTS = {"pos.example.internal"}
        try:
            for host, code in (("evil.example.com", 421), ("pos.example.internal", 200), ("127.0.0.1:1", 200)):
                req = urllib.request.Request(self.base + "/api/config", headers={"Host": host})
                try:
                    with urllib.request.urlopen(req) as r:
                        got = r.status
                except urllib.error.HTTPError as e:
                    got = e.code
                self.assertEqual(got, code, host)
        finally:
            config.ALLOW_HOSTS = set()

    def test_clerk_cannot_log_in(self):
        code, body, ck = self.login("135790")
        self.assertEqual(code, 401)


class ClerkLimitsHttp(HttpBase):
    """Clerk role enabled only inside this test to prove the code path still enforces limits."""
    ENABLED = {"owner", "clerk"}

    def test_clerk_limits(self):
        code, _, cookie = self.login("135790")
        self.assertEqual(code, 200)
        _, s, _ = self.call("POST", "/api/sales", cookie=cookie)
        sid = s["id"]
        self.call("POST", f"/api/sales/{sid}/lines", {"sku": "ACC-TARGETS"}, cookie)
        code, e, _ = self.call("POST", f"/api/sales/{sid}/discount", {"type": "pct", "value": 2500}, cookie)
        self.assertEqual(code, 403)
        code, _, _ = self.call("POST", f"/api/sales/{sid}/discount", {"type": "pct", "value": 500}, cookie)
        self.assertEqual(code, 200)
        self.call("POST", f"/api/sales/{sid}/tenders", {"type": "cash", "tendered_cents": 5000}, cookie)
        code, e, _ = self.call("POST", f"/api/sales/{sid}/void", cookie=cookie)
        self.assertEqual(code, 403)                               # no voids after payment
        code, e, _ = self.call("POST", "/api/eod/close", {}, cookie)
        self.assertEqual(code, 403)


if __name__ == "__main__":
    unittest.main()
