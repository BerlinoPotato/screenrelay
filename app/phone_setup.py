"""An in-memory connection page for one receiver session on its selected network."""
from html import escape
from http.server import BaseHTTPRequestHandler
import ipaddress
import json
import secrets
import socket
from socketserver import ThreadingTCPServer
from string import Template
from threading import Event, Lock, Thread
from pathlib import Path
from safari_pairing import SafariPairing, read_video_description


_PAGE = Template("""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connection details | Screen Relay</title>
<style>
* { box-sizing: border-box; }
body { margin: 0; color: #172530; background: #fff; font: 1rem/1.45 system-ui,sans-serif; }
main { margin: auto; max-width: 32rem; padding: 1.5rem clamp(1rem,5vw,2rem); }
h1 { font-size: 1.45rem; margin: 0 0 1rem; }
h2 { font-size: 1.1rem; margin: 1.25rem 0 .5rem; }
label { display: block; color: #405760; font-size: .875rem; margin: .8rem 0 .25rem; }
.field { display: flex; align-items: center; gap: .5rem; }
input,textarea { flex: 1; min-width: 0; padding: .5rem; color: #1f3640; background: #f8fafa;
  border: 1px solid #b8c8cc; border-radius: .3rem; font: 1rem/1.4 ui-monospace,monospace; }
textarea { resize: vertical; overflow-wrap: anywhere; }
input { font-size: 1.15rem; letter-spacing: .08em; }
button { min-height: 44px; padding: .4rem .85rem; border: 1px solid #afbec4; border-radius: .3rem;
  background: #edf3f4; color: #203e49; font: inherit; cursor: pointer; }
:focus-visible { outline: 2px solid #275c74; outline-offset: 2px; }
@media (forced-colors: active) { :focus-visible { outline-color: Highlight; } }
ol { padding-inline-start: 1.5rem; margin: 0; }
li + li { margin-top: .45rem; }
[role=status] { color: #355562; font-size: .9rem; }
</style></head>
<body><main><h1>Connection details</h1>
<label for="server">Server URL</label>
<div class="field"><textarea readonly rows="3" spellcheck="false" id="server">$server</textarea>
<button type="button" data-field="server" aria-label="Copy server URL">Copy</button></div>
<label for="key">Stream key</label>
<div class="field"><input type="text" readonly id="key" value="$key">
<button type="button" data-field="key" aria-label="Copy stream key">Copy</button></div>
<p role="status"></p>
<h2>Start sharing</h2><ol>
<li>Tap <strong>Copy</strong> beside <strong>Server URL</strong>.</li>
<li>Open <strong>pocketScreen</strong> and choose <strong>RTMP</strong>. Paste the URL and enter <strong>$key</strong> as the stream key.</li>
<li>Choose <strong>App audio</strong>. Start sharing, then tap <strong>Start Broadcast</strong>.</li>
</ol></main>
<script>
const statusText = document.querySelector('[role=status]');
for (const button of document.querySelectorAll('button[data-field]')) {
  button.addEventListener('click', async () => {
    const field = document.getElementById(button.dataset.field);
    const label = field.labels[0].textContent;
    try {
      await navigator.clipboard.writeText(field.value);
      statusText.textContent = label + ' copied.';
      return;
    } catch {
      // Private LAN HTTP commonly provides only selection-based copy.
    }
    field.focus();
    field.select();
    field.setSelectionRange(0, field.value.length);
    let copied = false;
    try { copied = document.execCommand('copy'); } catch {}
    statusText.textContent = copied ? label + ' copied.' : label + ' selected. Choose Copy from the selection menu.';
  });
}
</script></body></html>""")


class _Request(BaseHTTPRequestHandler):
    def safari(self, post):
        server = self.server
        host = "%s:%s" % server.server_address
        if (self.headers.get_all("Host") != [host] or server.stopping.is_set()
                or ipaddress.IPv4Address(self.client_address[0]) not in server.network
                or (post and self.headers.get_all("Origin") != ["http://" + host])):
            self.reply(403)
            return
        parts = self.path.split("/")
        if len(parts) != 4 or parts[1] != "safari":
            self.reply(404)
            return
        _, _, token, action = parts
        if not post and action in ("", "offer"):
            status, body = server.safari.exchange(token, "offer")
            if status == 200 and not action:
                self.reply(200, server.bridge)
            else:
                self.reply(status, body, "text/plain")
        elif post and action == "answer":
            data = read_video_description(self)
            if data is None:
                self.reply(400)
            else:
                self.reply(*server.safari.exchange(token, "submit", data))
        else:
            self.reply(404)

    def do_POST(self):
        self.safari(True)

    def do_GET(self):
        server = self.server
        if self.path.startswith("/safari/"):
            self.safari(False)
        elif ipaddress.IPv4Address(self.client_address[0]) not in server.network:
            self.reply(403)
        elif server.stopping.is_set() or self.path != server.path:
            self.reply(404)
        elif self.headers.get("Accept", "").strip().lower() == "application/json":
            self.reply(200, server.pairing, "application/json")
        else:
            self.reply(200, server.page)

    def reply(self, status, body=b"", media_type="text/html; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Vary", "Accept")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, format, *args):
        # Even a successful request line contains a session credential.
        pass


class SessionHTTPServer(ThreadingTCPServer):
    """Bounded, in-memory HTTP service with interruptible session teardown."""
    request_queue_size = 8

    def __init__(self, address, port, handler):
        self.stopping = Event()
        self.clients = set()
        self.lock = Lock()
        super().__init__((address, port), handler)

    def start(self):
        self.worker = Thread(target=self.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        try:
            self.worker.start()
        except RuntimeError:
            self.server_close()
            raise

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, client_address):
        request.settimeout(3)
        with self.lock:
            if len(self.clients) >= self.request_queue_size:
                request.close()
                return
            self.clients.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        try:
            super().shutdown_request(request)
        finally:
            with self.lock:
                self.clients.discard(request)

    def handle_error(self, request, client_address):
        # Disconnected clients and partial requests during shutdown are expected.
        pass

    def close(self):
        self.stopping.set()
        self.shutdown()
        with self.lock:
            clients = tuple(self.clients)
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            # HTTP's buffered reader holds a reference. On Windows, shutdown
            # alone leaves its pending select asleep until the socket timeout.
            descriptor = client.detach()
            if descriptor != -1:
                socket.close(descriptor)
        self.server_close()  # Waits for handlers after interrupting their sockets.
        self.worker.join()


class PhoneSetup(SessionHTTPServer):
    def __init__(self, address, port, network, server_url, key):
        self.network = network
        self.safari = SafariPairing()
        self.bridge = Path(__file__).with_name("safari-bridge.html").read_bytes()
        self.path = "/setup/" + secrets.token_urlsafe(16)
        self.page = _PAGE.substitute(server=escape(server_url), key=escape(key)).encode()
        self.pairing = json.dumps({"version": 1, "name": socket.gethostname(),
                                   "serverURL": server_url, "streamKey": key}).encode()
        super().__init__(address, port, _Request)
        self.url = f"http://{address}:{self.server_address[1]}{self.path}"
        self.start()
