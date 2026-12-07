"""SQLite schema + fake seed data. Every product, UPC, serial and A&D book ref here is made up (UPCs start 000000)."""
import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
  sku TEXT PRIMARY KEY,
  upc TEXT,
  name TEXT NOT NULL,
  brand TEXT,
  category TEXT NOT NULL,          -- accessory|ammo|service|long_gun|handgun|frame_receiver|nfa
  price_cents INTEGER NOT NULL,
  cost_cents INTEGER NOT NULL DEFAULT 0,
  qty_on_hand INTEGER NOT NULL DEFAULT 0,   -- POS/inventory count
  book_on_hand INTEGER,                       -- A&D book on-hand (read-only snapshot), serialized only
  taxable INTEGER NOT NULL DEFAULT 1,
  serialized INTEGER NOT NULL DEFAULT 0,
  source TEXT                                -- where the item came from (own stock, distributor feed, etc.)
);
CREATE INDEX IF NOT EXISTS ix_products_upc ON products(upc);

CREATE TABLE IF NOT EXISTS serial_items (
  serial TEXT PRIMARY KEY,
  sku TEXT NOT NULL REFERENCES products(sku),
  book_ref TEXT,                 -- A&D book / e-bound item number (fake)
  status TEXT NOT NULL DEFAULT 'in_stock',   -- in_stock|reserved|sold
  sale_id INTEGER
);

CREATE TABLE IF NOT EXISTS sales (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  number TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'open',       -- open|held|completed|voided
  cart_discount_type TEXT,                   -- pct|amt
  cart_discount_value INTEGER NOT NULL DEFAULT 0,  -- pct in basis points (1000=10%) or cents
  created_at TEXT NOT NULL,
  completed_at TEXT,
  business_date TEXT NOT NULL,
  register TEXT NOT NULL DEFAULT 'COUNTER-1',
  clerk TEXT NOT NULL DEFAULT 'owner'
);

CREATE TABLE IF NOT EXISTS sale_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sale_id INTEGER NOT NULL REFERENCES sales(id),
  sku TEXT NOT NULL,
  name TEXT NOT NULL,
  category TEXT NOT NULL,
  serial TEXT,
  qty INTEGER NOT NULL DEFAULT 1,
  unit_cents INTEGER NOT NULL,
  taxable INTEGER NOT NULL DEFAULT 1,
  disc_type TEXT,
  disc_value INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tenders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sale_id INTEGER NOT NULL REFERENCES sales(id),
  type TEXT NOT NULL,                -- cash|card_present|card_keyed   (card = TEST stub only)
  amount_cents INTEGER NOT NULL,     -- amount applied to the sale
  tendered_cents INTEGER,            -- cash handed over
  change_cents INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,              -- approved(captured/cash)|authorized(auth-only, not charged)|declined|voided|expired
  ref TEXT,                          -- TEST auth code
  created_at TEXT NOT NULL,
  auth_at TEXT,                      -- auth-only: when authorized
  auth_expires_at TEXT,              -- auth-only: auth_at + 30 days
  captured_at TEXT,                  -- when the money was actually taken
  note TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  role TEXT,
  action TEXT NOT NULL,
  sale_id INTEGER,
  detail TEXT
);

