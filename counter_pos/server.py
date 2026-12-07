"""Tiny stdlib HTTP server for ffl-counter-pos. Binds to 127.0.0.1 by default.

Every /api route except login/session/config needs an owner PIN session (cookie). Static files are public
(they hold no data). No network calls leave this process.
"""
import html
import json
import os
import re
import threading
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from . import auth as authmod, config, core, db

STATIC = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript", ".css": "text/css",
         ".svg": "image/svg+xml", ".png": "image/png", ".json": "application/json"}
COOKIE = "pos_sess"
ROUTES = []


def route(method, pattern, perm=None, public=False):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn, perm, public))
        return fn
    return deco


I = lambda m, n=1: int(m.group(n))


@route("GET", r"/api/config", public=True)
def _cfg(c, m, q, b, ses):
    rules = config.RULES
    return {"shop": config.SHOP_NAME, "city": config.SHOP_CITY, "tax_rate_bp": config.TAX_RATE_BP,
            "tax_label": config.TAX_LABEL, "tax_components": config.TAX_COMPONENTS,
            "card_test_mode": config.CARD_TEST_MODE, "today": core.today().isoformat(),
            "auth_life_days": config.AUTH_LIFE_DAYS, "auth_warn_days": config.AUTH_WARN_DAYS,
            "state": rules["state"], "check_system": rules["check_system"], "min_age": rules["min_age"],
            "state_check": rules["state_check"], "waiting_period_days": rules["waiting_period_days"],
            "disclaimer": config.DISCLAIMER}

@route("GET", r"/api/products", "sell")
def _search(c, m, q, b, ses):
    return core.search_products(c, q.get("q", [""])[0])

@route("GET", r"/api/products/upc/(\d+)", "sell")
def _upc(c, m, q, b, ses):
    return core.product_by_upc(c, m.group(1))

@route("POST", r"/api/sales", "sell")
def _new(c, m, q, b, ses):
    return core.new_sale(c)

@route("GET", r"/api/sales", "sell")
def _list(c, m, q, b, ses):
    core.sweep_auths(c)
    status = q.get("status", [None])[0]
    sql = "SELECT id FROM sales WHERE business_date=?" + (" AND status=?" if status else "") + " ORDER BY id DESC"
    args = (core.today().isoformat(),) + ((status,) if status else ())
    return [core.get_sale(c, r["id"]) for r in c.execute(sql, args)]

@route("GET", r"/api/auths", "sell")
def _auths(c, m, q, b, ses):
    return core.auth_report(c, only_attention=q.get("all", ["0"])[0] != "1")

@route("GET", r"/api/sales/(\d+)", "sell")
def _get(c, m, q, b, ses):
    return core.get_sale(c, I(m))

@route("POST", r"/api/sales/(\d+)/lines", "sell")
def _add(c, m, q, b, ses):
    return core.add_line(c, I(m), b.get("sku"), b.get("serial"), b.get("qty", 1))

@route("PATCH", r"/api/sales/(\d+)/lines/(\d+)", "sell")
def _qty(c, m, q, b, ses):
    return core.set_qty(c, I(m), I(m, 2), b.get("qty"))

@route("DELETE", r"/api/sales/(\d+)/lines/(\d+)", "sell")
def _del(c, m, q, b, ses):
    return core.remove_line(c, I(m), I(m, 2))


def _check_discount_perm(ses, dtype, value):
    if authmod.can(ses["role"], "discount"):
        return
    if not authmod.can(ses["role"], "discount_limited"):
        raise core.PosError("Not allowed", 403)
    if dtype == "amt" or int(value or 0) > authmod.CLERK_MAX_DISCOUNT_BP:
        raise core.PosError(f"Discounts over {authmod.CLERK_MAX_DISCOUNT_BP // 100}% need the owner", 403)


@route("POST", r"/api/sales/(\d+)/lines/(\d+)/discount", "sell")
def _ldisc(c, m, q, b, ses):
    _check_discount_perm(ses, b.get("type"), b.get("value", 0))
    r = core.set_line_discount(c, I(m), I(m, 2), b.get("type"), b.get("value", 0))
    core.audit(c, ses["role"], "line_discount", I(m), f"{b.get('type')}:{b.get('value')}")
    return r

@route("POST", r"/api/sales/(\d+)/discount", "sell")
def _cdisc(c, m, q, b, ses):
    _check_discount_perm(ses, b.get("type"), b.get("value", 0))
    r = core.set_cart_discount(c, I(m), b.get("type"), b.get("value", 0))
    core.audit(c, ses["role"], "cart_discount", I(m), f"{b.get('type')}:{b.get('value')}")
    return r

