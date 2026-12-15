import os
from flask import Flask, jsonify, request, session
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from config import Config
from routes.views import views_bp
from routes.api_faqs import faqs_bp
from routes.api_admin import admin_bp
from routes.api_recommendations import recommendations_bp
from routes.api_colleges import colleges_bp
from routes.api_auth import auth_bp
from routes.api_notifications import notifications_bp


def create_app():
    app = Flask(__name__, static_folder=None)
    app.config.from_object(Config)
    app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    if os.environ.get('VERCEL'):
        app.config['SESSION_COOKIE_SECURE'] = True

    # Ensure secret key is set
    app.secret_key = Config.SECRET_KEY

    # Respect X-Forwarded-* headers (e.g. HTTPS behind Vercel edge proxy)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    # Register application blueprints
    app.register_blueprint(views_bp)
    app.register_blueprint(faqs_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(recommendations_bp)
    app.register_blueprint(colleges_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(notifications_bp)

    @app.before_request
    def clear_mismatched_reminder_session():
        if request.method != 'GET' or request.path.startswith('/api/') or request.path.startswith('/assets/'):
            return
        notif_email = (request.args.get('notif_email') or '').strip().lower()
        notif_sig = (request.args.get('notif_sig') or '').strip()
        if not notif_email or not notif_sig:
            return
        from routes.email_service import verify_reminder_email
        if not verify_reminder_email(notif_email, notif_sig):
            return
        active_email = (session.get('user_email') or (session.get('user') or {}).get('email') or '').strip().lower()
        if session.get('user_logged_in') and active_email != notif_email:
            for key in ('user_logged_in', 'user', 'user_email', 'user_name', 'user_role'):
                session.pop(key, None)

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        return response

    @app.route('/api/health', methods=['GET'])
    def health_check():
        from database import db
        from routes import local_advisor
        from routes.email_service import is_smtp_configured
        try:
            kb_cols = len(local_advisor._load() or [])
        except Exception:
            kb_cols = 0
        try:
            dsy_count = len(db._load_dsy_cutoffs_archive() or [])
        except Exception:
            dsy_count = 0
        return jsonify({
            "status": "ok",
            "db_mode": "supabase" if db._supabase_ok() else "local_fallback",
            "cap_kb_colleges": kb_cols,
            "dsy_archive_records": dsy_count,
            "smtp_configured": is_smtp_configured(),
        }), 200

    @app.errorhandler(404)
    def handle_not_found(e):
        if request.path.startswith('/api/'):
            return jsonify({
                "status": "error",
                "message": "Resource or endpoint not found."
            }), 404
        return (
            "<!DOCTYPE html><html><head><title>404 Not Found - CollegeHub</title>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<style>body{font-family:sans-serif;background:#F9F9F8;color:#0F1E36;text-align:center;padding:10vh 20px;}"
            "a{color:#216963;text-decoration:none;font-weight:bold;border-bottom:2px solid #216963;}</style></head>"
            "<body><h1>404 - Page Not Found</h1>"
            "<p>The requested page does not exist on CollegeHub.</p>"
            "<p><a href='/'>&larr; Return to CollegeHub Homepage</a></p></body></html>"
        ), 404

    @app.errorhandler(400)
    def handle_bad_request(e):
        if request.path.startswith('/api/'):
            return jsonify({
                "status": "error",
                "message": "Invalid or malformed request payload."
            }), 400
        return "Bad Request", 400

    @app.errorhandler(405)
    def handle_method_not_allowed(e):
        if request.path.startswith('/api/'):
            return jsonify({
                "status": "error",
                "message": "HTTP method not allowed for this endpoint."
            }), 405
        return "Method Not Allowed", 405

    @app.errorhandler(413)
    def handle_payload_too_large(e):
        if request.path.startswith('/api/'):
            return jsonify({
                "status": "error",
                "message": "Uploaded payload exceeds the 16 MB limit."
            }), 413
        return "Payload Too Large", 413

    @app.errorhandler(500)
    def handle_server_error(e):
        if request.path.startswith('/api/'):
            return jsonify({
                "status": "error",
                "message": "Internal server error occurred."
            }), 500
        return (
            "<!DOCTYPE html><html><head><title>500 Error - CollegeHub</title>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<style>body{font-family:sans-serif;background:#F9F9F8;color:#0F1E36;text-align:center;padding:10vh 20px;}"
            "a{color:#216963;text-decoration:none;font-weight:bold;border-bottom:2px solid #216963;}</style></head>"
            "<body><h1>500 - Server Error</h1>"
            "<p>An unexpected error occurred while processing your request.</p>"
            "<p><a href='/'>&larr; Return to CollegeHub Homepage</a></p></body></html>"
        ), 500

    @app.errorhandler(Exception)
    def handle_unexpected_exception(e):
        if isinstance(e, HTTPException):
            if request.path.startswith('/api/'):
                return jsonify({
                    "status": "error",
                    "message": e.description or e.name
                }), e.code or 500
            return e
        print(f"[APP UNHANDLED ERROR] {request.method} {request.path}: {e}")
        return handle_server_error(e)

    return app


app = create_app()

def start_fallback_port_3000_forwarder():
    """
    Supabase projects default their Site URL to http://localhost:3000.
    If port 3000 is free, start a lightweight HTTP redirector in a background thread
    that automatically bounces incoming requests (including hash tokens) to port 5000.
    """
    try:
        import threading
        from http.server import HTTPServer, BaseHTTPRequestHandler

        class PortForwardHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                html = """<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>Redirecting to CollegeHub...</title>
  <script>
    var currentPath = window.location.pathname;
    if (currentPath === '/' && window.location.hash.includes('type=recovery')) {
      currentPath = '/reset-password';
    }
    var target = 'http://localhost:5000' + currentPath + window.location.search + window.location.hash;
    window.location.replace(target);
  </script>
</head>
<body style="font-family:sans-serif;text-align:center;padding:40px;color:#1e293b;">
  <p>Forwarding to CollegeHub on port 5000...</p>
</body>
</html>"""
                self.wfile.write(html.encode('utf-8'))

            def log_message(self, format, *args):
                pass

        server_3000 = HTTPServer(('0.0.0.0', 3000), PortForwardHandler)
        t = threading.Thread(target=server_3000.serve_forever, daemon=True)
        t.start()
        print("Fallback forwarder running on http://127.0.0.1:3000 -> http://127.0.0.1:5000")
    except Exception:
        pass


if __name__ == '__main__':
    import threading
    from routes.views import _warm_chatbot_async
    port = int(os.environ.get('PORT', 5000))
    start_fallback_port_3000_forwarder()
    threading.Thread(target=lambda: app.app_context().push() or _warm_chatbot_async(), daemon=True).start()
    print(f"Starting CollegeHub on http://127.0.0.1:{port}")
    app.run(host='0.0.0.0', port=port, debug=True, use_reloader=False)
