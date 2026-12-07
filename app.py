from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import sqlite3, os, time

app = Flask(__name__)
CORS(app)
DB = "od_insurance.db"

def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS policies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            player_id INTEGER,
            message TEXT,
            xanax_sent INTEGER,
            policy_type TEXT,
            premium INTEGER,
            duration_hours INTEGER,
            max_claims INTEGER,
            has_overdose_x INTEGER,
            created_at INTEGER,
            expires_at INTEGER,
            claims_count INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1
        )""")
        conn.commit()

init_db()

@app.route("/")
def index():
    return send_from_directory(".", "index.html")

@app.route("/api/register", methods=["POST"])
def register():
    data = request.json
    now = int(time.time())
    expires = now + data["duration_hours"] * 3600
    with get_db() as conn:
        conn.execute("""INSERT INTO policies 
            (player_id, message, xanax_sent, policy_type, premium, duration_hours, max_claims, has_overdose_x, created_at, expires_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (data["player_id"], data["message"], data["xanax_sent"], data["policy_type"],
             data["premium"], data["duration_hours"], data["max_claims"],
             1 if data.get("has_overdose_x") else 0, now, expires))
        conn.commit()
    return jsonify({"success": True})

@app.route("/api/history/<int:pid>")
def history(pid):
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM policies WHERE player_id=? ORDER BY created_at DESC", (pid,)).fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/loyalty/<int:pid>")
def loyalty(pid):
    return jsonify({"bonus": 0})

@app.route("/api/claim/manual", methods=["POST"])
def manual_claim():
    return jsonify({"message": "Manual claim received (demo)"})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
