"""POST /api/cron_report_error  (Authorization: Bearer <CRON_SECRET>)

  {"source": "...", "detail": "..."}   -> posts to #bot-logs (used by the Cloudflare cron worker)
  {"test": true}  or  GET ?test=1      -> posts a test message and returns exactly which route worked or why each failed
"""
import asyncio
import json
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from config import CRON_SECRET
from api import cron_error_alerts as alerts


class handler(BaseHTTPRequestHandler):
    def _authorized(self) -> bool:
        if not CRON_SECRET:
            return False
        if self.headers.get("Authorization", "") == f"Bearer {CRON_SECRET}":
            return True
        return parse_qs(urlparse(self.path).query).get("secret", [""])[0] == CRON_SECRET   # lets you test from a browser

    def _send(self, code, payload):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def do_GET(self):
        self._run({"test": parse_qs(urlparse(self.path).query).get("test", [""])[0] in ("1", "true")})

    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0) or 0) or b"{}")
        except Exception:
            body = {}
        self._run(body if isinstance(body, dict) else {})

    def _run(self, body):
        if not self._authorized():
            return self._send(401, {"status": "error", "message": "Unauthorized"})
        if body.get("test"):
            source, detail, force = "cron_error_test", "Test message: if you can read this, cron error reporting works.", True
        else:
            source, detail, force = str(body.get("source") or "unknown")[:120], str(body.get("detail") or "(no detail)")[:6000], False
        try:
            result = asyncio.run(alerts.report_text(source, detail, force=force))
        except Exception as e:
            return self._send(500, {"status": "error", "message": f"{type(e).__name__}: {e}"})
        self._send(200 if result.get("ok") else 502, {"status": "ok" if result.get("ok") else "error", **result})
