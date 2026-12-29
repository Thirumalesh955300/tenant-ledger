"""Operator CLI: python -m app.admin "Northbridge Advisory" alice write [timezone]"""
import hashlib
import secrets
import sys
from zoneinfo import ZoneInfo

from . import db


def create_key(firm: str, actor: str, role: str, tz: str = "Asia/Kolkata") -> str:
    ZoneInfo(tz)  # fail early on a bad zone name
    db.init()
    key = secrets.token_urlsafe(32)
    with db.connect(write=True) as conn:
        conn.execute("INSERT OR IGNORE INTO firms(name,tz) VALUES(?,?)", (firm, tz))
        firm_id = conn.execute("SELECT id FROM firms WHERE name=?", (firm,)).fetchone()[0]
        conn.execute("INSERT INTO api_keys(key_hash,firm_id,actor,role) VALUES(?,?,?,?)",
                     (hashlib.sha256(key.encode()).hexdigest(), firm_id, actor, role))
    return key


if __name__ == "__main__":
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    print(create_key(*sys.argv[1:]))
