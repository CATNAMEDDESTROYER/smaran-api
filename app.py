import os
from functools import wraps
from uuid import UUID

from dotenv import load_dotenv
from flask import Flask, g, jsonify, request
from flask_cors import CORS
from supabase import Client, create_client

load_dotenv()

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_SECRET_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("Missing SUPABASE_URL or SUPABASE_SECRET_KEY in environment.")

# Dedicated service_role client for DB queries ONLY. Never call sign_in/sign_up on it.
db: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

app = Flask(__name__)
CORS(app)


def make_auth_client() -> Client:
    """Isolated client for auth calls so user sessions never mutate `db`."""
    return create_client(SUPABASE_URL, SUPABASE_KEY)


def is_valid_uuid(value) -> bool:
    try:
        UUID(str(value))
        return True
    except (ValueError, TypeError):
        return False


def clean_optional_text(value):
    text = (value or "").strip() if isinstance(value, str) else None
    return text or None


def get_bearer_token():
    auth_header = request.headers.get("Authorization", "")
    parts = auth_header.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def format_session(session, user):
    meta = getattr(user, "user_metadata", None) or {}
    return {
        "access_token": session.access_token,
        "refresh_token": session.refresh_token,
        "expires_in": session.expires_in,
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": meta.get("full_name", ""),
        },
    }


def get_profile_by_auth_user(auth_user_id: str):
    res = (
        db.table("profiles")
        .select("*")
        .eq("auth_user_id", auth_user_id)
        .limit(1)
        .execute()
    )
    return res.data[0] if res.data else None


def get_linked_elders(caregiver_profile_id: str):
    links_res = (
        db.table("caregiver_links")
        .select("user_id")
        .eq("caregiver_id", caregiver_profile_id)
        .execute()
    )
    elder_ids = [row["user_id"] for row in (links_res.data or [])]
    if not elder_ids:
        return []
    elders_res = (
        db.table("profiles")
        .select("*")
        .in_("id", elder_ids)
        .order("created_at")
        .execute()
    )
    return elders_res.data or []


def can_access_user(auth_user_id: str, target_user_id: str) -> bool:
    if not is_valid_uuid(target_user_id):
        return False
    my_profile = get_profile_by_auth_user(auth_user_id)
    if not my_profile:
        return False
    if my_profile["id"] == target_user_id:
        return True
    link_res = (
        db.table("caregiver_links")
        .select("id")
        .eq("caregiver_id", my_profile["id"])
        .eq("user_id", target_user_id)
        .limit(1)
        .execute()
    )
    return bool(link_res.data)


def require_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token = get_bearer_token()
        if not token:
            return jsonify({"error": "Missing Authorization Bearer token"}), 401
        try:
            auth_res = make_auth_client().auth.get_user(token)
            user = getattr(auth_res, "user", None)
            if not user:
                return jsonify({"error": "Invalid or expired session"}), 401
            g.auth_user = user
            g.auth_user_id = user.id
        except Exception:
            return jsonify({"error": "Invalid or expired session"}), 401
        return fn(*args, **kwargs)

    return wrapper


# --- PUBLIC ---
@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "smaran-api"}), 200


