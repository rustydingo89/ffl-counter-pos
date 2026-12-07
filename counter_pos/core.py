"""POS business logic. Pure-ish functions over a sqlite connection.

Nothing here talks to the network: no card processor, no electronic A&D book, no web store, no accounting
system. Card tenders are TEST stubs; A&D dispositions and the accounting summary are files for a person to
review and enter by hand.

NOT LEGAL OR COMPLIANCE ADVICE. The firearm checklist is a reminder tool built from config/shop*.json. The
dealer is responsible for ATF Form 4473, NICS, state checks, waiting periods and age limits.
"""
import json
import os
import secrets
from datetime import datetime, date, timedelta

from . import config
from .money import round_half_up, allocate, fmt

FIREARM_CATS = set(config.FIREARM_CATEGORIES)
# State rules (check system per category, minimum ages, waiting periods, check life, NICS delay) come
# from config.RULES, loaded from the shop config file. Federal background: a NICS check is good for
# 30 calendar days (27 CFR 478.102(c)), and on a NICS "delayed" a transfer may proceed after 3
# business days with no final response, unless state law says otherwise. Confirm for your state.


def check_system(category):
    return config.RULES["check_system"][category]


def min_age(category):
    return config.RULES["min_age"][category]


class PosError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def _now():
    return datetime.now()

clock = _now   # tests replace this


def audit(conn, role, action, sale_id=None, detail=None):
    conn.execute("INSERT INTO audit_log(ts, role, action, sale_id, detail) VALUES(?,?,?,?,?)",
                 (iso(), role, action, sale_id, detail))
    conn.commit()


def today():
    return clock().date()


def iso(dt=None):
    return (dt or clock()).isoformat(timespec="seconds")


# ---------------------------------------------------------------- products
def search_products(conn, q="", limit=40):
    q = (q or "").strip()
    if not q:
        rows = conn.execute("SELECT * FROM products ORDER BY category, name LIMIT ?", (limit,)).fetchall()
    elif q.isdigit() and len(q) >= 8:
        rows = conn.execute("SELECT * FROM products WHERE upc=? OR upc LIKE ? LIMIT ?", (q, f"%{q}", limit)).fetchall()
    else:
        like = f"%{q}%"
        rows = conn.execute(
            "SELECT * FROM products WHERE name LIKE ? OR sku LIKE ? OR brand LIKE ? OR upc LIKE ?"
            " ORDER BY category, name LIMIT ?", (like, like, like, like, limit)).fetchall()
        # serial number lookup
        srows = conn.execute("SELECT sku FROM serial_items WHERE serial LIKE ?", (like,)).fetchall()
        skus = {r["sku"] for r in rows}
        for s in srows:
            if s["sku"] not in skus:
                rows.append(conn.execute("SELECT * FROM products WHERE sku=?", (s["sku"],)).fetchone())
    return [product_dict(conn, r) for r in rows]


def product_by_upc(conn, upc):
    r = conn.execute("SELECT * FROM products WHERE upc=?", (upc,)).fetchone()
    if not r:
        raise PosError(f"No item with UPC {upc}", 404)
    return product_dict(conn, r)


def product_dict(conn, r):
    d = dict(r)
    d["firearm"] = d["category"] in FIREARM_CATS
    if d["serialized"]:
        d["serials"] = [dict(s) for s in conn.execute(
            "SELECT serial, book_ref, status FROM serial_items WHERE sku=? ORDER BY serial", (d["sku"],))]
        d["available"] = sum(1 for s in d["serials"] if s["status"] == "in_stock")
        d["book_mismatch"] = d["book_on_hand"] is not None and d["book_on_hand"] != d["qty_on_hand"]
    else:
        d["available"] = d["qty_on_hand"]
        d["book_mismatch"] = False
    return d


# ---------------------------------------------------------------- sales
def new_sale(conn):
    if conn.execute("SELECT 1 FROM z_reports WHERE business_date=?", (today().isoformat(),)).fetchone():
        raise PosError("Today's Z report is closed. No new sales for this business date.", 409)
    cur = conn.execute("INSERT INTO sales(created_at, business_date) VALUES(?,?)", (iso(), today().isoformat()))
    sid = cur.lastrowid
    conn.execute("UPDATE sales SET number=? WHERE id=?", (f"POS-{today():%Y%m%d}-{sid:04d}", sid))
    conn.commit()
    return get_sale(conn, sid)


def _sale_row(conn, sid):
    s = conn.execute("SELECT * FROM sales WHERE id=?", (sid,)).fetchone()
    if not s:
        raise PosError("Sale not found", 404)
    return s


def _require_editable(conn, sid):
    s = _sale_row(conn, sid)
    if s["status"] not in ("open",):
        raise PosError(f"Sale is {s['status']}; cart is locked.", 409)
    if _paid(conn, sid) > 0:
        raise PosError("A payment is already on this sale. Void the sale to change the cart.", 409)
    return s


