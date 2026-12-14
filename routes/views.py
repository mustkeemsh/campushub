import os
import threading
from flask import Blueprint, send_from_directory, session, redirect, url_for, current_app

views_bp = Blueprint('views_bp', __name__)

_warm_started = False
_warm_lock = threading.Lock()


def _warm_chatbot_async():
    """Preload CAP cutoff KB and published catalog in background on persistent servers."""
    global _warm_started
    if _warm_started or os.environ.get('VERCEL'):
        return
    try:
        if current_app.config.get('TESTING'):
            return
    except RuntimeError:
        return
    with _warm_lock:
        if _warm_started:
            return
        _warm_started = True

    def _run():
        try:
            from routes import local_advisor
            from database import db
            local_advisor._load()
            local_advisor._kb()
            if db._supabase_ok():
                db.get_institutes(published_only=True)
                db.get_faqs(status='published')
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if not os.path.exists(os.path.join(BASE_DIR, 'pages', 'index.html')) and os.path.exists(os.path.join(os.getcwd(), 'pages', 'index.html')):
    BASE_DIR = os.path.abspath(os.getcwd())
PAGES_DIR = os.path.join(BASE_DIR, 'pages')
ASSETS_DIR = os.path.join(BASE_DIR, 'assets')


@views_bp.route('/')
@views_bp.route('/api/index')
@views_bp.route('/api/index.py')
def home():
    """Serve the public Home page."""
    _warm_chatbot_async()
    return send_from_directory(PAGES_DIR, 'index.html')


@views_bp.route('/index.html')
def home_alias():
    return redirect(url_for('views_bp.home'))


@views_bp.route('/faqs')
def faqs():
    """Serve the public FAQs and Chatbot page."""
    _warm_chatbot_async()
    return send_from_directory(PAGES_DIR, 'faqs.html')


@views_bp.route('/faqs.html')
def faqs_alias():
    return redirect(url_for('views_bp.faqs'))


@views_bp.route('/about')
def about():
    """Serve the About page."""
    return send_from_directory(PAGES_DIR, 'about.html')


@views_bp.route('/about.html')
def about_alias():
    return redirect(url_for('views_bp.about'))


@views_bp.route('/admin-login')
def admin_login():
    """Serve the Administrator Sign-In page."""
    if session.get('admin_logged_in'):
        return redirect(url_for('views_bp.admin'))
    return send_from_directory(PAGES_DIR, 'admin-login.html')


@views_bp.route('/admin-login.html')
def admin_login_alias():
    return redirect(url_for('views_bp.admin_login'))


@views_bp.route('/admin')
def admin():
    """Serve the Protected Admin Dashboard page."""
    # Check if admin session exists
    if not session.get('admin_logged_in'):
        return redirect(url_for('views_bp.admin_login'))
    return send_from_directory(PAGES_DIR, 'admin.html')


@views_bp.route('/admin.html')
def admin_alias():
    return redirect(url_for('views_bp.admin'))


@views_bp.route('/login')
@views_bp.route('/login.html')
@views_bp.route('/signin')
@views_bp.route('/signin.html')
def login():
    """Serve the unified Login and Sign In page."""
    # If login.html exists serve it, otherwise signin.html
    target = 'login.html' if os.path.exists(os.path.join(PAGES_DIR, 'login.html')) else 'signin.html'
    return send_from_directory(PAGES_DIR, target)


@views_bp.route('/signup')
@views_bp.route('/signup.html')
def signup():
    """Serve the Sign Up demo page."""
    return send_from_directory(PAGES_DIR, 'signup.html')


@views_bp.route('/reset-password')
@views_bp.route('/reset-password.html')
def reset_password():
    """Serve the dedicated Reset Password page."""
    return send_from_directory(PAGES_DIR, 'reset-password.html')


@views_bp.route('/profile')
@views_bp.route('/profile.html')
def profile():
    """Serve the Student Profile / Application Hub demo page."""
    return send_from_directory(PAGES_DIR, 'profile.html')


@views_bp.route('/vault')
@views_bp.route('/vault.html')
def vault_redirect():
    """Redirect retired document vault page to student profile."""
    return redirect(url_for('views_bp.profile'))


@views_bp.route('/saved')
@views_bp.route('/saved.html')
def saved():
    """Serve the Saved FAQs & Counselor Chats demo page."""
    return send_from_directory(PAGES_DIR, 'saved.html')


@views_bp.route('/recommendations')
@views_bp.route('/recommendations.html')
@views_bp.route('/predictor')
@views_bp.route('/predictor.html')
@views_bp.route('/college-predictor')
def recommendations():
    """Serve the Student Profile -> College Predictor flow."""
    return send_from_directory(PAGES_DIR, 'recommendations.html')


@views_bp.route('/settings')
@views_bp.route('/settings.html')
def settings():
    """Serve the Account Settings & Security demo page."""
    return send_from_directory(PAGES_DIR, 'settings.html')


@views_bp.route('/assets/<path:filename>')
def serve_assets(filename):
    """Serve static media, logos, and stylesheets."""
    return send_from_directory(ASSETS_DIR, filename)
