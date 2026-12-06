import time
import requests
import sqlite3
import os

DB_PATH = os.environ.get("DATABASE_URL", "od_insurance.db").replace("sqlite:///", "")
API_KEY = os.environ.get("TORN_API_KEY")  # Your own API key with events access

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def check_for_overdoses():
    if not API_KEY:
        print("No TORN_API_KEY set")
        return

    # Get recent events (last 5 minutes worth)
    url = f"https://api.torn.com/user/?selections=events&key={API_KEY}"
    try:
        r = requests.get(url, timeout=10)
        data = r.json()
        events = data.get("events", {})
    except Exception as e:
        print("API error:", e)
        return

    now = int(time.time())
    with get_db() as conn:
        c = conn.cursor()
        # Get all active policies
        c.execute("SELECT * FROM policies WHERE active = 1 AND expires_at > ?", (now,))
        active_policies = c.fetchall()

        for event_id, event in events.items():
            event_text = event.get("event", "").lower()
            event_time = event.get("timestamp", 0)

            # Look for overdose events
            if "overdose" in event_text and "xanax" in event_text or "ecstasy" in event_text or "vicodin" in event_text or "lsd" in event_text:
                player_id = data.get("player_id")  # Note: this needs your own key or a different approach
                # In production you'll want to check events per player more carefully

                for policy in active_policies:
                    if policy["player_id"] == player_id and event_time >= policy["created_at"]:
                        # Simple claim logic – expand this later
                        print(f"Potential claim for player {player_id} on policy {policy['id']}")

if __name__ == "__main__":
    while True:
        check_for_overdoses()
        time.sleep(60)  # Check every 60 seconds
