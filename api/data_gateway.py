"""POST /api/gateway: signed clone requests. GET /api/gateway?stats=1 (Bearer GATEWAY_ADMIN_TOKEN): usage summary.
Disabled (503) until GATEWAY_URL (database setting) or GATEWAY_CLONE_KEYS is set, so deploying this changes nothing by itself."""
import asyncio
import gzip
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from gateway.auth import AuthError, Authenticator, load_clone_config
from gateway.cache import make_cache
from gateway.metering import Meter
from gateway.service import GatewayService

MAX_BODY = 16 * 1024
_state = {}


def _get_state():
    if not _state:
        from database import get_pool
        from gateway.keys import ensure_master
        cache = make_cache()
        cfg = load_clone_config()
        master = asyncio.run(ensure_master()) if os.environ.get("GATEWAY_URL") else ""  # GATEWAY_URL on = gateway on
        _state["cfg"] = cfg or ({"_derived": {"keys": {}, "guilds": "*"}} if master else {})
        _state["auth"] = Authenticator(cfg, cache.backend, master=master)
        _state["meter"] = Meter()
        _state["svc"] = GatewayService(get_pool, cache, _state["meter"])
    return _state


class handler(BaseHTTPRequestHandler):
    def _send(self, status, obj):
        raw = json.dumps(obj, separators=(",", ":"), default=str).encode()
        enc = "gzip" in (self.headers.get("Accept-Encoding") or "") and len(raw) > 1024
        if enc:
            raw = gzip.compress(raw)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        if enc:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
        return len(raw)

    def _state_or_reply(self):
        """Startup problems get a 503 naming only the exception type (never its text), and are logged in full."""
        try:
            return _get_state()
        except Exception as exc:
            import logging
            logging.getLogger("data_gateway").exception("gateway startup failed")
            self._send(503, {"ok": False, "error": "gateway_init_failed", "detail": type(exc).__name__})
            return None

    def do_GET(self):
        st = self._state_or_reply()
        if st is None:
            return
        q = parse_qs(urlparse(self.path).query)
        if "stats" in q:
            token = os.environ.get("GATEWAY_ADMIN_TOKEN", "")
            sent = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            if not token or not hmac.compare_digest(token, sent):
                return self._send(401, {"ok": False, "error": "unauthorized"})
            out = st["meter"].summary((q.get("day") or [None])[0])
            try:
                from modules import db_meter
                out["db_queries_by_process"] = asyncio.run(db_meter.load_all())  # which queries cause database traffic
            except Exception:
                out["db_queries_by_process"] = []
            return self._send(200, out)
        self._send(200, {"ok": True, "enabled": bool(st["cfg"])})

    def do_POST(self):
        st = self._state_or_reply()
        if st is None:
            return
        if not st["cfg"]:
            return self._send(503, {"ok": False, "error": "gateway_disabled"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                return self._send(413, {"ok": False, "error": "too_large"})
            body = self.rfile.read(n)
            ident = asyncio.run(st["auth"].authenticate(self.headers, "POST", "/api/gateway", body))
            res = asyncio.run(st["svc"].call(ident, json.loads(body or b"{}"), req_bytes=n))
            self._send(200, res)
        except AuthError as e:
            self._send(e.status, {"ok": False, "error": e.code})
        except (ValueError, json.JSONDecodeError):
            self._send(400, {"ok": False, "error": "bad_request"})
        except Exception:
            self._send(500, {"ok": False, "error": "internal"})
