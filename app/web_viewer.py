"""A session-scoped browser viewer and its on-demand loopback HLS reader."""
import base64
from contextlib import ExitStack
from html import escape
from http.client import HTTPException
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import secrets
import socket
from string import Template
from threading import Event, Lock
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request

from phone_setup import SessionHTTPServer
from safari_pairing import read_video_description
from qrcodegen import QrCode
from winjob import OwnedProcess

HERE = Path(__file__).parent
LOOPBACK = "127.0.0.1"
MEDIA_PARAM = r"(?:session=[A-Za-z0-9_-]+|_HLS_(?:msn|part)=[0-9]+|_HLS_skip=(?:YES|v2))"
MEDIA_FILE = re.compile(r"media/([a-zA-Z0-9_-]+\.(?:m3u8|mp4|m4s|mp))"
                        rf"(\?{MEDIA_PARAM}(?:&{MEDIA_PARAM})*)?\Z")
REOPEN = b"Open the web viewer from Screen Relay on this laptop."
LANDING = (b'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Screen Relay</title>'
           b'<script src="/start.js"></script></head><body><main><h1>Screen Relay</h1><p>'
           + REOPEN + b'</p></main></body></html>')
START_SCRIPT = b"""'use strict';
(async () => {
  const invitation = location.hash.slice(1);
  if (!invitation) return;
  const safari = location.pathname === '/safari';
  history.replaceState(null, '', '/');
  try {
    const reply = await fetch('/join', {method: 'POST',
      headers: {'X-Screen-Relay-Invite': invitation}});
    if (reply.ok) location.replace((await reply.json()).page + (safari ? 'safari/' : ''));
  } catch {}
})();
"""


