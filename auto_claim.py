import time
import requests
import sqlite3
import os

DB_PATH = os.environ.get("DATABASE_URL", "od_insurance.db").replace("sqlite:///", "")
API_KEY = os.environ.get("TORN_API_KEY")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def check_player_for_od(player_id, since_timestamp):
    """Check a player's recent events for an overdose"""
    url = f"https://api.torn.com/user/{player_id}?selections=events&key={API_KEY}"
    try:
        r = requests.get(url, timeout=10)
        data = r.json()
        if "error" in data:
            print(f"API error for {player_id}: {data['error']}")
            return False, None
        events = data.get("events", {})
        for event in events.values():
            ts = event.get("timestamp", 0)
            if ts < since_timestamp:
                continue
            text = event.get("event", "").lower()
            if "overdose" in text:
                if any(drug in text for drug in ["xanax", "ecstasy", "vicodin", "lsd"]):
                    return True, text
        return False, None
    except Exception as e:
        print(f"Error checking {player_id}: {e}")
        return False, None

def process_claims():
    if not API_KEY:
        print("TORN_API_KEY not set")
        return

    now = int(time.time())
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT id, player_id, created_at, policy_type, claims_count, max_claims
            FROM policies
            WHERE active = 1 AND expires_at > ?
        """, (now,))
        active = c.fetchall()

        for policy in active:
            has_od, event_text = check_player_for_od(policy["player_id"], policy["created_at"])
            if has_od:
                # Check claim limit
                if policy["max_claims"] and policy["claims_count"] >= policy["max_claims"]:
                    print(f"Claim limit reached for policy {policy['id']}")
                    continue

                # Record the claim
                c.execute("""
                    INSERT INTO claims (policy_id, player_id, payout, created_at)
                    VALUES (?, ?, ?, ?)
                """, (policy["id"], policy["player_id"], 0, now))  # payout filled later

                c.execute("""
                    UPDATE policies SET claims_count = claims_count + 1
                    WHERE id = ?
                """, (policy["id"],))

                print(f"Claim recorded for player {policy['player_id']} on {policy['policy_type']}")

        conn.commit()

if __name__ == "__main__":
    print("Auto-claim checker started")
    while True:
        try:
            process_claims()
        except Exception as e:
            print("Error in main loop:", e)
        time.sleep(90)  # Check every 90 seconds