def add_line(conn, sid, sku, serial=None, qty=1):
    _require_editable(conn, sid)
    p = conn.execute("SELECT * FROM products WHERE sku=?", (sku,)).fetchone()
    if not p:
        raise PosError("Unknown item", 404)
    qty = int(qty or 1)
    if qty < 1:
        raise PosError("Quantity must be at least 1")
    if p["serialized"]:
        qty = 1
        if serial:
            s = conn.execute("SELECT * FROM serial_items WHERE serial=? AND sku=?", (serial, sku)).fetchone()
            if not s:
                raise PosError("Serial not found for that item", 404)
            if s["status"] != "in_stock":
                raise PosError(f"Serial {serial} is {s['status']}", 409)
        else:
            s = conn.execute("SELECT * FROM serial_items WHERE sku=? AND status='in_stock' ORDER BY serial LIMIT 1",
                             (sku,)).fetchone()
            if not s:
                raise PosError("No serialized units in stock", 409)
            serial = s["serial"]
        conn.execute("UPDATE serial_items SET status='reserved', sale_id=? WHERE serial=?", (sid, serial))
    else:
        in_cart = conn.execute("SELECT COALESCE(SUM(qty),0) FROM sale_lines WHERE sale_id=? AND sku=?",
                               (sid, sku)).fetchone()[0]
        if p["category"] != "service" and in_cart + qty > p["qty_on_hand"]:
            raise PosError(f"Only {p['qty_on_hand']} on hand")
        existing = conn.execute("SELECT id FROM sale_lines WHERE sale_id=? AND sku=? AND disc_value=0",
                                (sid, sku)).fetchone()
        if existing:
            conn.execute("UPDATE sale_lines SET qty=qty+? WHERE id=?", (qty, existing["id"]))
            conn.commit()
            return get_sale(conn, sid)
    cur = conn.execute(
        "INSERT INTO sale_lines(sale_id,sku,name,category,serial,qty,unit_cents,taxable) VALUES(?,?,?,?,?,?,?,?)",
        (sid, sku, p["name"], p["category"], serial, qty, p["price_cents"], p["taxable"]))
    if p["category"] in FIREARM_CATS:
        conn.execute("INSERT INTO gate_checks(line_id, sale_id, check_system, updated_at) VALUES(?,?,?,?)",
                     (cur.lastrowid, sid, check_system(p["category"]), iso()))
    conn.commit()
    return get_sale(conn, sid)


def set_qty(conn, sid, line_id, qty):
    _require_editable(conn, sid)
    line = _line(conn, sid, line_id)
    qty = int(qty)
    if qty <= 0:
        return remove_line(conn, sid, line_id)
    if line["serial"]:
        raise PosError("Serialized items are one per line")
    p = conn.execute("SELECT * FROM products WHERE sku=?", (line["sku"],)).fetchone()
    if p["category"] != "service" and qty > p["qty_on_hand"]:
        raise PosError(f"Only {p['qty_on_hand']} on hand")
    conn.execute("UPDATE sale_lines SET qty=? WHERE id=?", (qty, line_id))
    conn.commit()
    return get_sale(conn, sid)


def _line(conn, sid, line_id):
    line = conn.execute("SELECT * FROM sale_lines WHERE id=? AND sale_id=?", (line_id, sid)).fetchone()
    if not line:
        raise PosError("Line not found", 404)
    return line


def remove_line(conn, sid, line_id):
    _require_editable(conn, sid)
    line = _line(conn, sid, line_id)
    if line["serial"]:
        conn.execute("UPDATE serial_items SET status='in_stock', sale_id=NULL WHERE serial=?", (line["serial"],))
    conn.execute("DELETE FROM gate_checks WHERE line_id=?", (line_id,))
    conn.execute("DELETE FROM sale_lines WHERE id=?", (line_id,))
    conn.commit()
    return get_sale(conn, sid)


def _check_discount(dtype, value):
    if dtype in (None, "", "none"):
        return None, 0
    if dtype not in ("pct", "amt"):
        raise PosError("Discount type must be pct or amt")
    value = int(value)
    if value < 0:
        raise PosError("Discount can't be negative")
    if dtype == "pct" and value > 10000:
        raise PosError("Percent discount can't exceed 100%")
    return dtype, value


def set_line_discount(conn, sid, line_id, dtype, value):
    _require_editable(conn, sid)
    _line(conn, sid, line_id)
    dtype, value = _check_discount(dtype, value)
    conn.execute("UPDATE sale_lines SET disc_type=?, disc_value=? WHERE id=?", (dtype, value, line_id))
    conn.commit()
    return get_sale(conn, sid)


def set_cart_discount(conn, sid, dtype, value):
    _require_editable(conn, sid)
    dtype, value = _check_discount(dtype, value)
    conn.execute("UPDATE sales SET cart_discount_type=?, cart_discount_value=? WHERE id=?", (dtype, value, sid))
    conn.commit()
    return get_sale(conn, sid)