class _LocalRedirect(HTTPRedirectHandler):
    """MediaMTX checks cookie support by redirecting a playlist to itself."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if (new.scheme, new.netloc, new.path) != (old.scheme, old.netloc, old.path):
            raise OSError("Unexpected HLS redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _qr_svg(url):
    code = QrCode.encode_text(url, QrCode.Ecc.MEDIUM)
    size = code.get_size()
    modules = "".join(f"M{x+4},{y+4}h1v1h-1z" for y in range(size) for x in range(size)
                      if code.get_module(x, y))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size+8} {size+8}" '
            f'shape-rendering="crispEdges"><rect width="100%" height="100%" fill="white"/>'
            f'<path d="{modules}" fill="black"/></svg>').encode()


class _ViewerRequest(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, status, body=b"", media_type="text/plain", *, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                         "img-src 'self'; connect-src 'self'; media-src 'self' blob:; "
                         "worker-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def resource(self):
        server = self.server
        if (self.client_address[0] != LOOPBACK or self.headers.get_all("Host") != [server.host]
                or self.headers.get_all("Origin", []) not in ([], [server.origin])
                or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")):
            self.reply(403)
        elif server.stopping.is_set():
            self.reply(410, REOPEN)
        elif self.path in ("/", "/safari", "/start.js", "/join"):
            return self.path
        elif not self.path.startswith(server.path):
            self.reply(404, REOPEN)
        elif server.cookie not in (part.strip() for part in self.headers.get("Cookie", "").split(";")):
            self.reply(403, REOPEN)
        else:
            return self.path[len(server.path):]
        return None

    def do_GET(self):
        item = self.resource()
        if item is None:
            return
        server = self.server
        if item in ("/", "/safari"):
            self.reply(200, LANDING, "text/html; charset=utf-8")
        elif item == "/start.js":
            self.reply(200, START_SCRIPT, "text/javascript")
        elif item in server.assets:
            self.reply(200, *server.assets[item])
        elif item.startswith(("safari/answer/", "safari/live/", "safari/playing/")):
            self.reply(*server.session.safari_pairing.exchange(item.split("/")[-1], item.split("/")[1]))
        elif item.startswith("safari/qr/"):
            token = item.split("/")[-1]
            status, _ = server.session.safari_pairing.exchange(token, "offer")
            self.reply(status, _qr_svg(server.safari_link(token)) if status == 200 else b"", "image/svg+xml")
        elif item == "state":
            state = {"sharing": server.session.probe() == 200,
                     "stopped": server.stop_requested.is_set()}
            self.reply(200, json.dumps(state).encode(), "application/json")
        elif item == "stop":
            self.reply(405)
        elif len(item) < 240 and (match := MEDIA_FILE.fullmatch(item)):
            try:
                status, media_type, body = server.read_hls(match[1] + (match[2] or ""))
            except (OSError, HTTPException):
                self.reply(503)
            else:
                self.reply(status, body, media_type)
        else:
            self.reply(404)

    def do_POST(self):
        item = self.resource()
        if item is None:
            return
        if self.headers.get("Origin") != self.server.origin:
            self.reply(403)
        elif item == "/join":
            invitations = self.headers.get_all("X-Screen-Relay-Invite", [])
            if len(invitations) != 1 or not self.server.claim(invitations[0]):
                self.reply(403, REOPEN)
                return
            self.reply(200, json.dumps({"page": self.server.path}).encode(), "application/json",
                       cookie=f"{self.server.cookie}; Path={self.server.path}; HttpOnly; SameSite=Strict")
        elif item == "safari/offer":
            offer = read_video_description(self)
            if offer is None:
                self.reply(400)
            else:
                token = self.server.session.safari_pairing.begin(offer)
                self.reply(200, json.dumps({"token": token, "link": self.server.safari_link(token)}).encode(), "application/json")
        elif item != "stop":
            self.reply(404)
        elif self.headers.get_all("X-Screen-Relay") != ["stop"]:
            self.reply(403)
        else:
            self.server.stop_requested.set()
            self.reply(204)


class WebViewer(SessionHTTPServer):
    def __init__(self, engine, session, hls_port):
        self.session = session
        self.stop_requested = Event()
        self.path = f"/watch/{time.time_ns()}/"
        self.invitation = None
        self.invitation_lock = Lock()
        self.invitation_expires = 0
        self.cookie = "ScreenRelayView=" + secrets.token_urlsafe(24)
        self.hls_port = hls_port
        self.http = build_opener(ProxyHandler({}), _LocalRedirect(), HTTPCookieProcessor(CookieJar()))
        password = secrets.token_urlsafe(24)
        self.auth = "Basic " + base64.b64encode(("viewer:" + password).encode()).decode()
        template = Template((HERE / "viewer.html").read_text(encoding="utf-8"))
        self.assets = {
            "": (template.substitute(name=escape(socket.gethostname()), link=escape(session.setup_url),
                                     key=escape(session.key)).encode(), "text/html; charset=utf-8"),
            "viewer.js": ((HERE / "viewer.js").read_bytes(), "text/javascript"),
            "qr.svg": (_qr_svg(session.setup_url), "image/svg+xml"),
            "safari/": ((HERE / "safari-viewer.html").read_bytes(), "text/html; charset=utf-8"),
            "safari/viewer.js": ((HERE / "safari-viewer.js").read_bytes(), "text/javascript"),
        }
        config = HERE / "viewer.yml"
        if not config.is_file():
            raise FileNotFoundError(config.name)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MTX_", "RTSP_"))}
        env.update(MTX_HLSADDRESS=f"{LOOPBACK}:{hls_port}",
                   MTX_PATHS_SCREEN_SOURCE=session.playback_url,
                   MTX_AUTHINTERNALUSERS_0_USER="viewer", MTX_AUTHINTERNALUSERS_0_PASS=password,
                   MTX_AUTHINTERNALUSERS_0_IPS=LOOPBACK,
                   MTX_AUTHINTERNALUSERS_0_PERMISSIONS_0_ACTION="read",
                   MTX_AUTHINTERNALUSERS_0_PERMISSIONS_0_PATH="screen")
        with ExitStack() as cleanup:
            self.process = OwnedProcess(engine, config, env)
            cleanup.callback(self.process.close)
            deadline = time.monotonic() + 3
            while self.process.running() and time.monotonic() < deadline:
                try:
                    status, _, player = self.read_hls("hls.min.js")
                except (OSError, HTTPException):
                    time.sleep(.04)
                    continue
                if status == 200 and b"Hls" in player:
                    self.assets["hls.min.js"] = (player, "text/javascript")
                    break
                raise RuntimeError("Local HLS player unavailable")
            else:
                raise RuntimeError("Local HLS reader unavailable")
            super().__init__(LOOPBACK, 0, _ViewerRequest)
            cleanup.callback(self.server_close)
            self.host = f"{LOOPBACK}:{self.server_address[1]}"
            self.origin = "http://" + self.host
            self.start()
            cleanup.pop_all()

    def safari_link(self, token):
        return "http://" + urlsplit(self.session.setup_url).netloc + "/safari/" + token + "/"

    def new_invitation(self):
        with self.invitation_lock:
            self.invitation = secrets.token_urlsafe(24)
            self.invitation_expires = time.monotonic() + 60
            return self.origin + "/#" + self.invitation

    def claim(self, value):
        with self.invitation_lock:
            if (self.invitation is None or time.monotonic() >= self.invitation_expires
                    or not value.isascii() or not secrets.compare_digest(self.invitation, value)):
                return False
            self.invitation = None
            return True

    def read_hls(self, name):
        request = Request(f"http://{LOOPBACK}:{self.hls_port}/screen/{name}",
                          headers={"Authorization": self.auth})
        try:
            response = self.http.open(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.headers.get_content_type(), response.read()

    def close(self):
        self.stopping.set()
        self.process.close()
        super().close()
