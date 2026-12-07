"""Backdate card authorizations in a TEST db so the Held tab's "Auth expiring" list has something to show.
Usage: python3 tools/seed_expiring_demo.py path/to/test.sqlite3   (creates the db with fake data if missing)
"""
import os, sys
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from counter_pos import core, db

path = sys.argv[1]
conn = db.connect(path)
now = datetime.now()
def held_sale(sku, days_old):
    sid = core.new_sale(conn)["id"]
    core.add_line(conn, sid, sku)
    core.add_tender(conn, sid, "card_present")
    a = (now - timedelta(days=days_old)).isoformat(timespec="seconds")
    e = (now - timedelta(days=days_old) + timedelta(days=30)).isoformat(timespec="seconds")
    conn.execute("UPDATE tenders SET auth_at=?, auth_expires_at=?, created_at=? WHERE sale_id=?", (a, e, a, sid))
    conn.commit()
held_sale("HG-22-REV", 12)    # fresh enough: not listed
held_sale("HG-9C-15", 24)     # expiring
held_sale("FR-AR15-LWR", 28)  # critical
print("seeded", path)
