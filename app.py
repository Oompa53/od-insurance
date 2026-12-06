from flask import Flask, request, jsonify
from flask_cors import CORS
import time
import sqlite3
import os

app = Flask(__name__)
CORS(app)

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
                player_id INTEGER NOT NULL,
                policy_type TEXT NOT NULL,
                message TEXT,
                xanax_sent INTEGER,
                premium INTEGER,
                duration_hours INTEGER,
                max_claims INTEGER,
                has_overdose_x INTEGER DEFAULT 0,
                active INTEGER DEFAULT 1,
                claims_count INTEGER DEFAULT 0,
                created_at INTEGER,
                expires_at INTEGER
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
                policy_id INTEGER,
                expired_at INTEGER
            )
        """)
        conn.commit()

init_db()

def register_policy(player_id, message, xanax_sent, policy_type, premium, duration_hours, max_claims, has_overdose_x):
    now = int(time.time())
    expires_at = now + (duration_hours * 3600)
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            INSERT INTO policies 
            (player_id, policy_type, message, xanax_sent, premium, duration_hours, max_claims, has_overdose_x, active, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
        """, (player_id, policy_type, message, xanax_sent, premium, duration_hours, max_claims, 1 if has_overdose_x else 0, now, expires_at))
        conn.commit()
        return c.lastrowid

@app.route('/api/register', methods=['POST'])
def register():
    data = request.get_json()
    if not data:
        return jsonify({"success": False, "error": "No JSON data"}), 400

    player_id = data.get('player_id')
    message = data.get('message')
    xanax_sent = data.get('xanax_sent')
    policy_type = data.get('policy_type')
    premium = data.get('premium')
    duration_hours = data.get('duration_hours')
    max_claims = data.get('max_claims', 0)
    has_overdose_x = data.get('has_overdose_x', False)

    if not all([player_id, message, xanax_sent, policy_type, premium, duration_hours is not None]):
        return jsonify({"success": False, "error": "Missing required fields"}), 400

    try:
        register_policy(
            player_id=player_id,
            message=message,
            xanax_sent=xanax_sent,
            policy_type=policy_type,
            premium=premium,
            duration_hours=duration_hours,
            max_claims=max_claims,
            has_overdose_x=has_overdose_x
        )
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/history/<int:player_id>', methods=['GET'])
def get_history(player_id):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT policy_type, xanax_sent, active, created_at, expires_at, claims_count
            FROM policies 
            WHERE player_id = ? 
            ORDER BY created_at DESC
        """, (player_id,))
        rows = c.fetchall()
        history = []
        for row in rows:
            history.append({
                "policy_type": row["policy_type"],
                "xanax_sent": row["xanax_sent"],
                "active": bool(row["active"]),
                "claims_count": row["claims_count"],
                "created_at": row["created_at"],
                "expires_at": row["expires_at"]
            })
        return jsonify(history)

@app.route('/api/loyalty/<int:player_id>', methods=['GET'])
def get_loyalty(player_id):
    cutoff = int(time.time()) - (90 * 86400)
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT COUNT(*) as count 
            FROM clean_policies 
            WHERE player_id = ? AND expired_at >= ?
        """, (player_id, cutoff))
        count = c.fetchone()["count"]
    
    bonus = 0
    if count >= 20:
        bonus = 2
    elif count >= 10:
        bonus = 1
    
    return jsonify({
        "clean_policies_90d": count,
        "bonus_xanax": bonus
    })

@app.route('/api/claim/manual', methods=['POST'])
def manual_claim():
    data = request.get_json()
    # Placeholder – expand later for real claim processing
    return jsonify({"success": True, "message": "Manual claim received"})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 5000)))
