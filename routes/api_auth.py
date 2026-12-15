import os
import re
import json
import time
import hmac
import hashlib
import base64
import random
import tempfile
import threading
import urllib.request
import urllib.error
from datetime import datetime
from flask import Blueprint, request, jsonify, session, redirect, current_app, render_template_string
from werkzeug.security import generate_password_hash
from urllib.parse import urlencode, quote
from database import db
from config import Config
from routes.email_service import send_email, build_verification_code_email, is_smtp_configured, verify_reminder_email

auth_bp = Blueprint('auth_bp', __name__)


@auth_bp.after_request
def _no_store_auth_responses(response):
    """Prevent browser/CDN caches from serving another user's auth or profile payload."""
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    return response

USER_PROFILES_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'user_profiles.json')
_TMP_PROFILES_FILE = os.path.join(tempfile.gettempdir(), 'collegehub_user_profiles.json')
_RUNTIME_PROFILES = {}
_PROFILE_LOCK = threading.Lock()


def _stable_hash_num(value):
    """Deterministic 4-digit applicant suffix consistent across restarts and serverless workers."""
    digest = hashlib.md5(str(value or '').strip().lower().encode('utf-8')).hexdigest()[:8]
    return int(digest, 16) % 9000 + 1000


def _json_dict():
    """Safely parse request JSON body as a dictionary, never raising on non-dict JSON."""
    raw = request.get_json(silent=True)
    return raw if isinstance(raw, dict) else {}


def _clean_str(val, default=""):
    if val is None:
        return default
    return str(val).strip()


def derive_name_from_email(email_or_id):
    """Derive a friendly human display name from an email address or username."""
    if not email_or_id:
        return "Student Applicant"
    clean = email_or_id.strip()
    if '@' in clean:
        local_part = clean.split('@')[0]
    else:
        local_part = clean
    words = re.split(r'[._\-+]', local_part)
    capitalized = [w.capitalize() for w in words if w and not w.isdigit()]
    if capitalized:
        return " ".join(capitalized)
    return clean.capitalize()


def compute_initials(name):
    """Compute 2-letter uppercase initials from full name."""
    parts = (name or "").strip().split()
    if len(parts) >= 2:
        return f"{parts[0][0].upper()}{parts[-1][0].upper()}"
    elif len(parts) == 1 and len(parts[0]) > 0:
        return parts[0][:2].upper()
    return "ST"