def compute_totals(lines, cart_dtype, cart_dvalue, tax_bp=None):
    """lines: list of dicts with qty, unit_cents, taxable, disc_type, disc_value. Returns totals + per-line nets."""
    tax_bp = config.TAX_RATE_BP if tax_bp is None else tax_bp
    out_lines = []
    for l in lines:
        gross = l["qty"] * l["unit_cents"]
        if l.get("disc_type") == "pct":
            ld = round_half_up(gross * l["disc_value"], 10000)
        elif l.get("disc_type") == "amt":
            ld = l["disc_value"]
        else:
            ld = 0
        ld = min(ld, gross)
        out_lines.append({"gross": gross, "line_disc": ld, "net1": gross - ld, "taxable": bool(l["taxable"])})
    sub1 = sum(x["net1"] for x in out_lines)
    if cart_dtype == "pct":
        cd = round_half_up(sub1 * cart_dvalue, 10000)
    elif cart_dtype == "amt":
        cd = cart_dvalue
    else:
        cd = 0
    cd = min(cd, sub1)
    shares = allocate(cd, [x["net1"] for x in out_lines])
    for x, sh in zip(out_lines, shares):
        x["cart_disc"] = sh
        x["net"] = x["net1"] - sh
    gross = sum(x["gross"] for x in out_lines)
    net = sum(x["net"] for x in out_lines)
    taxable = sum(x["net"] for x in out_lines if x["taxable"])
    tax = round_half_up(taxable * tax_bp, 10000)
    return {
        "lines": out_lines,
        "gross_cents": gross,
        "discount_cents": gross - net,
        "subtotal_cents": net,
        "taxable_cents": taxable,
        "tax_cents": tax,
        "total_cents": net + tax,
    }


def _paid(conn, sid):
    """Money counted toward the sale: captured/cash plus live (unexpired) card authorizations."""
    now = clock()
    tot = 0
    for t in conn.execute("SELECT * FROM tenders WHERE sale_id=? AND status IN ('approved','authorized')", (sid,)):
        if t["status"] == "authorized" and auth_state(t, now)["state"] == "expired":
            continue
        tot += t["amount_cents"]
    return tot


# ---------------------------------------------------------------- card authorizations
def _parse(ts):
    return datetime.fromisoformat(ts)


def auth_state(t, now=None):
    """State of an auth-only tender row: ok | expiring | critical | expired, with days left to the capture deadline."""
    now = now or clock()
    exp = _parse(t["auth_expires_at"])
    deadline = exp - timedelta(days=config.AUTH_SAFETY_DAYS)
    left = (deadline - now).total_seconds() / 86400
    if left <= 0:
        st = "expired"
    elif left <= config.AUTH_CRITICAL_DAYS:
        st = "critical"
    elif left <= config.AUTH_WARN_DAYS:
        st = "expiring"
    else:
        st = "ok"
    return {"state": st, "days_left": round(left, 2), "deadline": deadline.isoformat(timespec="minutes"),
            "expires_at": t["auth_expires_at"]}


def sweep_auths(conn):
    """Persist expiry on auth rows that are past their capture deadline."""
    now = clock()
    n = 0
    for t in conn.execute("SELECT * FROM tenders WHERE status='authorized'").fetchall():
        if auth_state(t, now)["state"] == "expired":
            conn.execute("UPDATE tenders SET status='expired', note=? WHERE id=?",
                         ("Authorization expired before release. Re-authorize or void.", t["id"]))
            n += 1
    if n:
        conn.commit()
    return n


def auth_report(conn, only_attention=True):
    """Open card authorizations on held sales, most urgent first."""
    sweep_auths(conn)
    now = clock()
    out = []
    rows = conn.execute(
        "SELECT t.*, s.number, s.status AS sale_status FROM tenders t JOIN sales s ON s.id=t.sale_id "
        "WHERE t.status IN ('authorized','expired') AND s.status IN ('open','held') AND t.auth_expires_at IS NOT NULL").fetchall()
    for t in rows:
        st = auth_state(t, now)
        if t["status"] == "expired":
            st["state"] = "expired"
        if only_attention and st["state"] == "ok":
            continue
        act = {"expired": "Expired. Re-authorize the card or void it and refund any other tender.",
               "critical": "Re-authorize or void NOW. Capture is unsafe soon.",
               "expiring": "Plan to re-authorize or void before the deadline.",
               "ok": ""}[st["state"]]
        out.append({"tender_id": t["id"], "sale_id": t["sale_id"], "sale_number": t["number"],
                    "amount_cents": t["amount_cents"], "entry": t["type"], "ref": t["ref"],
                    "auth_at": t["auth_at"], "action": act, **st})
    order = {"expired": 0, "critical": 1, "expiring": 2, "ok": 3}
    out.sort(key=lambda a: (order[a["state"]], a["days_left"]))
    return out


