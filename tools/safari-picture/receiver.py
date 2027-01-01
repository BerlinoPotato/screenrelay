"""One-hour, picture-only Safari experiment. Run on the Windows receiver laptop."""
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import json
import ipaddress
import secrets
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "app"))
from phone_setup import SessionHTTPServer
from qrcodegen import QrCode


def qr(link):
    code = QrCode.encode_text(link, QrCode.Ecc.MEDIUM)
    size = code.get_size()
    path = "".join(f"M{x+4} {y+4}h1v1h-1z" for y in range(size) for x in range(size)
                   if code.get_module(x, y))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size+8} {size+8}" '
            f'shape-rendering="crispEdges"><rect width="100%" height="100%" fill="white"/>'
            f'<path d="{path}"/></svg>').encode()


class Session:
    def __init__(self, network):
        self.network = network
        self.lock = threading.Lock()
        self.token = None
        self.offer = self.answer = b""
        self.expires = 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", kind="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self, post):
        host, port = self.server.server_address
        authority = f"{host}:{port}"
        desktop = host == "127.0.0.1"
        s = self.server.session
        if (self.headers.get_all("Host") != [authority] or
            (not desktop and ipaddress.ip_address(self.client_address[0]) not in s.network) or
            (post and self.headers.get_all("Origin") != ["http://" + authority])):
            return self.reply(403)
        data = b""
        if post and self.path != "/end":
            length = self.headers.get("Content-Length", "")
            if not length.isdecimal() or not 0 < int(length) <= 32768:
                return self.reply(400)
            data = self.rfile.read(int(length))
            if not data.startswith(b"v=0") or b"m=video " not in data or b"m=audio " in data:
                return self.reply(400)
        with s.lock:
            if desktop and not post and self.path == "/":
                return self.reply(200, (HERE / "viewer.html").read_bytes(), "text/html; charset=utf-8")
            if desktop and post and self.path == "/end":
                s.token = None
                s.offer = s.answer = b""
                return self.reply(204)
            if desktop and post and self.path == "/start":
                s.token = secrets.token_urlsafe(24)
                s.offer, s.answer = data, b""
                s.expires = time.monotonic() + 600
                s.link = f"http://{s.lan}/p/{s.token}/"
                return self.reply(200, json.dumps(dict(id=s.token, link=s.link)).encode(), "application/json")
            if not s.token or time.monotonic() >= s.expires:
                return self.reply(410)
            route = f"/p/{s.token}/"
            if desktop and not post and self.path == "/qr/" + s.token:
                return self.reply(200, qr(s.link), "image/svg+xml")
            if desktop and not post and self.path == "/answer/" + s.token:
                return self.reply(200 if s.answer else 204, s.answer)
            if not desktop:
                if not post and self.path == route:
                    return self.reply(200, (HERE / "bridge.html").read_bytes(), "text/html; charset=utf-8")
                if not post and self.path == route+"offer" and not s.answer:
                    return self.reply(200, s.offer)
                if post and self.path == route+"answer" and not s.answer:
                    s.answer = data
                    return self.reply(204)
            return self.reply(404)

    def do_GET(self):
        self.handle_request(False)

    def do_POST(self):
        self.handle_request(True)


if __name__ == "__main__":
    # Import the existing discovery module without resolving this runner as 'receiver'.
    from receiver import discover_interfaces
    interfaces = discover_interfaces()
    match = next((i for i in interfaces if i.address == sys.argv[1]), None)
    if not match:
        sys.exit("Choose the IPv4 address of a connected private Wi-Fi or Ethernet adapter.")
    session = Session(ipaddress.ip_network((match.address, match.prefix_length), strict=False))
    port = int(sys.argv[2]) if len(sys.argv)>2 else 8791
    local = SessionHTTPServer("127.0.0.1", port, Handler)
    with local, SessionHTTPServer(match.address, port, Handler) as lan:
        session.lan = f"{match.address}:{port}"
        local.session = lan.session = session
        local.start()
        lan.start()
        try:
            time.sleep(3600)
        finally:
            lan.close()
            local.close()
