"""Short-lived, single-use video negotiation on the receiver's existing setup port."""
from http import HTTPStatus
import re
import secrets
from threading import Lock
import time


def read_video_description(request):
    length = request.headers.get("Content-Length", "")
    if not re.fullmatch(r"[1-9][0-9]{0,4}", length) or int(length) > 32768:
        return None
    data = request.rfile.read(int(length))
    lines = data.splitlines()
    if not lines or lines[0] != b"v=0" or len(data) != int(length):
        return None
    media = [line for line in lines if line.startswith(b"m=")]
    return data if len(media) == 1 and media[0].startswith(b"m=video ") else None


class SafariPairing:
    def __init__(self):
        self.lock = Lock()
        self.token = ""
        self.offer = self.answer = b""
        self.deadline = 0
        self.last_picture = 0

    def begin(self, offer):
        with self.lock:
            self.token = secrets.token_urlsafe(24)
            self.offer, self.answer = offer, b""
            self.deadline = time.monotonic() + 600
            self.last_picture = 0
            return self.token

    def exchange(self, token, operation, data=None):
        with self.lock:
            if token == self.token and operation in ("live", "playing") and self.answer:
                if operation == "playing":
                    self.last_picture = time.monotonic()
                return 204, b""
            if token != self.token or time.monotonic() >= self.deadline:
                return HTTPStatus.GONE, b""
            if operation == "answer" and data is None:
                return (200, self.answer) if self.answer else (204, b"")
            if self.answer:
                return 409, b""
            if operation == "offer":
                return 200, self.offer
            if operation == "submit" and data:
                self.answer = data
                return 204, b""
            return 404, b""