@route("POST", r"/api/sales/(\d+)/gate/(\d+)", "gate")
def _gate(c, m, q, b, ses):
    r = core.update_gate(c, I(m), I(m, 2), b)
    core.audit(c, ses["role"], "gate_update", I(m), f"line {I(m, 2)}: " + ",".join(sorted(k for k in b if k in core.GATE_FIELDS)))
    return r

@route("POST", r"/api/sales/(\d+)/tenders", "tender")
def _tender(c, m, q, b, ses):
    r = core.add_tender(c, I(m), b.get("type"), b.get("amount_cents"), b.get("tendered_cents"), b.get("test_result", "approve"))
    core.audit(c, ses["role"], "tender", I(m), f"{b.get('type')} {b.get('amount_cents') or b.get('tendered_cents')}")
    return r

@route("POST", r"/api/sales/(\d+)/tenders/(\d+)/reauth", "tender")
def _reauth(c, m, q, b, ses):
    r = core.reauth_tender(c, I(m), I(m, 2), b.get("entry", "card_present"), b.get("test_result", "approve"))
    core.audit(c, ses["role"], "reauth", I(m), f"tender {I(m, 2)}")
    return r

@route("POST", r"/api/sales/(\d+)/tenders/(\d+)/void", "void_paid")
def _voidauth(c, m, q, b, ses):
    r = core.void_auth(c, I(m), I(m, 2))
    core.audit(c, ses["role"], "void_auth", I(m), f"tender {I(m, 2)}")
    return r

@route("POST", r"/api/sales/(\d+)/complete", "tender")
def _complete(c, m, q, b, ses):
    r = core.complete_sale(c, I(m), b.get("capture_result", "approve"))
    core.audit(c, ses["role"], "complete", I(m))
    return r

@route("POST", r"/api/sales/(\d+)/void", "sell")
def _void(c, m, q, b, ses):
    sale = core.get_sale(c, I(m))
    if sale["paid_cents"] > 0 and not authmod.can(ses["role"], "void_paid"):
        raise core.PosError("Voiding a paid sale needs the owner", 403)
    r = core.void_sale(c, I(m))
    core.audit(c, ses["role"], "void_sale", I(m))
    return r

@route("POST", r"/api/sales/(\d+)/receipt", "receipt")
def _receipt_send(c, m, q, b, ses):
    return core.queue_receipt(c, I(m), b.get("channel"))

@route("GET", r"/api/eod", "reports_view")
def _eod(c, m, q, b, ses):
    counted = q.get("counted", [None])[0]
    return core.eod_report(c, q.get("date", [None])[0], int(counted) if counted not in (None, "") else None,
                           int(q.get("float", ["0"])[0] or 0))

@route("POST", r"/api/eod/close", "close_day")
def _close(c, m, q, b, ses):
    counted = b.get("counted_cash_cents")
    r = core.close_day(c, b.get("date"), int(counted) if counted not in (None, "") else None,
                       int(b.get("opening_float_cents") or 0))
    core.audit(c, ses["role"], "close_day", None, r["business_date"])
    return r