def add_business_days(d, n):
    # TODO(open question): federal holidays. Weekends only for now.
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def gate_status(category, g, on_date=None):
    """Return {'cleared': bool, 'blockers': [...], 'earliest_transfer': iso|None}.

    A reminder checklist driven by the shop config. It is not a legal determination.
    """
    on_date = on_date or today()
    rules = config.RULES
    sc = rules["state_check"] or {}
    blockers = []
    system = g["check_system"]
    if not g["form_4473_done"]:
        blockers.append("ATF Form 4473 not completed")
    if not g["id_verified"]:
        blockers.append("Photo ID not verified against 4473")
    if not g["age_ok"]:
        blockers.append(f"Buyer age not confirmed ({min_age(category)}+ for this item)")
    earliest = None
    if system == "NFA_FORM4":
        if not g["form4_approved"]:
            blockers.append("Approved ATF Form 4 (tax stamp) not on file. NFA items are transfer-only.")
    else:
        sys_name = "NICS" if system == "NICS" else sc.get("name", "State check")
        if g["result"] in ("denied", "cancelled"):
            blockers.append(f"Background check {g['result'].upper()}: do not transfer. Void and refund.")
        elif not g["check_initiated_date"] or not g["transaction_number"]:
            label = "NICS transaction number (NTN)" if system == "NICS" else sc.get("number_label", "state confirmation number")
            blockers.append(f"Background check not run: enter {label} and date")
        else:
            started = date.fromisoformat(g["check_initiated_date"])
            if (on_date - started).days > rules["check_valid_days"]:
                blockers.append(f"Background check is older than {rules['check_valid_days']} days. Run a new check.")
            delayed_ok = system == "NICS" or sc.get("delayed_transfer_allowed")
            if g["result"] == "delayed" and delayed_ok:
                earliest = add_business_days(started, rules["nics_delay_business_days"])
                if on_date < earliest:
                    blockers.append(f"{sys_name} delayed: no transfer before {earliest:%a %b %d} unless a Proceed comes in")
            elif g["result"] == "delayed":
                blockers.append(f"{sys_name} delayed: wait for a final approval (config: no delayed transfers)")
            elif g["result"] != "proceed":
                blockers.append(f"Waiting on {sys_name} response" if system == "NICS"
                                else f"Waiting on {sys_name} final approval")
            elif system == "STATE" and sc.get("require_approval_number") and not g["approval_number"]:
                blockers.append(f"Enter the {sc.get('approval_label', 'state approval number')}")
            wait_days = rules["waiting_period_days"].get(category, 0)
            if wait_days:
                wait_until = started + timedelta(days=wait_days)
                if on_date < wait_until:
                    blockers.append(f"{rules['state']} waiting period: no transfer before {wait_until:%a %b %d}")
                if earliest is None or wait_until > earliest:
                    earliest = wait_until
    return {"cleared": not blockers, "blockers": blockers,
            "earliest_transfer": earliest.isoformat() if earliest else None}


GATE_FIELDS = {"form_4473_done", "id_verified", "age_ok", "form4_approved", "check_initiated_date",
               "transaction_number", "approval_number", "result"}


def update_gate(conn, sid, line_id, fields):
    s = _sale_row(conn, sid)
    if s["status"] in ("completed", "voided"):
        raise PosError(f"Sale is {s['status']}", 409)
    g = conn.execute("SELECT * FROM gate_checks WHERE line_id=? AND sale_id=?", (line_id, sid)).fetchone()
    if not g:
        raise PosError("No gate checklist for that line", 404)
    upd = {}
    for k, v in (fields or {}).items():
        if k not in GATE_FIELDS:
            continue
        if k in ("form_4473_done", "id_verified", "age_ok", "form4_approved"):
            v = 1 if v in (True, 1, "1", "true", "on") else 0
        elif k == "result":
            if v not in ("pending", "proceed", "delayed", "denied", "cancelled"):
                raise PosError("Bad check result")
        elif k == "check_initiated_date":
            if v:
                try:
                    date.fromisoformat(v)
                except ValueError:
                    raise PosError("Check date must be YYYY-MM-DD")
            v = v or None
        else:
            v = (str(v).strip()[:40] or None) if v is not None else None
        upd[k] = v
    if upd:
        sets = ", ".join(f"{k}=?" for k in upd)
        conn.execute(f"UPDATE gate_checks SET {sets}, updated_at=? WHERE line_id=?", (*upd.values(), iso(), line_id))
        conn.commit()
    _refresh_status(conn, sid)
    return get_sale(conn, sid)


def get_sale(conn, sid):
    s = dict(_sale_row(conn, sid))
    lines = [dict(r) for r in conn.execute("SELECT * FROM sale_lines WHERE sale_id=? ORDER BY id", (sid,))]
    t = compute_totals(lines, s["cart_discount_type"], s["cart_discount_value"])
    for l, c in zip(lines, t["lines"]):
        l.update(c)
        l["firearm"] = l["category"] in FIREARM_CATS
        if l["firearm"]:
            g = dict(conn.execute("SELECT * FROM gate_checks WHERE line_id=?", (l["id"],)).fetchone())
            g.update(gate_status(l["category"], g))
            g["min_age"] = min_age(l["category"])
            l["gate"] = g
    tenders = [dict(r) for r in conn.execute("SELECT * FROM tenders WHERE sale_id=? ORDER BY id", (sid,))]
    now = clock()
    for x in tenders:
        if x["status"] == "authorized":
            x["auth"] = auth_state(x, now)
            if x["auth"]["state"] == "expired":
                x["status"] = "expired"
        elif x["status"] == "expired" and x["auth_expires_at"]:
            x["auth"] = auth_state(x, now)
    captured = sum(x["amount_cents"] for x in tenders if x["status"] == "approved")
    authorized = sum(x["amount_cents"] for x in tenders if x["status"] == "authorized")
    expired_auth = sum(x["amount_cents"] for x in tenders if x["status"] == "expired")
    paid = captured + authorized
    change = sum(x["change_cents"] for x in tenders if x["status"] == "approved")
    gates_clear = all(l["gate"]["cleared"] for l in lines if l["firearm"])
    s.update({k: v for k, v in t.items() if k != "lines"})
    s.update({
        "lines": lines, "tenders": tenders, "paid_cents": paid, "change_cents": change,
        "captured_cents": captured, "authorized_cents": authorized, "expired_auth_cents": expired_auth,
        "due_cents": max(t["total_cents"] - paid, 0), "has_firearm": any(l["firearm"] for l in lines),
        "gates_clear": gates_clear, "tax_label": config.TAX_LABEL, "tax_rate_bp": config.TAX_RATE_BP,
        "can_complete": bool(lines) and paid >= t["total_cents"] and gates_clear and s["status"] in ("open", "held"),
    })
    return s


