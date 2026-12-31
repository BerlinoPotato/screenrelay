"""Quiet receiver checks using a real child engine and an off-screen Qt window."""
import os
import json
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtMultimedia import QVideoFrame, QtVideo
from PySide6.QtWidgets import QApplication, QRadioButton

try:
    import screenrelay as relay
except ModuleNotFoundError as exc:
    if exc.name != "screenrelay":
        raise
    relay = None


class ReceiverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.engine = ROOT / ".build" / "mediamtx-1.23.0" / "mediamtx.exe"

    def setUp(self):
        self.assertIsNotNone(relay, "Receiver implementation is missing")
        self.interfaces = [relay.Interface("Test link", "127.0.0.1", 8)]

    def create(self, **kwargs):
        opts = dict(engine_path=self.engine, interface_provider=lambda: self.interfaces[:],
                    audio_output_factory=lambda: None, port=0)
        opts.update(kwargs)
        self.window = relay.ReceiverWindow(**opts)
        self.addCleanup(self.window.close)
        self.window.show()
        return self.window

    def until(self, condition, limit=10):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            self.app.processEvents()
            if condition():
                return
            time.sleep(.015)
        self.fail("Timed out waiting for receiver state: " + self.window.status.text()
                  + " / " + self.window.note.text())

    def start(self, w):
        w.power.click()
        self.until(lambda: w.status.text() == "Waiting for a broadcast")

    def test_starts_off_rotates_publish_path_and_closes_listeners(self):
        w = self.create()
        self.assertEqual(w.status.text(), "Off")
        self.assertIsNone(w.session)
        self.start(w)
        self.assertTrue(len(w.key_field.text()) == 4 and w.key_field.text().isascii()
                        and w.key_field.text().isdigit(), "Expected four decimal digits")
        old_url = urlsplit(w.url_field.text())
        old_port = w.session.port
        self.assertEqual((old_url.scheme, old_url.hostname, old_url.port), ("rtmp", "127.0.0.1", old_port))
        self.assertTrue(old_url.path.startswith("/live/") and len(old_url.path) > len("/live/"))
        with socket.create_connection(("127.0.0.1", old_port), .5):
            pass
        w.power.click()
        self.assertIsNone(w.session)
        self.assertEqual(w.key_field.text(), "")
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", old_port), .4)
        self.start(w)
        self.assertTrue(urlsplit(w.url_field.text()).path != old_url.path)

    def test_read_permission_is_loopback_host_only(self):
        w = self.create()
        self.start(w)
        with socket.create_connection(("127.0.0.1", w.session.rtsp_port), timeout=4,
                                      source_address=("127.0.0.2", 0)) as remote:
            packet = f"DESCRIBE {w.session.playback_url} RTSP/1.0\r\nCSeq: 1\r\n\r\n"
            remote.sendall(packet.encode("ascii"))
            self.assertTrue(remote.recv(512).startswith(b"RTSP/1.0 401"))
        self.assertEqual(w.session.probe(), 404)

    def test_abrupt_controller_exit_releases_the_engine(self):
        child = """
import os,sys,time
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0,'app')
from receiver import Session,Interface
s=Session(Path('.build/mediamtx-1.23.0/mediamtx.exe'),Interface('Test','127.0.0.1',8),0)
for i in range(25):
    if s.probe()==404: break
    time.sleep(.05)
else: sys.exit(1)
print(s.port,s.rtsp_port,urlsplit(s.setup_url).port,flush=True)
os._exit(0)
"""
        proc = subprocess.run([sys.executable, "-c", child], capture_output=True, timeout=8,
                              creationflags=subprocess.CREATE_NO_WINDOW, cwd=ROOT, check=True)
        for port in map(int, proc.stdout.split()):
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", port), .5)

    def test_windows_query_only_offers_private_physical_lan(self):
        from receiver import _NETWORK_QUERY
        source = """
function Get-NetAdapter {
  foreach ($pair in @(@(2,71),@(3,6),@(4,243),@(5,71))) {
    [pscustomobject]@{ Status='Up'; ifIndex=$pair[0]; InterfaceType=$pair[1] }
  }
}
function Get-NetConnectionProfile {
  foreach ($id in 2..5) {
    $kind = if ($id -eq 5) {'Public'} else {'Private'}
    [pscustomobject]@{ InterfaceIndex=$id; InterfaceAlias="Card $id"; Name='Lab'; NetworkCategory=$kind }
  }
}
function Get-NetIPAddress($InterfaceIndex,$AddressFamily) {
  [pscustomobject]@{ AddressState='Preferred'; SkipAsSource=$false; IPAddress="192.0.2.$InterfaceIndex"; PrefixLength=24 }
}
"""
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                 source + _NETWORK_QUERY], capture_output=True, timeout=6, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual([row["index"] for row in json.loads(result.stdout)], [2, 3])

    def test_sender_network_disappears_stops_listener(self):
        w = self.create()
        self.start(w)
        setup_port = urlsplit(w.session.setup_url).port
        self.interfaces.clear()
        self.until(lambda: w.session is None)
        self.assertIn("network", w.note.text().lower())
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", setup_port), .4)

    def test_missing_private_network_and_missing_engine_are_actionable(self):
        self.interfaces.clear()
        w = self.create(engine_path=ROOT / "missing-engine.exe")
        w.power.click()
        self.until(lambda: "private" in w.note.text().lower() and w.status.text() == "Off")
        self.interfaces.append(relay.Interface("Test link", "127.0.0.1", 8))
        w.power.click()
        self.until(lambda: "extract" in w.note.text().lower())
        self.assertIsNone(w.session)

    def test_busy_port_leaves_owner_alive_and_reports_problem(self):
        with socket.socket() as occupied:
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            w = self.create(port=occupied.getsockname()[1])
            w.power.click()
            self.until(lambda: "port" in w.note.text().lower() and w.status.text() == "Off")
            self.assertIsNone(w.session)
            with socket.create_connection(occupied.getsockname(), .5):
                pass

    def test_cancelled_start_cannot_open_a_listener(self):
        gate = threading.Event()
        def delayed():
            gate.wait(4)
            return self.interfaces[:]
        w = self.create(interface_provider=delayed)
        w.power.click()
        w.power.click()
        gate.set()
        self.until(lambda: w.status.text() == "Off")
        for _ in range(40):
            self.app.processEvents()
            time.sleep(.02)
        self.assertIsNone(w.session)

    def test_multiple_networks_require_a_radio_choice(self):
        self.interfaces.append(relay.Interface("Other link", "127.0.0.2", 8))
        w = self.create()
        w.power.click()
        self.until(lambda: len(w.findChildren(QRadioButton)) == 2)
        self.assertIsNone(w.session)
        radios = w.findChildren(QRadioButton)
        next(button for button in radios if "127.0.0.2" in button.text()).click()
        self.start(w)
        self.assertIn("127.0.0.2", w.url_field.text())

    def test_rotated_frame_preserves_the_four_corners_in_work_area(self):
        w = self.create()
        img = QImage(800, 400, QImage.Format.Format_RGB32)
        p = QPainter(img)
        for x, y, name in [(0, 0, "red"), (400, 0, "blue"), (0, 200, "lime"), (400, 200, "yellow")]:
            p.fillRect(x, y, 400, 200, QColor(name))
        p.end()
        frame = QVideoFrame(img)
        frame.setRotation(QtVideo.Rotation.Clockwise90)
        w.playback.present(frame)
        self.app.processEvents()
        self.assertAlmostEqual(w.playback.width() / w.playback.height(), .5, delta=.007)
        self.assertTrue(w.playback.screen().availableGeometry().contains(w.playback.frameGeometry()))
        result = w.playback.grab().toImage()
        x, y = result.width() - 3, result.height() - 3
        self.assertEqual([result.pixelColor(a, b).name() for a, b in [(2, 2), (x, 2), (2, y), (x, y)]],
                         ["#00ff00", "#ff0000", "#ffff00", "#0000ff"])
        w.playback.present(QVideoFrame(img))
        self.app.processEvents()
        self.assertAlmostEqual(w.playback.width() / w.playback.height(), 2, delta=.007)


if __name__ == "__main__":
    unittest.main()