def make_handler(conn, lock, auth):
    OPEN_SESSION = {"role": "owner", "open": True}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, payload, ctype="application/json", cookie=None):
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(data)

        def _token(self):
            c = SimpleCookie(self.headers.get("Cookie") or "")
            return c[COOKIE].value if COOKIE in c else None

        def _cookie(self, value, max_age):
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            return f"{COOKIE}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}{secure}"

        def _session(self):
            if auth is None:
                return OPEN_SESSION
            return auth.check(self._token())

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                b = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                raise core.PosError("Bad JSON")
            if not isinstance(b, dict):
                raise core.PosError("Bad JSON")
            return b

        def _dispatch(self, method):
            if config.ALLOW_HOSTS:
                host = (self.headers.get("Host") or "").split(":")[0].lower()
                if host not in config.ALLOW_HOSTS and host not in ("localhost", "127.0.0.1"):
                    return self._send(421, {"error": "Unknown host"})
            u = urlparse(self.path)
            path = u.path
            try:
                return self._dispatch2(method, u, path)
            except core.PosError as e:
                return self._send(e.code, {"error": str(e)})

        def _dispatch2(self, method, u, path):
            # ---- login / session (no session needed)
            if path == "/api/login" and method == "POST":
                if auth is None:
                    return self._send(200, {"role": "owner", "open": True})
                if self.headers.get("X-Requested-With") != "counter-pos":
                    return self._send(403, {"error": "Bad request"})
                res, err = auth.login(self._body().get("pin"))
                if err:
                    with lock:
                        core.audit(conn, None, "login_failed")
                    return self._send(429 if "Too many" in err else 401, {"error": err})
                with lock:
                    core.audit(conn, res["role"], "login")
                return self._send(200, {"role": res["role"]}, cookie=self._cookie(res["token"], config.IDLE_LOCK_SECONDS * 4))
            if path == "/api/logout" and method == "POST":
                if auth:
                    auth.logout(self._token())
                return self._send(200, {"ok": True}, cookie=self._cookie("", 0))
            if path == "/api/session" and method == "GET":
                ses = self._session()
                return self._send(200, {"authenticated": bool(ses), "role": ses["role"] if ses else None,
                                        "idle_seconds": config.IDLE_LOCK_SECONDS,
                                        "pin_required": auth is not None})
            if path == "/api/config" and method == "GET":
                return self._send(200, _cfg(conn, None, {}, {}, None))
            # ---- static
            if method == "GET" and not path.startswith(("/api/", "/receipt/")):
                return self._static(path)
            # ---- everything else needs a session
            ses = self._session()
            if not ses:
                return self._send(401, {"error": "PIN required", "login": True})
            if method != "GET" and auth is not None and self.headers.get("X-Requested-With") != "counter-pos":
                return self._send(403, {"error": "Bad request"})
            m_receipt = re.match(r"^/receipt/(\d+)$", path)
            if method == "GET" and m_receipt:
                with lock:
                    s = core.get_sale(conn, int(m_receipt.group(1)))
                return self._send(200, core.receipt_html(s).encode(), TYPES[".html"])
            body = self._body() if method in ("POST", "PATCH", "DELETE") else {}
            for meth, rx, fn, perm, public in ROUTES:
                mm = rx.match(path)
                if meth == method and mm:
                    if perm and not authmod.can(ses["role"], perm):
                        return self._send(403, {"error": "Not allowed for this role"})
                    with lock:
                        try:
                            return self._send(200, fn(conn, mm, parse_qs(u.query), body, ses))
                        except (ValueError, TypeError) as e:
                            return self._send(400, {"error": f"Bad input: {e}"})
            self._send(404, {"error": "Not found"})

        def _static(self, path):
            if path in ("/", ""):
                path = "/index.html"
            full = os.path.normpath(os.path.join(STATIC, path.lstrip("/")))
            if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "Not found"})
            with open(full, "rb") as f:
                data = f.read()
            if full.endswith("index.html"):
                data = _brand(data)
            self._send(200, data, TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))

        def do_GET(self): self._dispatch("GET")
        def do_POST(self): self._dispatch("POST")
        def do_PATCH(self): self._dispatch("PATCH")
        def do_DELETE(self): self._dispatch("DELETE")
    return H


def _brand(data):
    """Fill the shop name, initials and disclaimer into index.html (HTML-escaped)."""
    name = config.SHOP_NAME
    initials = "".join(w[0] for w in re.findall(r"[A-Za-z0-9]+", name))[:3].upper() or "POS"
    for key, val in (("{{SHOP_NAME}}", name), ("{{SHOP_INITIALS}}", initials), ("{{DISCLAIMER}}", config.DISCLAIMER)):
        data = data.replace(key.encode(), html.escape(val).encode())
    return data


def build_auth(pin_file=None, enabled=None, idle=None):
    pin_file = pin_file or config.PIN_FILE
    authmod.ensure_pin_file(pin_file)
    return authmod.Auth({"owner": authmod.load_pin(pin_file)}, enabled or config.ENABLED_ROLES,
                        idle or config.IDLE_LOCK_SECONDS)


def make_server(host="127.0.0.1", port=8795, db_path=None, auth=None):
    """auth=None -> open (tests only). main() always builds a PIN-protected server."""
    conn = db.connect(db_path or config.DB_PATH)
    return ThreadingHTTPServer((host, port), make_handler(conn, threading.Lock(), auth)), conn


def main():
    host = os.environ.get("POS_HOST", "127.0.0.1")
    port = int(os.environ.get("POS_PORT", "8795"))
    if not config.CARD_TEST_MODE:
        raise SystemExit("Refusing to start: only POS_CARD_MODE=test is supported. There is no live card code.")
    a = build_auth()
    srv, _ = make_server(host, port, auth=a)
    print(f"ffl-counter-pos for {config.SHOP_NAME} ({config.RULES['state']} rules from {config.config_path()}; "
          f"TEST cards; roles={sorted(config.ENABLED_ROLES)}; PIN file={config.PIN_FILE}) on http://{host}:{port}", flush=True)
    print("Not legal or compliance advice. The dealer is responsible for 4473, NICS and state rules.", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
