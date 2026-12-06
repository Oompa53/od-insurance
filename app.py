import sqlite3
import time
from contextlib import contextmanager

DB_NAME = "insurance.db"

@contextmanager
def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()

def init_db():
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS policies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id INTEGER,
                policy_type TEXT,
                premium INTEGER,
                created_at INTEGER,
                end_time INTEGER,
                max_claims INTEGER,
                active INTEGER DEFAULT 1
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS claims (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id INTEGER,
                policy_id INTEGER,
                event_text TEXT,
                created_at INTEGER,
                manual INTEGER
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS clean_policies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id INTEGER,
                expired_at INTEGER
            )
        """)
        conn.commit()

def register_policy(player_id, policy_type, premium):
    now = int(time.time())
    durations = {
        "Ecstasy": 7200,
        "48-hour": 172800,
        "Full Happy Jump": 259200,
        "7-day": 604800,
        "30-day": 2592000
    }
    max_claims_map = {
        "Ecstasy": 1,
        "48-hour": 2,
        "Full Happy Jump": 1,
        "7-day": 2,
        "30-day": 4
    }
    duration = durations.get(policy_type, 7200)
    max_claims = max_claims_map.get(policy_type, 1)
    end_time = now + duration

    with get_db() as conn:
        c = conn.cursor()
        # Deactivate older policies of same type
        c.execute("""
            UPDATE policies SET active = 0
            WHERE player_id = ? AND policy_type = ? AND active = 1
        """, (player_id, policy_type))
        c.execute("""
            INSERT INTO policies (player_id, policy_type, premium, created_at, end_time, max_claims, active)
            VALUES (?, ?, ?, ?, ?, ?, 1)
        """, (player_id, policy_type, premium, now, end_time, max_claims))
        conn.commit()
        return c.lastrowid

def get_player_policies(player_id):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT id, policy_type, premium, created_at, end_time, max_claims, active
            FROM policies
            WHERE player_id = ?
            ORDER BY created_at DESC
            LIMIT 50
        """, (player_id,))
        rows = c.fetchall()
        return [dict(row) for row in rows]

def get_clean_policy_count(player_id, days=90):
    cutoff = int(time.time()) - (days * 86400)
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT COUNT(*) FROM clean_policies
            WHERE player_id = ? AND expired_at >= ?
        """, (player_id, cutoff))
        return c.fetchone()[0]

def add_claim(player_id, policy_id, event_text, manual=False):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT max_claims, active FROM policies
            WHERE id = ? AND player_id = ?
        """, (policy_id, player_id))
        row = c.fetchone()
        if not row or row["active"] != 1:
            return False

        c.execute("""
            SELECT COUNT(*) FROM claims WHERE policy_id = ?
        """, (policy_id,))
        claim_count = c.fetchone()[0]
        if claim_count >= row["max_claims"]:
            return False

        now = int(time.time())
        c.execute("""
            INSERT INTO claims (player_id, policy_id, event_text, created_at, manual)
            VALUES (?, ?, ?, ?, ?)
        """, (player_id, policy_id, event_text, now, 1 if manual else 0))
        conn.commit()
        return True

def get_admin_stats():
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM policies WHERE active = 1")
        active = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM policies")
        total = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM claims")
        claims = c.fetchone()[0]
        c.execute("SELECT COUNT(DISTINCT player_id) FROM policies")
        customers = c.fetchone()[0]
        c.execute("""
            SELECT id, player_id, policy_type, premium, created_at, active
            FROM policies ORDER BY created_at DESC LIMIT 20
        """)
        recent = [dict(row) for row in c.fetchall()]
        return {
            "active_policies": active,
            "total_policies": total,
            "claims_paid": claims,
            "unique_customers": customers,
            "recent_policies": recent
        }