def _refresh_status(conn, sid):
    """open -> held once a firearm sale is fully paid but not cleared. Held is sticky until completed or voided."""
    s = get_sale(conn, sid)
    if s["status"] == "open" and s["lines"] and s["paid_cents"] >= s["total_cents"] and not s["gates_clear"]:
        conn.execute("UPDATE sales SET status='held' WHERE id=?", (sid,))
        conn.commit()


# ---------------------------------------------------------------- tenders
CARD_TYPES = ("card_present", "card_keyed")
TENDER_LABEL = {"cash": "Cash", "card_present": "Card (reader)", "card_keyed": "Card (keyed)"}


def _new_ref():
    return "TEST-" + secrets.token_hex(3).upper()


def add_tender(conn, sid, ttype, amount_cents=None, tendered_cents=None, test_result="approve"):
    """cash | card_present (reader, primary) | card_keyed (fallback).

    Cards are TEST stubs. On a firearm sale whose checklist is not cleared the card is AUTH-ONLY
    (status 'authorized', not charged); it is captured when the sale completes. Otherwise it is auth+capture.
    """
    s = get_sale(conn, sid)
    if s["status"] not in ("open", "held"):
        raise PosError(f"Sale is {s['status']}", 409)
    if not s["lines"]:
        raise PosError("Cart is empty")
    due = s["due_cents"]
    if due <= 0:
        raise PosError("Nothing due on this sale", 409)
    if ttype == "cash":
        tendered = int(tendered_cents if tendered_cents is not None else (amount_cents or 0))
        if tendered <= 0:
            raise PosError("Enter the cash amount")
        applied = min(tendered, due)
        conn.execute("INSERT INTO tenders(sale_id,type,amount_cents,tendered_cents,change_cents,status,created_at,captured_at)"
                     " VALUES(?,?,?,?,?,?,?,?)", (sid, "cash", applied, tendered, tendered - applied, "approved", iso(), iso()))
    elif ttype in CARD_TYPES:
        _card_tender(conn, s, ttype, amount_cents, test_result)
    else:
        raise PosError("Tender must be cash, card_present or card_keyed")
    conn.commit()
    _refresh_status(conn, sid)
    return get_sale(conn, sid)


def _card_tender(conn, s, ttype, amount_cents, test_result, note=None):
    sid = s["id"]
    if not config.CARD_TEST_MODE:
        raise PosError("Live card processing is not built. This prototype only runs in TEST mode.", 501)
    amt = int(amount_cents if amount_cents is not None else s["due_cents"])
    if amt <= 0 or amt > s["due_cents"]:
        raise PosError("Card amount must be between $0.01 and the amount due")
    if test_result == "reader_error":
        if ttype != "card_present":
            raise PosError("Bad test result")
        raise PosError("Card reader isn't responding. Use keyed entry instead.", 503)
    if test_result not in ("approve", "decline"):
        raise PosError("Bad test result")
    if test_result == "decline":
        conn.execute("INSERT INTO tenders(sale_id,type,amount_cents,status,ref,created_at,note) VALUES(?,?,?,?,?,?,?)",
                     (sid, ttype, 0, "declined", "TEST-DECLINED", iso(), note))
        conn.commit()
        raise PosError("TEST card declined. Try another tender.", 402)
    auth_only = s["has_firearm"] and not s["gates_clear"]
    now = clock()
    if auth_only:
        conn.execute("INSERT INTO tenders(sale_id,type,amount_cents,status,ref,created_at,auth_at,auth_expires_at,note)"
                     " VALUES(?,?,?,?,?,?,?,?,?)",
                     (sid, ttype, amt, "authorized", _new_ref(), iso(now), iso(now),
                      iso(now + timedelta(days=config.AUTH_LIFE_DAYS)), note))
    else:
        conn.execute("INSERT INTO tenders(sale_id,type,amount_cents,status,ref,created_at,captured_at,note)"
                     " VALUES(?,?,?,?,?,?,?,?)", (sid, ttype, amt, "approved", _new_ref(), iso(now), iso(now), note))


def _tender_row(conn, sid, tid):
    t = conn.execute("SELECT * FROM tenders WHERE id=? AND sale_id=?", (tid, sid)).fetchone()
    if not t:
        raise PosError("Tender not found", 404)
    return t


def reauth_tender(conn, sid, tid, entry="card_present", test_result="approve"):
    """New auth-only for the same amount, then retire the old one. Old auth is untouched if the new one fails.

    Needs the customer's card again (no card data or token is stored).
    """
    s = get_sale(conn, sid)
    if s["status"] not in ("open", "held"):
        raise PosError(f"Sale is {s['status']}", 409)
    t = _tender_row(conn, sid, tid)
    if t["status"] not in ("authorized", "expired") or not t["auth_expires_at"]:
        raise PosError("Only a card authorization can be re-authorized", 409)
    if entry not in CARD_TYPES:
        raise PosError("Entry must be card_present or card_keyed")
    was_live = t["status"] == "authorized" and auth_state(t)["state"] != "expired"
    # make room: the old live auth still counts toward 'due', so work on a view where it is excluded
    s2 = dict(s)
    s2["due_cents"] = s["due_cents"] + (t["amount_cents"] if was_live else 0)
    s2["gates_clear"] = s["gates_clear"]
    _card_tender(conn, s2, entry, t["amount_cents"], test_result, note=f"Re-authorization of #{tid}")
    conn.execute("UPDATE tenders SET status='voided', note=? WHERE id=?",
                 (f"Replaced by re-authorization{'' if was_live else ' (had expired)'}", tid))
    conn.commit()
    return get_sale(conn, sid)


