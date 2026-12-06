
from flask import Flask, request, jsonify
from flask_cors import CORS
import os
import time
import requests
from database import init_db, register_policy, get_player_policies, get_clean_policy_count, add_claim, get_admin_stats

app = Flask(__name__)
CORS(app)

init_db()

TORN_API = "https://api.torn.com"

def verify_api_key(api_key):
    try:
        r = requests.get(f"{TORN_API}/user/?selections=basic&key={api_key}&comment=ODInsurance", timeout=10)
        data = r.json()
        if "error" in data:
            return None
        return data.get("player_id")
    except:
        return None

@app.route("/api/register", methods=["POST"])
def api_register():
    data = request.get_json()
    api_key = data.get("api_key")
    policy_type = data.get("policy_type")
    premium = data.get("premium", 1)

    player_id = verify_api_key(api_key)
    if not player_id:
        return jsonify({"error": "Invalid API key"}), 400

    try:
        policy_id = register_policy(player_id, policy_type, premium)
        return jsonify({"success": True, "policy_id": policy_id})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/history/<int:player_id>")
def api_history(player_id):
    try:
        policies = get_player_policies(player_id)
        return jsonify({"policies": policies})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/loyalty/<int:player_id>")
def api_loyalty(player_id):
    try:
        count = get_clean_policy_count(player_id)
        bonus = 0
        if count >= 20:
            bonus = 2
        elif count >= 10:
            bonus = 1
        return jsonify({
            "clean_policies_90d": count,
            "bonus_xanax": bonus
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/claim/manual", methods=["POST"])
def api_claim_manual():
    data = request.get_json()
    api_key = data.get("api_key")
    policy_id = data.get("policy_id")
    event_text = data.get("event_text", "")

    player_id = verify_api_key(api_key)
    if not player_id:
        return jsonify({"error": "Invalid API key"}), 400

    try:
        success = add_claim(player_id, policy_id, event_text, manual=True)
        if success:
            return jsonify({"success": True})
        else:
            return jsonify({"error": "Claim rejected (limit reached or policy inactive)"}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/admin/stats")
def api_admin_stats():
    key = request.args.get("key", "")
    if key != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    try:
        stats = get_admin_stats()
        return jsonify(stats)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/")
def home():
    return "OD Insurance API is running"

if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5000))
    print(f"Starting on 0.0.0.0:{port}")
    app.run(host="0.0.0.0", port=port, debug=False)