def load_user_profiles():
    """Load persistent user profiles from JSON storage with serverless /tmp fallback."""
    profiles = {}
    if os.path.exists(USER_PROFILES_FILE):
        try:
            with open(USER_PROFILES_FILE, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    profiles.update(loaded)
        except Exception as e:
            print(f"[USER PROFILES] Error reading {USER_PROFILES_FILE}: {e}")
    if _RUNTIME_PROFILES:
        profiles.update(_RUNTIME_PROFILES)
    elif os.path.exists(_TMP_PROFILES_FILE):
        try:
            with open(_TMP_PROFILES_FILE, 'r', encoding='utf-8') as f:
                loaded_tmp = json.load(f)
                if isinstance(loaded_tmp, dict):
                    profiles.update(loaded_tmp)
        except Exception:
            pass
    return profiles


def save_user_profile(email, profile_data):
    """Save user profile to persistent JSON storage (or /tmp on read-only serverless FS)."""
    if not email:
        return {}
    email_key = str(email).strip().lower()
    with _PROFILE_LOCK:
        profiles = load_user_profiles()
        existing = dict(profiles.get(email_key, {}))
        existing.update(profile_data)
        existing['email'] = email_key
        existing['updated_at'] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        profiles[email_key] = existing
        try:
            os.makedirs(os.path.dirname(USER_PROFILES_FILE), exist_ok=True)
            with open(USER_PROFILES_FILE, 'w', encoding='utf-8') as f:
                json.dump(profiles, f, indent=2)
        except Exception as e:
            _RUNTIME_PROFILES[email_key] = existing
            try:
                with open(_TMP_PROFILES_FILE, 'w', encoding='utf-8') as f:
                    json.dump(profiles, f, indent=2)
            except Exception:
                print(f"[USER PROFILES] Error saving {USER_PROFILES_FILE}: {e}")
        return existing


def get_user_profile(email):
    """Retrieve saved profile for an email."""
    if not email:
        return None
    email_key = email.strip().lower()
    profiles = load_user_profiles()
    return profiles.get(email_key)


def merge_saved_profile(user_info, email=None):
    """Merge saved profile fields into user session object."""
    if not user_info:
        return user_info
    target_email = email or user_info.get('email')
    if not target_email:
        return user_info
    saved = get_user_profile(target_email)
    if saved:
        for k in ('legal_name', 'preferred_name', 'phone', 'dob', 'domicile', 'address', 'applicant_id', 'program'):
            if saved.get(k):
                user_info[k] = saved[k]
        if saved.get('name'):
            user_info['name'] = saved['name']
            user_info['initials'] = compute_initials(saved['name'])
        if saved.get('role'):
            user_info['role'] = saved['role']
            user_info['role_label'] = "Student Candidate" if saved['role'] == 'student' else "Parent / Guardian"
    return user_info


@auth_bp.route('/api/auth/config', methods=['GET'])
def get_auth_config():
    """
    Public configuration endpoint for browser-side Supabase Auth.
    Returns only the public project URL and publishable key.
    All secret keys and service role credentials remain strictly confidential on the server.
    """
    return jsonify({
        "status": "success",
        "supabase_url": getattr(Config, 'SUPABASE_URL', ''),
        "supabase_publishable_key": getattr(Config, 'SUPABASE_PUBLISHABLE_KEY', ''),
        "google_enabled": bool(getattr(Config, 'GOOGLE_CLIENT_ID', None) or (db.use_live_supabase and getattr(db, 'supabase_client', None)))
    }), 200


@auth_bp.route('/api/auth/sync-session', methods=['POST'])
def sync_supabase_session():
    """
    Sync client-side authenticated Supabase session with server-side Flask session.
    Takes access_token, user_id, email, user_metadata.
    """
    data = _json_dict()
    email = _clean_str(data.get('email')).lower()
    full_name = _clean_str(data.get('full_name'))
    role = _clean_str(data.get('role'), 'student').lower()
    provider = _clean_str(data.get('provider'), 'supabase')

    if not email or '@' not in email:
        return jsonify({"status": "error", "message": "Valid email address required."}), 400

    if not full_name:
        full_name = derive_name_from_email(email)

    initials = compute_initials(full_name)
    hash_num = _stable_hash_num(email)
    applicant_id = f"#CH-2025-{hash_num}"
    now_str = datetime.utcnow().strftime("%b %d, %Y %I:%M %p")

    user_info = {
        "id": f"sb-{hash_num}",
        "name": full_name,
        "email": email,
        "identifier": email,
        "role": role if role in ('student', 'parent') else 'student',
        "role_label": "Student Candidate" if role == 'student' else "Parent / Guardian",
        "applicant_id": applicant_id,
        "initials": initials,
        "provider": provider,
        "verified": True,
        "last_login": now_str
    }
    user_info = merge_saved_profile(user_info, email)

    session['user_logged_in'] = True
    session['user'] = user_info
    session['user_email'] = email
    session['user_name'] = user_info.get('name', full_name)
    session['user_role'] = user_info.get('role', role)
    session.permanent = True
    db.ensure_notification_subscription(email, user_info.get('name', full_name))

    return jsonify({
        "status": "success",
        "user": user_info,
        "redirect_url": "/profile"
    }), 200

# In-memory storage for password reset verification codes
# Structure: { email: { "code": "123456", "expires_at": timestamp, "verified": bool } }
PASSWORD_RESET_CODES = {}
USER_PASSWORDS = {}  # In-memory password override for registered/reset users


def _reset_signing_key():
    return (os.getenv('SECRET_KEY') or Config.SECRET_KEY or 'collegehub-super-secret-key-2025').encode('utf-8')


def _sign_reset_token(email, code, expires_at):
    payload_obj = {"e": email.strip().lower(), "c": str(code), "x": int(expires_at)}
    payload_bytes = base64.urlsafe_b64encode(json.dumps(payload_obj, separators=(',', ':')).encode('utf-8')).rstrip(b'=')
    sig = hmac.new(_reset_signing_key(), payload_bytes, hashlib.sha256).hexdigest()
    return f"{payload_bytes.decode('ascii')}.{sig}"


def _verify_reset_token(token):
    try:
        if not token or '.' not in token:
            return None
        b64_part, sig_part = token.rsplit('.', 1)
        expected_sig = hmac.new(_reset_signing_key(), b64_part.encode('ascii'), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig_part, expected_sig):
            return None
        padded = b64_part + '=' * (-len(b64_part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode('utf-8'))
        if int(payload.get('x', 0)) < int(time.time()):
            return {"expired": True}
        return payload
    except Exception:
        return None


def _sync_supabase_user_password(email, new_password):
    """Best-effort sync of a user's updated password into Supabase Auth via Admin API."""
    sb_url = (os.getenv('SUPABASE_URL') or Config.SUPABASE_URL or '').strip().rstrip('/')
    sb_secret = (os.getenv('SUPABASE_SECRET_KEY') or os.getenv('SUPABASE_KEY') or Config.SUPABASE_KEY or '').strip()
    if not sb_url or not sb_secret:
        return False
    try:
        req = urllib.request.Request(
            f"{sb_url}/auth/v1/admin/users?page=1&per_page=200",
            headers={'apikey': sb_secret, 'Authorization': f'Bearer {sb_secret}'}
        )
        with urllib.request.urlopen(req, timeout=6) as res:
            data = json.loads(res.read().decode('utf-8'))
        users = data.get('users') or []
        target = next((u for u in users if (u.get('email') or '').strip().lower() == email), None)
        if not target or not target.get('id'):
            return False
        upd_req = urllib.request.Request(
            f"{sb_url}/auth/v1/admin/users/{target['id']}",
            data=json.dumps({'password': new_password}).encode('utf-8'),
            headers={
                'apikey': sb_secret,
                'Authorization': f'Bearer {sb_secret}',
                'Content-Type': 'application/json'
            },
            method='PUT'
        )
        with urllib.request.urlopen(upd_req, timeout=6):
            pass
        return True
    except Exception as e:
        print(f"[SUPABASE ADMIN SYNC NOTICE] Could not update Supabase password for {email}: {e}")
        return False


def send_verification_email(to_email, code, reset_url=None):
    """
    Send a real verification code + optional clickable reset link to the user's inbox via SMTP.
    Returns (success: bool, status_message: str).
    """
    if not is_smtp_configured():
        print(f"[AUTH EMAIL NOTICE] SMTP credentials (SMTP_USER/SMTP_PASSWORD) not configured in .env. Reset code for {to_email}: {code}")
        return False, "SMTP credentials are not configured in .env."

    subject, text_content, html_content = build_verification_code_email(code, reset_url=reset_url)
    return send_email(to_email, subject, text_content, html_content)


def create_google_user_session(email, full_name=None, picture=None, google_id=None, role='student'):
    """Helper to initialize and persist a Google authenticated session."""
    email = (email or '').strip().lower()
    full_name = full_name or derive_name_from_email(email)
    initials = compute_initials(full_name)
    hash_num = _stable_hash_num(email)
    applicant_id = f"#CH-2025-{hash_num}"
    now_str = datetime.utcnow().strftime("%b %d, %Y %I:%M %p")

    user_info = {
        "id": f"google-{hash_num}",
        "name": full_name,
        "email": email,
        "identifier": email,
        "role": role if role in ('student', 'parent') else 'student',
        "role_label": "Student Candidate" if role == 'student' else "Parent / Guardian",
        "applicant_id": applicant_id,
        "initials": initials,
        "picture": picture or "https://lh3.googleusercontent.com/a/default-user=s96-c",
        "provider": "google",
        "verified": True,
        "last_login": now_str
    }
    user_info = merge_saved_profile(user_info, email)

    session['user_logged_in'] = True
    session['user'] = user_info
    session['user_email'] = email
    session['user_name'] = user_info.get('name', full_name)
    session['user_role'] = user_info.get('role', role)
    session.permanent = True
    db.ensure_notification_subscription(email, user_info.get('name', full_name))
    return user_info


@auth_bp.route('/api/auth/login', methods=['POST'])
@auth_bp.route('/api/login', methods=['POST'])
def login():
    """
    Authenticate user (Student, Parent, Advisor/Admin) and take info from login page.
    Initializes session, records user details, and returns user profile.
    """
    data = _json_dict()
    identifier = _clean_str(data.get('identifier'))
    password = _clean_str(data.get('password'))
    role = _clean_str(data.get('role'), 'student').lower()
    full_name_input = _clean_str(data.get('full_name'))
    remember_me = bool(data.get('remember_me', False))

    if not identifier:
        return jsonify({
            "status": "error",
            "message": "Email address, Applicant ID, or Username is required."
        }), 400

    if not password:
        return jsonify({
            "status": "error",
            "message": "Password is required to authenticate your account."
        }), 400

    # 1. Admin / Advisor Login Flow
    if role in ('admin', 'advisor') or identifier.lower() == 'admin':
        # Verify credentials against secure hash
        is_admin_valid = db.verify_admin(identifier, password)
        if not is_admin_valid:
            return jsonify({
                "status": "error",
                "message": "Invalid administrator username or password. Please verify your credentials."
            }), 401
            
        # Admin authentication successful
        now_str = datetime.utcnow().strftime("%b %d, %Y %I:%M %p UTC")
        admin_user = {
            "id": "admin-01",
            "name": full_name_input or "Lead Admissions Counselor",
            "email": identifier if '@' in identifier else f"{identifier}@collegehub.in",
            "identifier": identifier,
            "role": "admin",
            "role_label": "Administrator & Counselor",
            "applicant_id": "#CH-ADMIN-01",
            "initials": "AD",
            "verified": True,
            "last_login": now_str
        }
        
        session['admin_logged_in'] = True
        session['admin_username'] = identifier
        session.permanent = remember_me
        
        return jsonify({
            "status": "success",
            "message": "Authentication successful. Welcome to the Counselor Console.",
            "user": admin_user,
            "redirect_url": "/admin"
        }), 200

    # 2. Student / Parent / Applicant Login Flow
    # Check if a specific reset or registered password was set for this identifier
    saved_pwd = USER_PASSWORDS.get(identifier.lower())
    if data.get('require_saved_password') and not saved_pwd:
        return jsonify({
            "status": "error",
            "message": "Invalid email or password."
        }), 401
    if saved_pwd and saved_pwd != password:
        return jsonify({
            "status": "error",
            "message": "Incorrect password. If you recently reset your password, please use the updated password."
        }), 401

    # Derive name and initials
    display_name = full_name_input or derive_name_from_email(identifier)
    initials = compute_initials(display_name)
    
    # Deterministic applicant ID
    hash_num = _stable_hash_num(identifier)
    applicant_id = f"#CH-2025-{hash_num}"
    now_str = datetime.utcnow().strftime("%b %d, %Y %I:%M %p")

    user_info = {
        "id": f"usr-{hash_num}",
        "name": display_name,
        "email": identifier,
        "identifier": identifier,
        "role": role if role in ('student', 'parent') else 'student',
        "role_label": "Student Candidate" if role == 'student' else "Parent / Guardian",
        "applicant_id": applicant_id,
        "initials": initials,
        "verified": True,
        "last_login": now_str
    }
    user_info = merge_saved_profile(user_info, identifier)

    # Store user info into server session
    session['user_logged_in'] = True
    session['user'] = user_info
    session['user_email'] = identifier
    session['user_name'] = user_info.get('name', display_name)
    session['user_role'] = user_info.get('role', role)
    session.permanent = remember_me
    if '@' in identifier:
        db.ensure_notification_subscription(identifier, user_info.get('name', display_name))

    destination = "/profile"
    
    return jsonify({
        "status": "success",
        "message": f"Welcome back, {user_info.get('name', display_name)}! Signed in successfully.",
        "user": user_info,
        "redirect_url": destination
    }), 200


@auth_bp.route('/api/auth/register', methods=['POST'])
@auth_bp.route('/api/register', methods=['POST'])
def register():
    """
    Register new student or parent user and take info from signup form.
    Initializes user session and returns user profile.
    """
    data = _json_dict()
    full_name = _clean_str(data.get('full_name'))
    email = _clean_str(data.get('email'))
    password = _clean_str(data.get('password'))
    role = _clean_str(data.get('role'), 'student').lower()
    program = _clean_str(data.get('program'), 'Engineering')
    exam = _clean_str(data.get('exam'), 'MHT-CET')

    if not full_name:
        return jsonify({
            "status": "error",
            "message": "Full Name is required for registration."
        }), 400

    if not email or '@' not in email:
        return jsonify({
            "status": "error",
            "message": "A valid email address is required."
        }), 400

    if not password or len(password) < 6:
        return jsonify({
            "status": "error",
            "message": "Password must be at least 6 characters in length."
        }), 400

    initials = compute_initials(full_name)
    hash_num = _stable_hash_num(email)
    applicant_id = f"#CH-2025-{hash_num}"
    now_str = datetime.utcnow().strftime("%b %d, %Y %I:%M %p")

    user_info = {
        "id": f"usr-{hash_num}",
        "name": full_name,
        "email": email,
        "identifier": email,
        "role": role if role in ('student', 'parent') else 'student',
        "role_label": "Student Candidate" if role == 'student' else "Parent / Guardian",
        "applicant_id": applicant_id,
        "program": program,
        "exam": exam,
        "initials": initials,
        "verified": True,
        "last_login": now_str
    }

    save_user_profile(email, {
        "name": full_name,
        "legal_name": full_name,
        "preferred_name": full_name.split(' ')[0],
        "email": email,
        "role": role,
        "program": program,
        "applicant_id": applicant_id
    })
    user_info = merge_saved_profile(user_info, email)

    USER_PASSWORDS[email.lower()] = password
    session['user_logged_in'] = True
    session['user'] = user_info
    session['user_email'] = email
    session['user_name'] = full_name
    session['user_role'] = role
    db.ensure_notification_subscription(email, full_name)

    return jsonify({
        "status": "success",
        "message": f"Welcome to CollegeHub, {full_name}! Your account is now active.",
        "user": user_info,
        "redirect_url": "/profile"
    }), 201


@auth_bp.route('/api/auth/me', methods=['GET'])
@auth_bp.route('/api/me', methods=['GET'])
def get_current_user():
    """Retrieve the current logged-in student/parent user session."""
    notif_email = (request.args.get('notif_email') or '').strip().lower()
    notif_sig = (request.args.get('notif_sig') or '').strip()
    verified_reminder_email = notif_email if (notif_email and notif_sig and verify_reminder_email(notif_email, notif_sig)) else None

    user = session.get('user')
    active_email = (session.get('user_email') or (user or {}).get('email') or '').strip().lower()
    if verified_reminder_email and session.get('user_logged_in') and active_email and active_email != verified_reminder_email:
        for key in ('user_logged_in', 'user', 'user_email', 'user_name', 'user_role'):
            session.pop(key, None)
        user = None

    if session.get('user_logged_in') and user:
        user = merge_saved_profile(user, user.get('email'))
        session['user'] = user
        return jsonify({
            "status": "success",
            "logged_in": True,
            "user": user,
            "admin_logged_in": bool(session.get('admin_logged_in')),
            "reminder_email": verified_reminder_email
        }), 200

    return jsonify({
        "status": "success",
        "logged_in": False,
        "user": None,
        "admin_logged_in": bool(session.get('admin_logged_in')),
        "reminder_email": verified_reminder_email
    }), 200


@auth_bp.route('/api/user/profile', methods=['GET'])
@auth_bp.route('/api/auth/profile', methods=['GET'])
def get_user_profile_endpoint():
    """Retrieve full persistent user profile for the authenticated session user."""
    user = session.get('user')
    if not session.get('user_logged_in') or not user:
        return jsonify({"status": "error", "message": "Authentication required to view profile."}), 401

    email = session.get('user_email') or user.get('email')
    if not email:
        return jsonify({"status": "error", "message": "Authentication required to view profile."}), 401

    saved = get_user_profile(email) or {}
    name = (user or {}).get('name') or saved.get('name') or (derive_name_from_email(email) if email else 'Student Profile')
    legal_name = saved.get('legal_name') or (user or {}).get('legal_name') or name
    preferred_name = saved.get('preferred_name') or (user or {}).get('preferred_name') or (name.split(' ')[0] if name else '')
    phone = saved.get('phone') or (user or {}).get('phone') or ''
    dob = saved.get('dob') or (user or {}).get('dob') or ''
    domicile = saved.get('domicile') or (user or {}).get('domicile') or 'Maharashtra, India (Home State Quota)'
    address = saved.get('address') or (user or {}).get('address') or ''
    role = (user or {}).get('role') or saved.get('role') or 'student'
    applicant_id = (user or {}).get('applicant_id') or saved.get('applicant_id') or (f"#CH-2025-{_stable_hash_num(email)}" if email else '#CH-2025-0001')
    initials = compute_initials(name)

    profile_data = {
        "email": email or (user or {}).get('email'),
        "name": name,
        "legal_name": legal_name,
        "preferred_name": preferred_name,
        "phone": phone,
        "dob": dob,
        "domicile": domicile,
        "address": address,
        "role": role,
        "role_label": "Student Candidate" if role == 'student' else "Parent / Guardian",
        "applicant_id": applicant_id,
        "initials": initials
    }

    if session.get('user'):
        session['user'].update(profile_data)

    return jsonify({
        "status": "success",
        "profile": profile_data,
        "user": profile_data
    }), 200


@auth_bp.route('/api/user/profile', methods=['POST', 'PUT'])
@auth_bp.route('/api/auth/profile', methods=['POST', 'PUT'])
def update_user_profile_endpoint():
    """Update user profile fields for the authenticated user and persist permanently."""
    if not session.get('user_logged_in') or not session.get('user'):
        return jsonify({"status": "error", "message": "Authentication required to update profile."}), 401

    data = _json_dict()
    email = session.get('user_email') or (session.get('user') or {}).get('email')

    if not email or '@' not in email:
        return jsonify({"status": "error", "message": "Valid email address is required to update profile."}), 400

    legal_name = _clean_str(data.get('legal_name'))
    preferred_name = _clean_str(data.get('preferred_name'))
    display_name = preferred_name or legal_name or _clean_str(data.get('name'))

    profile_update = {
        "legal_name": legal_name,
        "preferred_name": preferred_name,
        "phone": _clean_str(data.get('phone')),
        "dob": _clean_str(data.get('dob')),
        "domicile": _clean_str(data.get('domicile')),
        "address": _clean_str(data.get('address')),
    }
    if display_name:
        profile_update["name"] = display_name
    req_role = _clean_str(data.get('role')).lower()
    if req_role in ('student', 'parent'):
        profile_update["role"] = req_role

    saved = save_user_profile(email, profile_update)

    # Sync with current Flask session
    user = session.get('user') or {}
    user['email'] = email
    user.update(saved)
    if saved.get('name'):
        user['name'] = saved['name']
        user['initials'] = compute_initials(saved['name'])
        session['user_name'] = saved['name']
    if saved.get('role'):
        user['role'] = saved['role']
        user['role_label'] = "Student Candidate" if saved['role'] == 'student' else "Parent / Guardian"
        session['user_role'] = saved['role']

    session['user'] = user
    session['user_logged_in'] = True
    session.permanent = True

    return jsonify({
        "status": "success",
        "message": "Profile modifications saved successfully.",
        "user": user,
        "profile": user
    }), 200


@auth_bp.route('/api/auth/logout', methods=['POST'])
@auth_bp.route('/api/logout', methods=['POST'])
def logout():
    """Terminate user session."""
    session.pop('user_logged_in', None)
    session.pop('user', None)
    session.pop('user_email', None)
    session.pop('user_name', None)
    session.pop('user_role', None)
    session.pop('admin_logged_in', None)
    session.pop('admin_username', None)
    
    return jsonify({
        "status": "success",
        "message": "Logged out successfully."
    }), 200


@auth_bp.route('/api/auth/google', methods=['POST'])
def google_login():
    """
    Authenticate user via Google Sign-In programmatic endpoint.
    Accepts google profile info (email, name, picture, sub/id).
    Creates or resumes user session.
    """
    data = _json_dict()
    email = _clean_str(data.get('email')).lower()
    full_name = _clean_str(data.get('name')) or _clean_str(data.get('full_name'))
    picture = _clean_str(data.get('picture'))
    google_id = _clean_str(data.get('google_id')) or _clean_str(data.get('sub'))
    role = _clean_str(data.get('role'), 'student').lower()

    if not email or '@' not in email:
        return jsonify({
            "status": "error",
            "message": "A valid Google account email is required."
        }), 400

    user_info = create_google_user_session(email, full_name, picture, google_id, role)

    return jsonify({
        "status": "success",
        "message": f"Welcome, {user_info['name']}! Signed in with Google successfully.",
        "user": user_info,
        "redirect_url": "/profile"
    }), 200


def _create_stateless_supabase_client():
    """Create an isolated per-request Supabase client so OAuth flows never mutate db.supabase_client."""
    if not db.use_live_supabase or not getattr(Config, 'SUPABASE_URL', ''):
        return None
    key = getattr(Config, 'SUPABASE_PUBLISHABLE_KEY', '') or getattr(Config, 'SUPABASE_KEY', '')
    if not key:
        return None
    try:
        from supabase import create_client
        return create_client(Config.SUPABASE_URL, key)
    except Exception as e:
        print(f"[SUPABASE AUTH CLIENT ERROR] {e}")
        return None


@auth_bp.route('/api/auth/google/login')
@auth_bp.route('/auth/google')
def google_oauth_login():
    """
    Redirect the browser directly to the official Google OAuth 2.0 login / consent screen.
    Like other websites, clicking Sign in with Google navigates directly to Google accounts.
    """
    role = request.args.get('role', 'student').strip().lower()
    if role not in ('student', 'parent'):
        role = 'student'
    session['oauth_role'] = role
    login_hint = (request.args.get('login_hint') or '').strip()

    callback_url = request.host_url.rstrip('/') + '/api/auth/google/callback'
    client_id = getattr(Config, 'GOOGLE_CLIENT_ID', '').strip() or os.getenv('GOOGLE_CLIENT_ID', '').strip()

    # 1. Direct Google OAuth 2.0 flow (if GOOGLE_CLIENT_ID is provided in .env)
    if client_id:
        params = {
            'client_id': client_id,
            'redirect_uri': callback_url,
            'response_type': 'code',
            'scope': 'openid email profile',
            'access_type': 'offline',
            'prompt': 'select_account',
            'state': role
        }
        if login_hint:
            params['login_hint'] = login_hint
        return redirect(f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}")

    # 2. Live Supabase Google OAuth provider (if Supabase is connected)
    if db.use_live_supabase and getattr(db, 'supabase_client', None):
        try:
            auth_client = _create_stateless_supabase_client() or db.supabase_client
            oauth_query = {
                'access_type': 'offline',
                'prompt': 'select_account'
            }
            if login_hint:
                oauth_query['login_hint'] = login_hint
            res = auth_client.auth.sign_in_with_oauth({
                'provider': 'google',
                'options': {
                    'redirect_to': callback_url,
                    'query_params': oauth_query
                }
            })
            # Persist server-generated PKCE code_verifier in signed Flask session cookie
            # so stateless serverless invocations (e.g. Vercel) can exchange the code later.
            try:
                storage = getattr(auth_client.auth, '_storage', None)
                storage_key = getattr(auth_client.auth, '_storage_key', 'supabase.auth.token')
                if storage:
                    verifier = storage.get_item(f"{storage_key}-code-verifier")
                    if verifier:
                        session['sb_code_verifier'] = verifier
            except Exception:
                pass

            if hasattr(res, 'url') and res.url:
                return redirect(res.url)
        except Exception as e:
            print(f"[GOOGLE AUTH] Supabase sign_in_with_oauth error: {e}")
            return redirect(f"/login?error={quote('Unable to connect to Google Sign-In via Supabase. Please try again.')}")

    # 3. Direct Google Accounts landing fallback when neither direct OAuth nor Supabase is configured
    login_hint = request.args.get('login_hint', '')
    google_url = f"https://accounts.google.com/AccountChooser?service=lso&continue={quote(callback_url)}"
    if login_hint:
        google_url += f"&Email={quote(login_hint)}"
    return redirect(google_url)


@auth_bp.route('/api/auth/google/callback')
@auth_bp.route('/auth/callback')
def google_oauth_callback():
    """
    Handle Google OAuth callback redirect.
    Exchanges authorization code or session for user profile,
    initializes session, synchronizes localStorage, and redirects to /profile.
    """
    code = request.args.get('code')
    error = request.args.get('error') or request.args.get('error_description')
    role = session.get('oauth_role') or request.args.get('state') or 'student'
    if role not in ('student', 'parent'):
        role = 'student'

    if error:
        return redirect(f"/login?error={quote(error)}")

    user_info = None
    client_id = getattr(Config, 'GOOGLE_CLIENT_ID', '').strip() or os.getenv('GOOGLE_CLIENT_ID', '').strip()
    client_secret = getattr(Config, 'GOOGLE_CLIENT_SECRET', '').strip() or os.getenv('GOOGLE_CLIENT_SECRET', '').strip()
    callback_url = request.host_url.rstrip('/') + '/api/auth/google/callback'

    # Attempt token exchange with Google OAuth token endpoint
    if code and client_id and client_secret:
        try:
            import urllib.request
            import json as pyjson

            token_url = "https://oauth2.googleapis.com/token"
            data = urlencode({
                'code': code,
                'client_id': client_id,
                'client_secret': client_secret,
                'redirect_uri': callback_url,
                'grant_type': 'authorization_code'
            }).encode('utf-8')

            req = urllib.request.Request(token_url, data=data, method='POST')
            req.add_header('Content-Type', 'application/x-www-form-urlencoded')
            with urllib.request.urlopen(req, timeout=10) as resp:
                token_data = pyjson.loads(resp.read().decode('utf-8'))
                access_token = token_data.get('access_token')

            if access_token:
                userinfo_req = urllib.request.Request("https://www.googleapis.com/oauth2/v2/userinfo")
                userinfo_req.add_header('Authorization', f'Bearer {access_token}')
                with urllib.request.urlopen(userinfo_req, timeout=10) as resp:
                    google_profile = pyjson.loads(resp.read().decode('utf-8'))
                    email = google_profile.get('email')
                    name = google_profile.get('name') or derive_name_from_email(email)
                    picture = google_profile.get('picture', '')
                    google_id = google_profile.get('id', '')
                    user_info = create_google_user_session(email, name, picture, google_id, role)
        except Exception as e:
            print(f"[GOOGLE TOKEN EXCHANGE ERROR] {e}")

    # Attempt Supabase token exchange if Supabase returned code
    code_verifier = session.pop('sb_code_verifier', None)
    if not user_info and code and db.use_live_supabase and getattr(db, 'supabase_client', None):
        try:
            auth_client = _create_stateless_supabase_client() or db.supabase_client
            exchange_params = {"auth_code": code}
            if code_verifier:
                exchange_params["code_verifier"] = code_verifier
            res = auth_client.auth.exchange_code_for_session(exchange_params)
            if res and hasattr(res, 'user') and res.user:
                sb_user = res.user
                email = getattr(sb_user, 'email', '') or (sb_user.user_metadata.get('email') if hasattr(sb_user, 'user_metadata') else '')
                metadata = getattr(sb_user, 'user_metadata', {}) or {}
                name = metadata.get('full_name') or metadata.get('name') or derive_name_from_email(email)
                picture = metadata.get('avatar_url') or metadata.get('picture') or ''
                user_info = create_google_user_session(email, name, picture, getattr(sb_user, 'id', ''), role)
        except Exception as e:
            print(f"[SUPABASE OAUTH CALLBACK ERROR] {e}")

    # If user successfully authenticated, sync localStorage and redirect to /profile
    if user_info:
        import json as pyjson
        user_json = pyjson.dumps(user_info)
        return render_template_string("""
            <!DOCTYPE html>
            <html lang="en">
            <head>
              <meta charset="UTF-8">
              <title>CollegeHub - Redirecting to Profile...</title>
              <style>
                body {
                  margin: 0;
                  background-color: #0b1320;
                  color: #e1e2ec;
                  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
                  display: flex;
                  align-items: center;
                  justify-content: center;
                  height: 100vh;
                }
                .box {
                  text-align: center;
                  background: #111c2e;
                  border: 1px solid #1f2e46;
                  border-radius: 20px;
                  padding: 36px 40px;
                  box-shadow: 0 10px 30px rgba(0,0,0,0.4);
                }
                .spin {
                  width: 32px;
                  height: 32px;
                  border: 3px solid rgba(79, 209, 197, 0.2);
                  border-top-color: #4fd1c5;
                  border-radius: 50%;
                  animation: spin 0.8s linear infinite;
                  margin: 0 auto 16px;
                }
                @keyframes spin { to { transform: rotate(360deg); } }
              </style>
            </head>
            <body>
              <div class="box">
                <div class="spin"></div>
                <h2 style="font-size: 18px; margin: 0 0 8px; color: #ffffff;">Signed in with Google</h2>
                <p style="font-size: 13px; color: #94a3b8; margin: 0;">Welcome, {{ user.name }}. Redirecting to your Student Hub...</p>
              </div>
              <script>
                try {
                  const user = {{ user_json|safe }};
                  localStorage.setItem('collegehub_user', JSON.stringify(user));
                  localStorage.setItem('collegehub_logged_in', 'true');
                  localStorage.removeItem('collegehub_demo_cleared');
                  sessionStorage.removeItem('collegehub_oauth_role');
                } catch(e) {}
                setTimeout(function() {
                  window.location.href = '/profile';
                }, 400);
              </script>
            </body>
            </html>
        """, user=user_info, user_json=user_json)

    # Client-side handler for Supabase URL hash tokens (#access_token=...) or browser PKCE (?code=...)
    return render_template_string("""
        <!DOCTYPE html>
        <html lang="en">
        <head>
          <meta charset="UTF-8">
          <title>CollegeHub - Completing Sign-In...</title>
          <style>
            body {
              margin: 0;
              background-color: #0b1320;
              color: #e1e2ec;
              font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
              display: flex;
              align-items: center;
              justify-content: center;
              height: 100vh;
            }
            .box {
              text-align: center;
              background: #111c2e;
              border: 1px solid #1f2e46;
              border-radius: 20px;
              padding: 36px 40px;
            }
            .spin {
              width: 32px;
              height: 32px;
              border: 3px solid rgba(79, 209, 197, 0.2);
              border-top-color: #4fd1c5;
              border-radius: 50%;
              animation: spin 0.8s linear infinite;
              margin: 0 auto 16px;
            }
            @keyframes spin { to { transform: rotate(360deg); } }
          </style>
          <script src="https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2"></script>
        </head>
        <body>
          <div class="box">
            <div class="spin"></div>
            <h2 style="font-size: 18px; margin: 0 0 8px; color: #ffffff;">Finalizing Google Sign-In</h2>
            <p style="font-size: 13px; color: #94a3b8; margin: 0;">Connecting your Google account...</p>
          </div>
          <script>
            (async function() {
              const hash = window.location.hash.substring(1);
              const hashParams = new URLSearchParams(hash);
              const queryParams = new URLSearchParams(window.location.search);

              const hashError = hashParams.get('error_description') || hashParams.get('error');
              if (hashError) {
                window.location.href = '/login?error=' + encodeURIComponent(hashError);
                return;
              }

              let savedRole = {{ role_json|safe }} || 'student';
              try {
                const sr = sessionStorage.getItem('collegehub_oauth_role');
                if (sr === 'student' || sr === 'parent') savedRole = sr;
              } catch(e) {}

              let accessToken = hashParams.get('access_token');
              const authCode = queryParams.get('code');

              // Browser-initiated PKCE flow fallback when ?code= is present
              if (!accessToken && authCode && window.supabase && typeof window.supabase.createClient === 'function') {
                try {
                  const cfgResp = await fetch('/api/auth/config');
                  if (cfgResp.ok) {
                    const cfg = await cfgResp.json();
                    if (cfg.supabase_url && cfg.supabase_publishable_key) {
                      const sb = window.supabase.createClient(cfg.supabase_url, cfg.supabase_publishable_key, {
                        auth: {
                          persistSession: true,
                          detectSessionInUrl: false,
                          storageKey: 'collegehub-supabase-auth'
                        }
                      });
                      const { data, error } = await sb.auth.exchangeCodeForSession(authCode);
                      if (!error && data && data.session && data.session.access_token) {
                        accessToken = data.session.access_token;
                      }
                    }
                  }
                } catch(e) {}
              }

              if (accessToken) {
                try {
                  const resp = await fetch('/api/auth/google/verify-token', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ access_token: accessToken, role: savedRole })
                  });
                  const data = await resp.json();
                  if (resp.ok && data.status === 'success' && data.user) {
                    localStorage.setItem('collegehub_user', JSON.stringify(data.user));
                    localStorage.setItem('collegehub_logged_in', 'true');
                    localStorage.removeItem('collegehub_demo_cleared');
                    try { sessionStorage.removeItem('collegehub_oauth_role'); } catch(e) {}
                    window.location.href = '/profile';
                    return;
                  }
                  window.location.href = '/login?error=' + encodeURIComponent(data.message || 'Google authentication failed.');
                  return;
                } catch(e) {
                  window.location.href = '/login?error=' + encodeURIComponent('Network error verifying Google sign-in.');
                  return;
                }
              }

              window.location.href = '/login?error=' + encodeURIComponent('Google sign-in did not return an active session. Please try again.');
            })();
          </script>
        </body>
        </html>
    """, role_json=f'"{role}"')


@auth_bp.route('/api/auth/google/verify-token', methods=['POST'])
def google_verify_token():
    """Verify Google / Supabase access token and initialize user session."""
    data = _json_dict()
    access_token = _clean_str(data.get('access_token'))
    role = (_clean_str(data.get('role')) or _clean_str(session.get('oauth_role')) or 'student').lower()
    if role not in ('student', 'parent'):
        role = 'student'

    if not access_token:
        return jsonify({"status": "error", "message": "Access token required."}), 400

    if db.use_live_supabase and getattr(db, 'supabase_client', None):
        try:
            auth_client = _create_stateless_supabase_client() or db.supabase_client
            res = auth_client.auth.get_user(access_token)
            if res and hasattr(res, 'user') and res.user:
                sb_user = res.user
                email = getattr(sb_user, 'email', '')
                metadata = getattr(sb_user, 'user_metadata', {}) or {}
                name = metadata.get('full_name') or metadata.get('name') or derive_name_from_email(email)
                picture = metadata.get('avatar_url') or metadata.get('picture') or ''
                user_info = create_google_user_session(email, name, picture, getattr(sb_user, 'id', ''), role)
                return jsonify({"status": "success", "user": user_info}), 200
        except Exception as e:
            print(f"[GOOGLE VERIFY TOKEN ERROR] {e}")

    return jsonify({"status": "error", "message": "Could not verify OAuth token."}), 400


@auth_bp.route('/api/auth/send-reset-code', methods=['POST'])
@auth_bp.route('/api/auth/forgot-password', methods=['POST'])
def send_reset_code():
    """
    Generate a 6-digit verification code and dispatch it directly to the user's Gmail inbox via SMTP.
    Security Notice: The verification code is NEVER exposed in the JSON API response for client users.
    """
    data = _json_dict()
    email = _clean_str(data.get('email')).lower()

    if not email or '@' not in email:
        return jsonify({
            "status": "error",
            "message": "Please provide a valid registered email address."
        }), 400

    # Clean up expired codes older than 15 mins
    now = time.time()
    for e in list(PASSWORD_RESET_CODES.keys()):
        if PASSWORD_RESET_CODES[e].get('expires_at', 0) < now:
            PASSWORD_RESET_CODES.pop(e, None)

    # Generate a secure 6-digit numeric verification code + stateless timed link token
    code = f"{random.randint(100000, 999999)}"
    expires_at = now + 900  # 15 minutes expiry
    PASSWORD_RESET_CODES[email] = {
        "code": code,
        "expires_at": expires_at,
        "verified": False,
        "created_at": now
    }

    reset_token = _sign_reset_token(email, code, expires_at)
    base_url = request.host_url.rstrip('/')
    reset_url = f"{base_url}/reset-password?reset_token={quote(reset_token)}"

    # Dispatch real email via Gmail SMTP
    sent, email_status = send_verification_email(email, code, reset_url=reset_url)

    response_payload = {
        "status": "success",
        "email_sent": bool(sent),
        "message": (
            f"Password reset link & 6-digit code dispatched to {email}. Please check your Gmail inbox (and Spam folder)."
            if sent
            else f"A 6-digit verification code has been prepared for {email}."
        ),
        "expires_in_seconds": 900
    }

    if not sent and not current_app.config.get('TESTING'):
        response_payload["delivery_detail"] = email_status
        if not is_smtp_configured():
            response_payload["smtp_notice"] = "To receive live emails in your Gmail inbox, add SMTP_USER and SMTP_PASSWORD to your .env or Vercel environment."

    # Automated test mode ONLY: return code so headless unit tests can verify the flow without live SMTP
    if current_app.config.get('TESTING'):
        response_payload["verification_code"] = code

    return jsonify(response_payload), 200


@auth_bp.route('/api/auth/verify-reset-code', methods=['POST'])
def verify_reset_code():
    """
    Validate the 6-digit verification code provided by the student/parent.
    """
    data = _json_dict()
    email = _clean_str(data.get('email')).lower()
    code = _clean_str(data.get('code'))

    if not email or '@' not in email:
        return jsonify({
            "status": "error",
            "message": "Valid email address is required."
        }), 400

    if not code or len(code) != 6:
        return jsonify({
            "status": "error",
            "message": "Please enter a valid 6-digit verification code."
        }), 400

    record = PASSWORD_RESET_CODES.get(email)
    if not record:
        return jsonify({
            "status": "error",
            "message": "No active verification code found for this email. Please request a new code."
        }), 400

    if time.time() > record.get('expires_at', 0):
        PASSWORD_RESET_CODES.pop(email, None)
        return jsonify({
            "status": "error",
            "message": "Verification code has expired. Please request a fresh verification code."
        }), 400

    if record.get('code') != code:
        return jsonify({
            "status": "error",
            "message": "Invalid verification code. Please check your code and try again."
        }), 400

    # Mark as verified
    record['verified'] = True
    return jsonify({
        "status": "success",
        "message": "Verification code verified successfully. You may now enter your new password."
    }), 200


@auth_bp.route('/api/auth/reset-password', methods=['POST'])
def reset_password():
    """
    Confirm new password using either verified 6-digit code or signed reset_token and update credentials.
    """
    data = _json_dict()
    reset_token = _clean_str(data.get('reset_token'))
    email = _clean_str(data.get('email')).lower()
    code = _clean_str(data.get('code'))
    new_password = _clean_str(data.get('new_password'))

    if reset_token:
        token_data = _verify_reset_token(reset_token)
        if not token_data:
            return jsonify({
                "status": "error",
                "message": "Invalid password reset link. Please request a fresh reset link."
            }), 400
        if token_data.get('expired'):
            return jsonify({
                "status": "error",
                "message": "This password reset link has expired. Please request a fresh reset link."
            }), 400
        email = token_data.get('e', '').strip().lower()
        code = str(token_data.get('c', ''))

    if not email or '@' not in email:
        return jsonify({
            "status": "error",
            "message": "Valid email address is required."
        }), 400

    if not new_password or len(new_password) < 6:
        return jsonify({
            "status": "error",
            "message": "New password must be at least 6 characters in length."
        }), 400

    if not reset_token:
        record = PASSWORD_RESET_CODES.get(email)
        if not record:
            return jsonify({
                "status": "error",
                "message": "Reset session not found. Please start the password reset flow again."
            }), 400

        if time.time() > record.get('expires_at', 0):
            PASSWORD_RESET_CODES.pop(email, None)
            return jsonify({
                "status": "error",
                "message": "Verification session has expired. Please request a new code."
            }), 400

        # Validate that code matches or was already verified
        if record.get('code') != code and not record.get('verified'):
            return jsonify({
                "status": "error",
                "message": "Incorrect verification code."
            }), 400

    # Store updated password and sync with Supabase Auth if user exists there
    USER_PASSWORDS[email] = new_password
    PASSWORD_RESET_CODES.pop(email, None)
    if not current_app.config.get('TESTING'):
        _sync_supabase_user_password(email, new_password)

    return jsonify({
        "status": "success",
        "message": "Your password has been successfully reset! You can now log in with your new password."
    }), 200