# --- AUTH ---
@app.route("/api/auth/signup", methods=["POST"])
def auth_signup():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    full_name = (data.get("full_name") or "").strip()

    if not email or "@" not in email:
        return jsonify({"error": "A valid email address is required"}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400

    try:
        payload = {"email": email, "password": password}
        if full_name:
            payload["options"] = {"data": {"full_name": full_name}}

        res = make_auth_client().auth.sign_up(payload)
        user = getattr(res, "user", None)
        session = getattr(res, "session", None)

        if session and user:
            return jsonify({"needs_email_verification": False, **format_session(session, user)}), 201

        identities = getattr(user, "identities", None)
        if user is not None and identities == []:
            return jsonify({
                "needs_email_verification": True,
                "email": email,
                "message": "If this email is new, check your inbox for a 6-digit code. If you already signed up, try logging in.",
            }), 200

        return jsonify({
            "needs_email_verification": True,
            "email": email,
            "message": "Verification code sent. Enter the 6-digit code from your email.",
        }), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/auth/verify", methods=["POST"])
def auth_verify():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    code = str(data.get("code") or data.get("token") or "").strip()

    if not email or "@" not in email:
        return jsonify({"error": "A valid email address is required"}), 400
    if not code.isdigit() or len(code) != 6:
        return jsonify({"error": "Please enter the 6-digit code from your email."}), 400

    try:
        res = make_auth_client().auth.verify_otp({
            "email": email,
            "token": code,
            "type": "signup",
        })
        user = getattr(res, "user", None)
        session = getattr(res, "session", None)
        if session and user:
            return jsonify({"verified": True, **format_session(session, user)}), 200
        return jsonify({
            "verified": True,
            "message": "Email verified. You can now sign in.",
        }), 200
    except Exception as e:
        msg = str(e).lower()
        if "expired" in msg or "invalid" in msg or "token" in msg:
            return jsonify({"error": "Invalid or expired code. Please check it or tap Resend code."}), 400
        return jsonify({"error": str(e)}), 400


@app.route("/api/auth/resend", methods=["POST"])
def auth_resend():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    if not email or "@" not in email:
        return jsonify({"error": "A valid email address is required"}), 400

    try:
        make_auth_client().auth.resend({"type": "signup", "email": email})
        return jsonify({"message": "If your account is unverified, a new 6-digit verification code has been sent."}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({"error": "Email and password are required"}), 400

    try:
        res = make_auth_client().auth.sign_in_with_password({
            "email": email,
            "password": password,
        })
        if not res.session or not res.user:
            return jsonify({"error": "Login failed. Please try again."}), 401
        return jsonify(format_session(res.session, res.user)), 200
    except Exception as e:
        msg = str(e)
        if "confirm" in msg.lower():
            return jsonify({
                "error": "Please verify your email first using the 6-digit code sent to your inbox.",
                "needs_email_verification": True,
            }), 403
        if "invalid" in msg.lower():
            return jsonify({"error": "Invalid email or password."}), 401
        return jsonify({"error": msg}), 400


@app.route("/api/auth/refresh", methods=["POST"])
def auth_refresh():
    data = request.get_json(silent=True) or {}
    refresh_token = (data.get("refresh_token") or "").strip()
    if not refresh_token:
        return jsonify({"error": "refresh_token is required"}), 400

    try:
        res = make_auth_client().auth.refresh_session(refresh_token)
        if not res.session or not res.user:
            return jsonify({"error": "Session expired. Please sign in again."}), 401
        return jsonify(format_session(res.session, res.user)), 200
    except Exception:
        return jsonify({"error": "Session expired. Please sign in again."}), 401


# --- ACCOUNT & PROFILES ---
@app.route("/api/me", methods=["GET"])
@require_auth
def get_me():
    try:
        profile = get_profile_by_auth_user(g.auth_user_id)
        elders = get_linked_elders(profile["id"]) if profile else []
        meta = getattr(g.auth_user, "user_metadata", None) or {}
        return jsonify({
            "auth_user": {
                "id": g.auth_user_id,
                "email": g.auth_user.email,
                "full_name": meta.get("full_name", ""),
            },
            "profile": profile,
            "elders": elders,
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/me/setup", methods=["POST"])
@require_auth
def setup_account():
    data = request.get_json(silent=True) or {}
    caregiver_name = (data.get("caregiver_name") or "").strip()
    preferred_language = (data.get("preferred_language") or "en").strip() or "en"
    phone = clean_optional_text(data.get("phone"))
    elder_name = (data.get("elder_name") or "").strip()
    elder_language = (data.get("elder_language") or preferred_language).strip() or preferred_language

    if not caregiver_name:
        return jsonify({"error": "caregiver_name is required"}), 400

    try:
        profile = get_profile_by_auth_user(g.auth_user_id)
        if profile:
            updated = (
                db.table("profiles")
                .update({
                    "full_name": caregiver_name,
                    "preferred_language": preferred_language,
                    "phone": phone,
                })
                .eq("id", profile["id"])
                .execute()
            )
            profile = updated.data[0]
        else:
            created = (
                db.table("profiles")
                .insert({
                    "full_name": caregiver_name,
                    "role": "caregiver",
                    "preferred_language": preferred_language,
                    "phone": phone,
                    "auth_user_id": g.auth_user_id,
                })
                .execute()
            )
            profile = created.data[0]

        elders = get_linked_elders(profile["id"])
        if elder_name and not elders:
            elder_res = (
                db.table("profiles")
                .insert({
                    "full_name": elder_name,
                    "role": "user",
                    "preferred_language": elder_language,
                })
                .execute()
            )
            elder = elder_res.data[0]
            db.table("caregiver_links").insert({
                "caregiver_id": profile["id"],
                "user_id": elder["id"],
            }).execute()
            elders = [elder]

        return jsonify({"profile": profile, "elders": elders}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/me/elders", methods=["POST"])
@require_auth
def add_elder():
    data = request.get_json(silent=True) or {}
    full_name = (data.get("full_name") or "").strip()
    if not full_name:
        return jsonify({"error": "full_name is required"}), 400

    try:
        profile = get_profile_by_auth_user(g.auth_user_id)
        if not profile:
            return jsonify({"error": "Complete caregiver setup first via /api/me/setup"}), 400

        elder_res = (
            db.table("profiles")
            .insert({
                "full_name": full_name,
                "role": "user",
                "preferred_language": (data.get("preferred_language") or "en").strip() or "en",
                "phone": clean_optional_text(data.get("phone")),
            })
            .execute()
        )
        elder = elder_res.data[0]
        db.table("caregiver_links").insert({
            "caregiver_id": profile["id"],
            "user_id": elder["id"],
        }).execute()
        return jsonify(elder), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/profiles", methods=["POST"])
@require_auth
def create_profile():
    data = request.get_json(silent=True) or {}
    full_name = (data.get("full_name") or "").strip()
    role = data.get("role", "caregiver")

    if not full_name:
        return jsonify({"error": "full_name is required"}), 400
    if role not in ("user", "caregiver"):
        return jsonify({"error": "role must be 'user' or 'caregiver'"}), 400

    phone = clean_optional_text(data.get("phone"))

    try:
        my_profile = get_profile_by_auth_user(g.auth_user_id)
        if role == "caregiver":
            if my_profile:
                res = (
                    db.table("profiles")
                    .update({
                        "full_name": full_name,
                        "preferred_language": data.get("preferred_language", "en"),
                        "phone": phone,
                    })
                    .eq("id", my_profile["id"])
                    .execute()
                )
                return jsonify(res.data[0]), 200
            res = (
                db.table("profiles")
                .insert({
                    "full_name": full_name,
                    "role": "caregiver",
                    "preferred_language": data.get("preferred_language", "en"),
                    "phone": phone,
                    "auth_user_id": g.auth_user_id,
                })
                .execute()
            )
            return jsonify(res.data[0]), 201

        if not my_profile:
            return jsonify({"error": "Complete caregiver setup first before adding an elder profile"}), 400
        elder_res = (
            db.table("profiles")
            .insert({
                "full_name": full_name,
                "role": "user",
                "preferred_language": data.get("preferred_language", "en"),
                "phone": phone,
            })
            .execute()
        )
        elder = elder_res.data[0]
        db.table("caregiver_links").insert({
            "caregiver_id": my_profile["id"],
            "user_id": elder["id"],
        }).execute()
        return jsonify(elder), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# --- REMINDERS ---
@app.route("/api/users/<user_id>/reminders", methods=["GET"])
@require_auth
def get_reminders(user_id):
    if not is_valid_uuid(user_id):
        return jsonify({"error": "Invalid user_id"}), 400
    if not can_access_user(g.auth_user_id, user_id):
        return jsonify({"error": "Forbidden"}), 403

    try:
        res = (
            db.table("reminders")
            .select("*")
            .eq("user_id", user_id)
            .order("scheduled_at")
            .execute()
        )
        return jsonify(res.data), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reminders", methods=["POST"])
@require_auth
def create_reminder():
    data = request.get_json(silent=True) or {}
    required = ("user_id", "title", "scheduled_at")
    if not all(data.get(field) for field in required):
        return jsonify({"error": "user_id, title, and scheduled_at are required"}), 400
    if not is_valid_uuid(data["user_id"]):
        return jsonify({"error": "Invalid user_id"}), 400
    if not can_access_user(g.auth_user_id, data["user_id"]):
        return jsonify({"error": "Forbidden"}), 403

    try:
        res = db.table("reminders").insert({
            "user_id": data["user_id"],
            "title": data["title"],
            "notes": data.get("notes", ""),
            "scheduled_at": data["scheduled_at"],
        }).execute()
        return jsonify(res.data[0]), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reminders/<reminder_id>", methods=["PATCH"])
@require_auth
def update_reminder(reminder_id):
    if not is_valid_uuid(reminder_id):
        return jsonify({"error": "Invalid reminder_id"}), 400

    data = request.get_json(silent=True) or {}
    allowed = {"title", "notes", "scheduled_at", "is_completed"}
    updates = {k: v for k, v in data.items() if k in allowed}
    if not updates:
        return jsonify({"error": "No valid fields provided to update"}), 400

    try:
        existing = (
            db.table("reminders")
            .select("id, user_id")
            .eq("id", reminder_id)
            .limit(1)
            .execute()
        )
        if not existing.data:
            return jsonify({"error": "Reminder not found"}), 404
        if not can_access_user(g.auth_user_id, existing.data[0]["user_id"]):
            return jsonify({"error": "Forbidden"}), 403

        res = (
            db.table("reminders")
            .update(updates)
            .eq("id", reminder_id)
            .execute()
        )
        return jsonify(res.data[0]), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reminders/<reminder_id>", methods=["DELETE"])
@require_auth
def delete_reminder(reminder_id):
    if not is_valid_uuid(reminder_id):
        return jsonify({"error": "Invalid reminder_id"}), 400

    try:
        existing = (
            db.table("reminders")
            .select("id, user_id")
            .eq("id", reminder_id)
            .limit(1)
            .execute()
        )
        if not existing.data:
            return jsonify({"error": "Reminder not found"}), 404
        if not can_access_user(g.auth_user_id, existing.data[0]["user_id"]):
            return jsonify({"error": "Forbidden"}), 403

        db.table("reminders").delete().eq("id", reminder_id).execute()
        return jsonify({"deleted": True, "id": reminder_id}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# --- MEMORIES ---
@app.route("/api/users/<user_id>/memories", methods=["GET"])
@require_auth
def get_memories(user_id):
    if not is_valid_uuid(user_id):
        return jsonify({"error": "Invalid user_id"}), 400
    if not can_access_user(g.auth_user_id, user_id):
        return jsonify({"error": "Forbidden"}), 403

    try:
        res = (
            db.table("memories")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .execute()
        )
        return jsonify(res.data), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/memories", methods=["POST"])
@require_auth
def create_memory():
    data = request.get_json(silent=True) or {}
    if not data.get("user_id") or not data.get("title"):
        return jsonify({"error": "user_id and title are required"}), 400
    if not is_valid_uuid(data["user_id"]):
        return jsonify({"error": "Invalid user_id"}), 400
    if not can_access_user(g.auth_user_id, data["user_id"]):
        return jsonify({"error": "Forbidden"}), 403

    try:
        res = db.table("memories").insert({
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
