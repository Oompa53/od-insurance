import sqlite3
import time
from contextlib import contextmanager

DB_FILE = "od_insurance.db"

def init_db():
    with get_db() as conn:
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS policies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            player_id TEXT,
            player_name TEXT,
            api_key TEXT,
            policy_type TEXT,
            premium INTEGER,
            start_time INTEGER,
            end_time INTEGER,
            max_claims INTEGER,
            has_overdose_x INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            created_at INTEGER
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            policy_id INTEGER,
            player_id TEXT,
            event_id TEXT,
            drug TEXT,
            timestamp INTEGER,
            status TEXT,
            source TEXT,
            payout INTEGER,
            paid_at INTEGER
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS clean_policies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            player_id TEXT,
            policy_id INTEGER,
            expired_at INTEGER
        )''')
        conn.commit()

@contextmanager
def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()

def register_policy(player_id, player_name, api_key, policy_type, premium, duration_hours, max_claims, has_overdose_x):
    now = int(time.time())
    end_time = now + (duration_hours * 3600)
    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE policies SET active = 0 WHERE player_id = ? AND policy_type = ? AND active = 1",
                  (player_id, policy_type))
        c.execute('''INSERT INTO policies 
            (player_id, player_name, api_key, policy_type, premium, start_time, end_time, max_claims, has_overdose_x, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (player_id, player_name, api_key, policy_type, premium, now, end_time, max_claims, int(has_overdose_x), now))
        conn.commit()
        return c.lastrowid

def get_player_policies(player_id):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM policies WHERE player_id = ? ORDER BY created_at DESC", (player_id,))
        return [dict(row) for row in c.fetchall()]

def get_player_claims(player_id):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM claims WHERE player_id = ? ORDER BY timestamp DESC", (player_id,))
        return [dict(row) for row in c.fetchall()]

def get_clean_policy_count(player_id, days=90):
    cutoff = int(time.time()) - (days * 86400)
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM clean_policies WHERE player_id = ? AND expired_at >= ?", (player_id, cutoff))
        return c.fetchone()[0]

def get_loyalty_bonus(player_id):
    count = get_clean_policy_count(player_id)

def add_claim(policy_id, player_id, payout_xanax, is_manual=False):
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            "INSERT INTO claims (policy_id, player_id, payout_xanax, claimed_at, is_manual) VALUES (?, ?, ?, ?, ?)",
            (policy_id, player_id, payout_xanax, int(time.time()), 1 if is_manual else 0)
        )
        conn.commit()
        return c.lastrowid

def get_admin_stats():
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM policies WHERE active = 1")
        active_policies = c.fetchone()[0]
        c.execute("SELECT COUNT(DISTINCT player_id) FROM policies")
        unique_customers = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM policies")
        total_policies = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM claims")
        total_claims = c.fetchone()[0]
        return {
            "active_policies": active_policies,
            "unique_customers": unique_customers,
            "total_policies_written": total_policies,
            "claims_paid": total_claims
        }
