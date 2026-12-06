cat > database.py << 'EOF'
import sqlite3
import time
import os

DB_PATH = os.environ.get("DATABASE_URL", "od_insurance.db").replace("sqlite:///", "")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS policies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id INTEGER,
                policy_type TEXT,
                created_at INTEGER,
                expires_at INTEGER,
                xanax_sent INTEGER,
                active INTEGER DEFAULT 1,
                claims_count INTEGER DEFAULT 0,
                max_claims INTEGER
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS claims (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                policy_id INTEGER,
                player_id INTEGER,
                payout INTEGER,
                created_at INTEGER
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

def register_policy(player_id, policy_type, start_time, xanax_sent, duration_seconds, max_claims=None):
    expires_at = start_time + duration_seconds
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            """INSERT INTO policies 
               (player_id, policy_type, created_at, expires_at, xanax_sent, max_claims) 
               VALUES (?, ?, ?, ?, ?, ?)""",
            (player_id, policy_type, start_time, expires_at, xanax_sent, max_claims)
        )
        conn.commit()
        return c.lastrowid

def get_policy_history(player_id):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM policies WHERE player_id = ? ORDER BY created_at DESC", (player_id,))
        return [dict(row) for row in c.fetchall()]

def get_clean_policy_count(player_id, days=90):
    cutoff = int(time.time()) - (days * 86400)
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            "SELECT COUNT(*) FROM clean_policies WHERE player_id = ? AND expired_at >= ?",
            (player_id, cutoff)
        )
        return c.fetchone()[0]
EOF