def void_auth(conn, sid, tid):
    s = get_sale(conn, sid)
    if s["status"] not in ("open", "held"):
        raise PosError(f"Sale is {s['status']}", 409)
    t = _tender_row(conn, sid, tid)
    if t["status"] not in ("authorized", "expired") or not t["auth_expires_at"]:
        raise PosError("Only an open card authorization can be voided", 409)
    conn.execute("UPDATE tenders SET status='voided', note='Authorization voided before release' WHERE id=?", (tid,))
    conn.commit()
    out = get_sale(conn, sid)
    out["note"] = ("TEST: authorization voided. In live mode the customer's bank may keep the hold for a few days; "
                   "the processor can't release it sooner.")
    return out


# ---------------------------------------------------------------- complete / void
def complete_sale(conn, sid, capture_result="approve"):
    """Release the sale: capture any card authorizations, move stock, write A&D disposition drafts."""
    sweep_auths(conn)
    s = get_sale(conn, sid)
    if s["status"] not in ("open", "held"):
        raise PosError(f"Sale is {s['status']}", 409)
    if not s["lines"]:
        raise PosError("Cart is empty")
    if s["expired_auth_cents"]:
        raise PosError(f"A card authorization of {fmt(s['expired_auth_cents'])} expired. Re-authorize it or take another payment.", 409)
    if s["paid_cents"] < s["total_cents"]:
        raise PosError(f"{fmt(s['due_cents'])} still due")
    if not s["gates_clear"]:
        raise PosError("Firearm transfer checklist isn't cleared. Sale stays on hold.", 409)
    auths = [t for t in s["tenders"] if t["status"] == "authorized"]
    if auths and capture_result == "fail":
        conn.execute("UPDATE tenders SET status='expired', note='Capture failed: authorization no longer valid' WHERE id=?",
                     (auths[0]["id"],))
        conn.commit()
        raise PosError("Card capture failed (authorization no longer valid). Re-authorize the card or take another payment.", 402)
    for t in auths:    # TEST stub: no network. A live adapter would capture the prior auth here.
        conn.execute("UPDATE tenders SET status='approved', captured_at=? WHERE id=?", (iso(), t["id"]))
    for l in s["lines"]:
        if l["serial"]:
            conn.execute("UPDATE serial_items SET status='sold' WHERE serial=?", (l["serial"],))
        if l["category"] != "service":
            conn.execute("UPDATE products SET qty_on_hand=qty_on_hand-? WHERE sku=?", (l["qty"], l["sku"]))
    conn.execute("UPDATE sales SET status='completed', completed_at=? WHERE id=?", (iso(), sid))
    conn.commit()
    s = get_sale(conn, sid)
    for l in s["lines"]:
        if l["firearm"]:
            _write_book_draft(conn, s, l)
    return get_sale(conn, sid)


def void_sale(conn, sid):
    s = _sale_row(conn, sid)
    if s["status"] == "completed":
        raise PosError("Completed sales need a return, not a void (returns are a later phase).", 409)
    if s["status"] == "voided":
        raise PosError("Already voided", 409)
    had_auth = conn.execute("SELECT 1 FROM tenders WHERE sale_id=? AND status IN ('authorized','expired')", (sid,)).fetchone()
    conn.execute("UPDATE serial_items SET status='in_stock', sale_id=NULL WHERE sale_id=? AND status='reserved'", (sid,))
    conn.execute("UPDATE tenders SET status='voided' WHERE sale_id=? AND status IN ('approved','authorized')", (sid,))
    conn.execute("UPDATE sales SET status='voided', completed_at=? WHERE id=?", (iso(), sid))
    conn.commit()
    out = get_sale(conn, sid)
    if had_auth:
        out["note"] = "Card authorization voided. In live mode the customer's bank may keep the hold for a few days."
    return out


# ---------------------------------------------------------------- outbox (files only, nothing is sent)
def _outbox(conn, kind, sid, name, content):
    os.makedirs(config.OUTBOX_DIR, exist_ok=True)
    path = os.path.join(config.OUTBOX_DIR, name)
    with open(path, "w") as f:
        f.write(content)
    conn.execute("INSERT INTO outbox(kind, sale_id, path, created_at) VALUES(?,?,?,?)", (kind, sid, path, iso()))
    conn.commit()
    return path


