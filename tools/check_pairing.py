"""Decode the QR from a real, offscreen, loopback-only packaged receiver."""
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import ProxyHandler, build_opener

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QPushButton
from screenrelay import Interface, ReceiverWindow


def decode_window(window, decoder):
    image = window.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    raw = struct.pack("<II", image.width(), image.height()) + bytes(image.constBits())
    script = """
const pixels = require('node:fs').readFileSync(0);
const decode = require(process.argv[1]);
const result = decode(new Uint8ClampedArray(pixels.subarray(8)), pixels.readUInt32LE(0), pixels.readUInt32LE(4));
if (!result) process.exit(2);
process.stdout.write(result.data);
"""
    result = subprocess.run([shutil.which("node"), "-e", script, str(decoder)],
                            input=raw, capture_output=True, timeout=10,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, "No readable QR in the rendered window"
    return result.stdout.decode("utf-8")


def run(decoder):
    app = QApplication([])
    copies = []
    window = ReceiverWindow(interface_provider=lambda: [Interface("Test", "127.0.0.1", 8)],
                            audio_output_factory=lambda: None, port=0, copy_to_clipboard=copies.append)
    window.show()
    opener = build_opener(ProxyHandler({}))

    def start():
        window.power.click()
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            app.processEvents()
            if window.phase == "waiting":
                return
            time.sleep(.01)
        raise AssertionError("Could not reach waiting state")

    def read(url):
        try:
            with opener.open(url, timeout=3) as response:
                assert "no-store" in response.headers.get("Cache-Control", "")
                return response.status, response.read().decode("utf-8")
        except HTTPError as err:
            err.close()
            return err.code, ""
        except (URLError, OSError):
            return 0, ""

    try:
        start()
        live = window.session
        link = decode_window(window, decoder)
        assert link == live.setup_url
        assert urlsplit(link).hostname == "127.0.0.1"
        assert len(live.key) == 4 and live.key.isascii() and live.key.isdecimal()
        for caption in ("server url", "stream key"):
            button = next(b for b in window.findChildren(QPushButton)
                          if b.accessibleName().lower() == "copy " + caption)
            button.click()
        assert copies == [live.server_url, live.key]
        status, html = read(link)
        assert status == 200 and all(t in html for t in (live.server_url, live.key, "pocketScreen", "Start Broadcast"))
        print("PASS scanned QR reached the session page; both desktop Copy buttons returned its exact values")
        port = urlsplit(link).port
        old_base = live.server_url
        window.power.click()
        assert window.phase == "off" and not window.pairing.isVisible()
        with socket.socket() as sock:
            assert sock.connect_ex(("127.0.0.1", port)) != 0
        start()
        new = window.session
        assert new.server_url != old_base and new.setup_url != link
        stale = urljoin(new.setup_url, urlsplit(link).path)
        assert read(stale)[0] in (403, 404)
        assert decode_window(window, decoder) == new.setup_url
        print("PASS restart produced a new publish route and QR; the previous setup path was denied")
    finally:
        window.close()
        app.processEvents()


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(strict=True))