CREATE TABLE IF NOT EXISTS gate_checks (
  line_id INTEGER PRIMARY KEY REFERENCES sale_lines(id),
  sale_id INTEGER NOT NULL,
  check_system TEXT NOT NULL,        -- NICS|STATE|NFA_FORM4 (from config state_rules.check_system)
  form_4473_done INTEGER NOT NULL DEFAULT 0,
  id_verified INTEGER NOT NULL DEFAULT 0,
  age_ok INTEGER NOT NULL DEFAULT 0,
  form4_approved INTEGER NOT NULL DEFAULT 0,
  check_initiated_date TEXT,
  transaction_number TEXT,           -- NTN / state confirmation#
  approval_number TEXT,              -- state approval# (if the state issues one)
  result TEXT NOT NULL DEFAULT 'pending',   -- pending|proceed|delayed|denied|cancelled
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,                -- receipt_email|receipt_text|receipt_print|book_disposition_draft
  sale_id INTEGER,
  path TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS z_reports (
  business_date TEXT PRIMARY KEY,
  counted_cash_cents INTEGER,
  closed_at TEXT NOT NULL,
  snapshot_json TEXT NOT NULL
);
"""

# (sku, upc, name, brand, category, price, cost, qty, taxable, serials)
SEED = [
    ("ACC-MAG-P30", "000000100011", "30rd AR-Pattern Magazine 5.56 Black", "TestGear", "accessory", 1499, 1050, 24, 1, []),
    ("ACC-SLING-2PT", "000000100028", "2-Point Padded Sling Coyote", "Generic", "accessory", 3999, 2300, 6, 1, []),
    ("ACC-OPTIC-RD", "000000100035", "Micro Red Dot 2 MOA", "TestOptic", "accessory", 22999, 16500, 4, 1, []),
    ("ACC-CLEAN-KIT", "000000100042", "Universal Cleaning Kit", "Generic", "accessory", 2999, 1600, 10, 1, []),
    ("ACC-EARPRO", "000000100059", "Electronic Ear Pro", "Generic", "accessory", 5999, 3600, 8, 1, []),
    ("ACC-TARGETS", "000000100066", "Paper Targets 25pk", "Generic", "accessory", 899, 350, 30, 1, []),
    ("AMMO-9-115-50", "000000200010", "9mm 115gr FMJ 50rd", "TestAmmo", "ammo", 1699, 1150, 60, 1, []),
    ("AMMO-556-55-20", "000000200027", "5.56 NATO 55gr FMJ 20rd", "TestAmmo", "ammo", 1199, 800, 80, 1, []),
    ("AMMO-22-40-500", "000000200034", ".22 LR 40gr 500rd brick", "TestAmmo", "ammo", 3999, 2900, 12, 1, []),
    ("AMMO-308-150-20", "000000200041", ".308 Win 150gr SP 20rd", "TestAmmo", "ammo", 2899, 2000, 20, 1, []),
    ("SVC-XFER", "000000900016", "FFL Transfer Fee (incoming gun)", "Shop", "service", 3500, 0, 999, 1, []),
    ("SVC-BGFEE", "000000900023", "State Handgun Check Fee (pass-through)", "Shop", "service", 1000, 1000, 999, 0, []),
    ("LG-AR15-16", "000000300017", "AR-Style 16in 5.56 Rifle (TEST)", "TestArms", "long_gun", 52999, 44000, 2, 1,
        [("TEST-AR15-0001", "BK-T-1001"), ("TEST-AR15-0002", "BK-T-1002")]),
    ("LG-SHOT-12", "000000300024", "Pump 12ga 28in Shotgun (TEST)", "TestArms", "long_gun", 39999, 31000, 1, 1,
        [("TEST-SG12-0001", "BK-T-1003")]),
    ("LG-BOLT-308", "000000300031", "Bolt-Action .308 22in (TEST)", "TestArms", "long_gun", 69999, 56000, 1, 1,
        [("TEST-BA308-0001", "BK-T-1004")]),
    ("HG-9C-15", "000000400014", "Compact 9mm Pistol 15rd (TEST)", "TestArms", "handgun", 54999, 43000, 3, 1,
        [("TEST-HG9-0001", "BK-T-2001"), ("TEST-HG9-0002", "BK-T-2002"), ("TEST-HG9-0003", "BK-T-2003")]),
    ("HG-22-REV", "000000400021", ".22 LR Revolver 8-shot (TEST)", "TestArms", "handgun", 42999, 34000, 1, 1,
        [("TEST-REV22-0001", "BK-T-2004")]),
    ("FR-AR15-LWR", "000000500011", "AR-15 Stripped Lower Receiver (TEST)", "TestArms", "frame_receiver", 12999, 8500, 2, 1,
        [("TEST-LWR-0001", "BK-T-3001"), ("TEST-LWR-0002", "BK-T-3002")]),
    ("FR-PST-FCU", "000000500028", "Pistol Fire Control Unit / Frame (TEST)", "TestArms", "frame_receiver", 18999, 14000, 1, 1,
        [("TEST-FCU-0001", "BK-T-3003")]),
    ("NFA-CAN-556", "000000600018", "5.56 Suppressor (TEST, Form 4 transfer only)", "TestCan", "nfa", 89999, 68000, 1, 1,
        [("TEST-CAN556-0001", "BK-T-4001")]),
    ("NFA-CAN-9", "000000600025", "9mm Suppressor (TEST, Form 4 transfer only)", "TestCan", "nfa", 64999, 49000, 1, 1,
        [("TEST-CAN9-0001", "BK-T-4002")]),
]

def connect(path):
    if path != ":memory:":
        os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
        seed(conn)
    return conn

def seed(conn):
    for sku, upc, name, brand, cat, price, cost, qty, taxable, serials in SEED:
        serialized = 1 if serials else 0
        book = len(serials) if serials else None
        if serials:
            qty = len(serials)
        conn.execute(
            "INSERT INTO products(sku,upc,name,brand,category,price_cents,cost_cents,qty_on_hand,book_on_hand,taxable,serialized,source)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (sku, upc, name, brand, cat, price, cost, qty, book, taxable, serialized, "TEST seed"))
        for serial, ref in serials:
            conn.execute("INSERT INTO serial_items(serial,sku,book_ref) VALUES(?,?,?)", (serial, sku, ref))
    conn.commit()