def _write_book_draft(conn, s, l):
    g = l["gate"]
    serial = conn.execute("SELECT * FROM serial_items WHERE serial=?", (l["serial"],)).fetchone()
    draft = {
        "DRAFT_ONLY": "Prepared by the POS. Not sent anywhere. Enter this disposition in your A&D book (paper or electronic) yourself.",
        "book_ref": serial["book_ref"] if serial else None,
        "serial": l["serial"],
        "description": l["name"],
        "disposition_type": "Sale",
        "disposition_date": s["completed_at"][:10],
        "pos_sale_number": s["number"],
        "background_check": {"system": g["check_system"], "date": g["check_initiated_date"],
                             "transaction_number": g["transaction_number"], "approval_number": g["approval_number"],
                             "result": g["result"]},
        "form_4473": "Completed at counter. File it and record it in your A&D book.",
        "transferee": "ENTER IN YOUR A&D BOOK. The POS does not store buyer identity.",
    }
    return _outbox(conn, "book_disposition_draft", s["id"], f"book-draft-{s['number']}-{l['serial']}.json",
                   json.dumps(draft, indent=2))


def receipt_html(s):
    test = config.CARD_TEST_MODE
    rows = []
    for l in s["lines"]:
        extra = f"<div class=sub>SN {l['serial']}</div>" if l["serial"] else ""
        disc = l["line_disc"] + l["cart_disc"]
        disc_html = f"<div class=sub>discount -{fmt(disc)}</div>" if disc else ""
        rows.append(f"<tr><td>{l['qty']} x {_esc(l['name'])}{extra}{disc_html}</td><td class=r>{fmt(l['net'])}</td></tr>")
    def _tl(t):
        lab = TENDER_LABEL.get(t["type"], t["type"]) + (" TEST" if t["type"] != "cash" else "")
        if t["status"] == "authorized":
            lab += " AUTHORIZED, not charged until release"
        return f"<tr><td>{lab}{' ' + t['ref'] if t['ref'] else ''}</td><td class=r>{fmt(t['amount_cents'])}</td></tr>"
    tenders = "".join(_tl(t) for t in s["tenders"] if t["status"] in ("approved", "authorized"))
    change = f"<tr><td>Change</td><td class=r>{fmt(s['change_cents'])}</td></tr>" if s["change_cents"] else ""
    held = ""
    if s["has_firearm"]:
        held = ("<p class=note>Firearm(s) released only after a completed ATF Form 4473 and an approved background check."
                + (" <b>ON HOLD: transfer checklist not cleared.</b>" if not s["gates_clear"] else "") + "</p>")
    banner = "<div class=test>TEST MODE: NOT A REAL TRANSACTION</div>" if test else ""
    return f"""<!doctype html><html><head><meta charset=utf-8><title>Receipt {s['number']}</title>
<style>body{{font:14px/1.35 -apple-system,Segoe UI,Roboto,sans-serif;max-width:340px;margin:16px auto;color:#111}}
h1{{font-size:20px;margin:0;color:#D9541E}}.c{{text-align:center}}table{{width:100%;border-collapse:collapse}}
td{{padding:3px 0;vertical-align:top}}.r{{text-align:right;white-space:nowrap}}.sub{{color:#666;font-size:12px}}
.tot td{{border-top:1px solid #ccc;font-weight:600}}.test{{background:#fde7db;color:#8a2c00;text-align:center;padding:4px;
font-weight:700;margin-bottom:8px}}.note{{font-size:12px;color:#444}}@media print{{.test{{-webkit-print-color-adjust:exact}}}}</style>
</head><body>{banner}<div class=c><h1>{_esc(config.SHOP_NAME)}</h1><div>{_esc(config.SHOP_CITY)}</div>
<div class=sub>{s['number']} · {(s['completed_at'] or s['created_at']).replace('T',' ')}</div></div><hr>
<table>{''.join(rows)}
<tr class=tot><td>Subtotal</td><td class=r>{fmt(s['subtotal_cents'])}</td></tr>
{f"<tr><td>Discounts</td><td class=r>-{fmt(s['discount_cents'])}</td></tr>" if s['discount_cents'] else ''}
<tr><td>Sales tax ({s['tax_label']})</td><td class=r>{fmt(s['tax_cents'])}</td></tr>
<tr class=tot><td>Total</td><td class=r>{fmt(s['total_cents'])}</td></tr>{tenders}{change}</table>
{held}<hr><div class=c>{_esc(config.RECEIPT_FOOTER)}</div></body></html>"""


