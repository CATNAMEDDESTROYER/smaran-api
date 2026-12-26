import os
from flask import Flask, request, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
from supabase import create_client, Client

load_dotenv()

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_SECRET_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("Missing SUPABASE_URL or SUPABASE_SECRET_KEY in environment.")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

app = Flask(__name__)
CORS(app)


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "smaran-api"}), 200


# --- PROFILES ---
@app.route("/api/profiles", methods=["POST"])
def create_profile():
    data = request.get_json(silent=True) or {}
    if not data.get("full_name"):
        return jsonify({"error": "full_name is required"}), 400

    try:
        res = supabase.table("profiles").insert({
            "full_name": data["full_name"],
            "role": data.get("role", "user"),
            "preferred_language": data.get("preferred_language", "en"),
            "phone": data.get("phone"),
        }).execute()
        return jsonify(res.data[0]), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# --- REMINDERS ---
@app.route("/api/users/<user_id>/reminders", methods=["GET"])
def get_reminders(user_id):
    try:
        res = (
            supabase.table("reminders")
            .select("*")
            .eq("user_id", user_id)
            .order("scheduled_at")
            .execute()
        )
        return jsonify(res.data), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reminders", methods=["POST"])
def create_reminder():
    data = request.get_json(silent=True) or {}
    required = ("user_id", "title", "scheduled_at")
    if not all(data.get(field) for field in required):
        return jsonify({"error": "user_id, title, and scheduled_at are required"}), 400

    try:
        res = supabase.table("reminders").insert({
            "user_id": data["user_id"],
            "title": data["title"],
            "notes": data.get("notes", ""),
            "scheduled_at": data["scheduled_at"],  # ISO-8601 e.g. 2026-12-25T09:00:00+05:30
        }).execute()
        return jsonify(res.data[0]), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reminders/<reminder_id>", methods=["PATCH"])
def update_reminder(reminder_id):
    data = request.get_json(silent=True) or {}
    allowed = {"title", "notes", "scheduled_at", "is_completed"}
    updates = {k: v for k, v in data.items() if k in allowed}

    if not updates:
        return jsonify({"error": "No valid fields provided to update"}), 400

    try:
        res = (
            supabase.table("reminders")
            .update(updates)
            .eq("id", reminder_id)
            .execute()
        )
        if not res.data:
            return jsonify({"error": "Reminder not found"}), 404
        return jsonify(res.data[0]), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reminders/<reminder_id>", methods=["DELETE"])
def delete_reminder(reminder_id):
    try:
        res = supabase.table("reminders").delete().eq("id", reminder_id).execute()
        if not res.data:
            return jsonify({"error": "Reminder not found"}), 404
        return jsonify({"deleted": True, "id": reminder_id}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# --- MEMORIES ---
@app.route("/api/users/<user_id>/memories", methods=["GET"])
def get_memories(user_id):
    try:
        res = (
            supabase.table("memories")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .execute()
        )
        return jsonify(res.data), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/memories", methods=["POST"])
def create_memory():
    data = request.get_json(silent=True) or {}
    if not data.get("user_id") or not data.get("title"):
        return jsonify({"error": "user_id and title are required"}), 400

    try:
        res = supabase.table("memories").insert({
            "user_id": data["user_id"],
            "title": data["title"],
            "description": data.get("description", ""),
            "media_url": data.get("media_url"),
        }).execute()
        return jsonify(res.data[0]), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
