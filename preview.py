"""Opt-in Render test launcher. Production continues using server.py."""
import base64
import hmac
import os
import re
from urllib.parse import urlsplit, unquote


def configure(env):
    origin = env.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not re.fullmatch(r"https://wutneed-testing(?:-[a-z0-9-]+)?\.onrender\.com", origin):
        raise RuntimeError("Expected the wutneed-testing Render URL")
    if env.get("RENDER_GIT_BRANCH") != "test/wutsnew-preview":
        raise RuntimeError("Select test/wutsnew-preview")
    password = env.pop("PREVIEW_PASSWORD", "")
    if not re.fullmatch(r"[!-~]{20,128}", password):
        raise RuntimeError("Set a separate 20-128 character preview password without spaces")
    db = urlsplit(env.get("DATABASE_URL", ""))
    if not (db.scheme in ("postgres", "postgresql") and db.port == 5432
            and (db.hostname or "").endswith(".pooler.supabase.com")
            and db.path == "/postgres" and db.password and not db.fragment
            and db.query in ("", "sslmode=require", "sslmode=verify-full")
            and re.fullmatch(r"postgres\.[a-z0-9]+", db.username or "")):
        raise RuntimeError("Check the test Supabase session pooler URI")
    if db.username != "postgres." + env.get("TEST_PROJECT_REF","").strip():
        raise RuntimeError("TEST_PROJECT_REF must match the wutneed-testing database")
    if password == unquote(db.password):
        raise RuntimeError("Use a separate preview password")
    env.update(IDENTITY_ORIGIN=origin, ACCOUNT_PUSH_ENABLED="false", PGSSLMODE="require")
    for key in ("VAPID_PRIVATE_KEY", "VAPID_PUBLIC_KEY", "SUPABASE_SERVICE_KEY"):
        env.pop(key, None)
    return "Basic " + base64.b64encode(("preview:" + password).encode()).decode()


def protected_handler(parent, expected):
    class Preview(parent):
        def parse_request(self):
            if not super().parse_request():
                return False
            self.close_connection = True
            if self.command == "GET" and self.path == "/preview-health":
                self.send_response(204)
                self.end_headers()
                return False
            value = self.headers.get("Authorization", "")
            if value.isascii() and hmac.compare_digest(value, expected):
                del self.headers["Authorization"]
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="WutNeed private preview"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False

        def end_headers(self):
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            super().end_headers()

    return Preview


if __name__ == "__main__":
    auth = configure(os.environ)
    import server
    server.init_pool()
    with server.connect() as db:
        db.execute("SET TRANSACTION READ ONLY")
        db.execute("SELECT 1 FROM public.wn_thread_messages LIMIT 0")
        db.execute("SELECT 1 FROM public.wn_inbox_options LIMIT 0")
        db.execute("SELECT 1 FROM public.wn_inbox_lists LIMIT 0")
    server.init()
    server.ProtectedHTTPServer(("0.0.0.0", int(os.environ.get("PORT","8000"))),
                               protected_handler(server.Handler, auth)).serve_forever()