def _esc(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def queue_receipt(conn, sid, channel):
    if channel not in ("email", "text", "print"):
        raise PosError("Channel must be email, text or print")
    s = get_sale(conn, sid)
    if s["status"] not in ("completed", "held"):
        raise PosError("Receipts go out once the sale is paid", 409)
    path = _outbox(conn, f"receipt_{channel}", sid, f"receipt-{s['number']}-{channel}.html", receipt_html(s))
    return {"queued": True, "channel": channel, "path": path,
            "note": "TEST: written to the outbox folder. Nothing was emailed or texted."}


# ---------------------------------------------------------------- end of day
def eod_report(conn, business_date=None, counted_cash_cents=None, opening_float_cents=0):
    sweep_auths(conn)
    bd = business_date or today().isoformat()
    sales = [get_sale(conn, r["id"]) for r in conn.execute("SELECT id FROM sales WHERE business_date=?", (bd,))]
    done = [s for s in sales if s["status"] == "completed"]
    held = [s for s in sales if s["status"] == "held"]
    voided = [s for s in sales if s["status"] == "voided"]
    taken = done + held   # money actually collected today (cash + captured cards)
    tenders = {"cash": 0, "card_present": 0, "card_keyed": 0}
    declined = 0
    for s in sales:
        for t in s["tenders"]:
            if t["status"] == "approved" and s in taken:
                tenders[t["type"]] = tenders.get(t["type"], 0) + t["amount_cents"]
            elif t["status"] == "declined":
                declined += 1
    by_cat = {}
    for s in done:
        for l in s["lines"]:
            c = by_cat.setdefault(l["category"], {"units": 0, "net_cents": 0})
            c["units"] += l["qty"]
            c["net_cents"] += l["net"]
    expected_cash = opening_float_cents + tenders["cash"]
    held_cash = sum(t["amount_cents"] for s in held for t in s["tenders"] if t["status"] == "approved")
    held_auth = sum(t["amount_cents"] for s in held for t in s["tenders"] if t["status"] == "authorized")
    attention = [a for a in auth_report(conn) if a["sale_id"] in {s["id"] for s in held}]
    rep = {
        "business_date": bd,
        "sales_completed": len(done), "sales_held": len(held), "sales_voided": len(voided),
        "gross_cents": sum(s["gross_cents"] for s in done),
        "discount_cents": sum(s["discount_cents"] for s in done),
        "net_sales_cents": sum(s["subtotal_cents"] for s in done),
        "taxable_cents": sum(s["taxable_cents"] for s in done),
        "nontaxable_cents": sum(s["subtotal_cents"] - s["taxable_cents"] for s in done),
        "tax_cents": sum(s["tax_cents"] for s in done),
        "total_cents": sum(s["total_cents"] for s in done),
        "held_cash_cents": held_cash,          # real money in the drawer for sales not yet released
        "held_auth_cents": held_auth,          # card authorizations only: NOT charged yet
        "tenders": tenders, "declined_card_attempts": declined,
        "by_category": by_cat,
        "firearms_released": sum(1 for s in done for l in s["lines"] if l["firearm"]),
        "held_sales": [{"number": s["number"], "paid_cents": s["paid_cents"],
                        "blockers": [b for l in s["lines"] if l["firearm"] for b in l["gate"]["blockers"]]}
                       for s in held],
        "auth_attention": attention,
        "book_drafts": [dict(r) for r in conn.execute(
            "SELECT o.path, s.number FROM outbox o JOIN sales s ON s.id=o.sale_id "
            "WHERE o.kind='book_disposition_draft' AND s.business_date=?", (bd,))],
        "opening_float_cents": opening_float_cents, "expected_cash_cents": expected_cash,
        "counted_cash_cents": counted_cash_cents,
        "over_short_cents": None if counted_cash_cents is None else counted_cash_cents - expected_cash,
        "tax_label": config.TAX_LABEL,
    }
    rep["accounting_preview"] = accounting_preview(rep)
    z = conn.execute("SELECT * FROM z_reports WHERE business_date=?", (bd,)).fetchone()
    rep["closed"] = bool(z)
    rep["closed_at"] = z["closed_at"] if z else None
    return rep


def accounting_preview(rep):
    """Shape of a daily accounting summary (a QuickBooks Online-style Sales Receipt + deposits). Preview only; nothing is posted."""
    lines = [{"item": f"POS {cat.replace('_', ' ').title()}", "amount": v["net_cents"] / 100, "qty": v["units"]}
             for cat, v in sorted(rep["by_category"].items())]
    return {
        "note": "PREVIEW ONLY. Nothing is posted. Have your bookkeeper map these lines before entering them.",
        "sales_receipt": {"txn_date": rep["business_date"], "customer": "POS Daily Sales",
                          "lines": lines, "sales_tax": rep["tax_cents"] / 100, "total": rep["total_cents"] / 100},
        "deposits": [
            {"account": "Undeposited Funds -> Cash drawer", "amount": rep["tenders"].get("cash", 0) / 100},
            {"account": "Undeposited Funds -> Card processor batch (match to the processor deposit; do not double-post)",
             "amount": (rep["tenders"].get("card_present", 0) + rep["tenders"].get("card_keyed", 0)) / 100},
        ],
        "held_customer_deposits_cash": rep["held_cash_cents"] / 100,
        "uncaptured_card_authorizations_not_booked": rep["held_auth_cents"] / 100,
    }


def close_day(conn, business_date=None, counted_cash_cents=None, opening_float_cents=0):
    bd = business_date or today().isoformat()
    if conn.execute("SELECT 1 FROM z_reports WHERE business_date=?", (bd,)).fetchone():
        raise PosError("Z report already closed for that date", 409)
    open_sales = conn.execute("SELECT COUNT(*) FROM sales s WHERE business_date=? AND status='open' "
                              "AND EXISTS(SELECT 1 FROM sale_lines WHERE sale_id=s.id)", (bd,)).fetchone()[0]
    if open_sales:
        raise PosError(f"{open_sales} open sale(s) with items. Finish or void them first.", 409)
    rep = eod_report(conn, bd, counted_cash_cents, opening_float_cents)
    conn.execute("INSERT INTO z_reports(business_date, counted_cash_cents, closed_at, snapshot_json) VALUES(?,?,?,?)",
                 (bd, counted_cash_cents, iso(), json.dumps(rep)))
    conn.commit()
    return eod_report(conn, bd, counted_cash_cents, opening_float_cents)
