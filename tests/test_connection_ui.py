"""Exercise the receiver's pairing controls without a real network or clipboard."""
from concurrent.futures import Future
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QFont, QFontDatabase, QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea
from screenrelay import Interface, ReceiverError, ReceiverWindow


class LocalSession:
    def __init__(self, _, interface, port):
        self.interface = interface
        self.server_url = "rtmp://192.0.2.24:1935/live/example"
        self.key = "0042"
        self.setup_url = "http://192.0.2.24:6000/p/sample-only"
        self.viewer_url = "http://127.0.0.1:6123/sample-only/"
        self.viewer_stop_requested = self.closed = False
        self.process = SimpleNamespace(running=lambda: not self.closed)

    def open_web_viewer(self):
        return self.viewer_url

    def probe(self):
        return 404

    def close(self):
        self.closed = True


class ConnectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        assert cls.qt.platformName() == "offscreen"
        if not QFontDatabase.families():
            fonts = Path(os.environ["WINDIR"]) / "Fonts"
            for name in ("segoeui.ttf", "segoeuib.ttf", "consola.ttf"):
                QFontDatabase.addApplicationFont(str(fonts / name))
            cls.qt.setFont(QFont("Segoe UI", 9))

    def setUp(self):
        self.copies = []
        self.opened = []
        self.window = ReceiverWindow(interface_provider=lambda: [], audio_output_factory=lambda: None,
                                     copy_to_clipboard=self.copies.append,
                                     browser_opener=lambda url: self.opened.append(url) or True)
        self.window.show()
        self.qt.processEvents()
        self.addCleanup(self.window.close)

    def wait_for_sender(self, pin="0042", link="http://192.0.2.24:6000/p/sample-only"):
        session = SimpleNamespace(
            server_url="rtmp://192.0.2.24:1935/live/example", key=pin, setup_url=link,
            process=SimpleNamespace(running=lambda: True), viewer_stop_requested=False, close=lambda: None)
        self.window.session = session
        self.window.next_scan = self.window.next_probe = float("inf")
        self.window._render("starting")
        self.window.probe_future = Future()
        self.window.probe_future.set_result(404)
        self.window._tick()
        self.qt.processEvents()
        self.assertEqual(self.window.phase, "waiting")
        return session

    def label(self, name):
        label = self.window.findChild(QLabel, name)
        self.assertIsNotNone(label, f"The window needs a {name} label")
        return label

    def copy_button(self, caption):
        matches = [b for b in self.window.findChildren(QPushButton)
                   if b.accessibleName().lower() == f"copy {caption}" and b.isVisible()]
        self.assertEqual(len(matches), 1, f"Missing keyboard-accessible Copy for {caption}")
        self.assertTrue(matches[0].focusPolicy() & Qt.FocusPolicy.TabFocus)
        return matches[0]

    def test_waiting_displays_scan_and_four_current_steps(self):
        self.wait_for_sender()
        qr = self.label("setupQr")
        self.assertTrue(qr.isVisible() and not qr.pixmap().isNull())
        self.assertGreaterEqual(qr.pixmap().width(), 144)
        self.assertTrue(qr.accessibleName())
        steps = self.label("setupSteps")
        self.assertTrue(steps.isVisible())
        for text in ("1.", "2.", "3.", "4.", "Camera", "Server URL", "Paste", "0042", "RTMP",
                     "pocketScreen", "App audio", "Start Broadcast"):
            self.assertIn(text, steps.text())

    def test_copy_buttons_copy_correct_values_and_report_what_was_copied(self):
        session = self.wait_for_sender()
        self.copy_button("server url").click()
        self.assertEqual(self.copies, [session.server_url])
        feedback = self.label("copyFeedback")
        self.assertTrue(feedback.isVisible())
        self.assertIn("server url copied", feedback.text().lower())
        button = self.copy_button("stream key")
        button.setFocus()
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            self.qt.sendEvent(button, QKeyEvent(kind, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(self.copies, [session.server_url, "0042"])
        self.assertIn("stream key copied", feedback.text().lower())

    def test_unavailable_setup_page_offers_manual_entry_and_copy(self):
        session = self.wait_for_sender(link=None)
        self.assertFalse(self.label("setupQr").isVisible())
        steps = self.label("setupSteps")
        self.assertTrue(steps.isVisible())
        self.assertIn("QR setup is unavailable", steps.text())
        self.assertIn("0042", steps.text())
        self.assertNotIn("Camera", steps.text())
        self.copy_button("server url").click()
        self.copy_button("stream key").click()
        self.assertEqual(self.copies, [session.server_url, "0042"])

    def test_receive_then_wait_reuses_pairing_and_stop_clears_it(self):
        self.wait_for_sender()
        qr = self.label("setupQr")
        first = qr.pixmap().cacheKey()
        self.window._render("receiving")
        self.assertFalse(qr.isVisible() or self.window.fields.isVisible())
        self.window._render("waiting")
        self.assertTrue(qr.isVisible())
        self.assertEqual(qr.pixmap().cacheKey(), first)
        self.copy_button("stream key").click()
        self.window.power.click()
        self.assertEqual(self.window.phase, "off")
        self.assertFalse(self.window.fields.isVisible() or qr.isVisible())
        self.assertTrue(qr.pixmap().isNull())
        for widget in (self.window.url_field, self.window.key_field, self.label("setupSteps"),
                       self.label("copyFeedback")):
            self.assertEqual(widget.text(), "")
        self.wait_for_sender("0159", "http://192.0.2.24:6000/p/another-sample")
        self.assertNotEqual(qr.pixmap().cacheKey(), first)
        self.assertIn("0159", self.label("setupSteps").text())
        self.assertNotIn("0042", self.label("setupSteps").text())

    def test_narrow_short_window_stacks_instructions_and_allows_scrolling(self):
        self.wait_for_sender()
        qr = self.label("setupQr")
        steps = self.label("setupSteps")
        def origin(widget):
            return widget.mapTo(self.window, QPoint(0, 0))
        self.assertGreaterEqual(origin(steps).x(), origin(qr).x() + qr.width())
        self.window.resize(360, 300)
        self.qt.processEvents()
        self.assertLessEqual(self.window.width(), 360)
        self.assertLessEqual(self.window.height(), 300)
        self.assertGreaterEqual(origin(steps).y(), origin(qr).y() + qr.height())
        scroller = self.window.findChild(QScrollArea)
        self.assertIsNotNone(scroller)
        self.assertGreater(scroller.verticalScrollBar().maximum(), 0)
        scroller.verticalScrollBar().setValue(scroller.verticalScrollBar().maximum())
        self.assertLessEqual(steps.mapTo(scroller.viewport(), steps.rect().bottomLeft()).y(),
                             scroller.viewport().height())
        self.assertTrue(self.window.rect().contains(origin(self.window.guide)))

    def test_normal_size_after_short_window_fits_all_instructions(self):
        self.window.resize(360, 300)
        self.wait_for_sender()
        self.window.resize(440, 300)
        self.window._render("waiting")
        self.qt.processEvents()
        scroller = self.window.findChild(QScrollArea)
        self.assertFalse(scroller.verticalScrollBar().isVisible())
        self.assertEqual(scroller.verticalScrollBar().value(), 0)
        steps = self.label("setupSteps")
        self.assertGreaterEqual(steps.height(), steps.heightForWidth(steps.width()))

    def test_copy_feedback_fits_beside_viewer_at_minimum_width(self):
        self.wait_for_sender()
        self.window.resize(320, self.window.height())
        self.copy_button("server url").click()
        self.qt.processEvents()
        feedback = self.window.feedback
        metrics = feedback.fontMetrics()
        if metrics.horizontalAdvance(feedback.text()) > feedback.width():
            self.assertTrue(feedback.wordWrap(), "Copy feedback is clipped by the viewer button")
            self.assertGreaterEqual(feedback.height(), feedback.heightForWidth(feedback.width()))
        self.assertEqual(self.window.width(), 320)

    def viewer_button(self):
        matches = [b for b in self.window.findChildren(QPushButton) if b.text() == "Open web viewer"]
        self.assertEqual(len(matches), 1, "Missing Open web viewer in the controller")
        return matches[0]

    def run_network_check(self):
        self.window.network_future.result(timeout=2)
        self.window._tick()

    def finish_start(self):
        self.run_network_check()
        self.window.probe_future.result(timeout=2)
        self.window._tick()

    def set_status(self, status):
        self.window.probe_future = Future()
        self.window.probe_future.set_result(status)
        self.window._tick()

    def test_web_start_uses_selected_private_network_then_rechecks_it(self):
        wifi = Interface("Wi-Fi", "192.0.2.24", 24)
        lan = Interface("Ethernet", "192.0.2.44", 24)
        opened = []
        self.window.browser_opener = lambda url: opened.append(url.toString()) or True
        self.window.interface_provider = lambda: [wifi, lan]
        button = self.viewer_button()
        self.assertLess(button.x(), self.window.guide.x())
        self.assertEqual(button.y(), self.window.guide.y())
        with patch("screenrelay.Session", LocalSession):
            button.click()
            self.run_network_check()
            self.assertEqual(self.window.phase, "choice")
            self.assertEqual(opened, [])
            self.assertFalse(self.window.power.isEnabled())
            self.window.network_group.button(1).click()
            self.window.power.click()
            self.finish_start()
            session = self.window.session
            self.assertIs(session.interface, lan)
            self.assertEqual(opened, [session.viewer_url])
            self.assertEqual(self.window.status.text(), "Waiting for a broadcast")
            self.assertFalse(self.window.fields.isVisible() or self.window.pairing.isVisible())
            self.assertIn("web viewer", self.window.note.text())
            self.set_status(200)
            self.assertEqual(self.window.status.text(), "Receiving")
            self.assertIsNone(self.window.player)
            self.set_status(404)
            self.assertFalse(self.window.pairing.isVisible())
            self.window.interface_provider = lambda: [wifi]
            self.window.next_scan = 0
            self.window._tick()
            self.run_network_check()
            self.assertEqual(self.window.phase, "off")
            self.assertTrue(session.closed)
            self.assertIn("network changed", self.window.note.text())
            self.window.power.click()
            self.finish_start()
            self.assertTrue(self.window.pairing.isVisible())
            self.assertEqual(opened, [session.viewer_url])

    def test_failed_browser_launch_preserves_native_session_and_can_retry(self):
        session = self.wait_for_sender()
        session.open_web_viewer = lambda: "http://127.0.0.1:6123/sample-only/"
        button = self.viewer_button()
        self.window.browser_opener = lambda _: False
        button.click()
        self.assertIs(self.window.session, session)
        self.assertTrue(self.window.pairing.isVisible())
        self.assertIn("browser", self.window.note.text().lower())
        self.window.browser_opener = lambda _: True
        button.click()
        self.assertFalse(self.window.pairing.isVisible())
        session.viewer_stop_requested = True
        self.window._tick()
        self.assertEqual(self.window.phase, "off")
        self.assertEqual(self.window.key_field.text(), "")

    def test_switch_from_playback_only_releases_native_player_after_viewer_opens(self):
        from PySide6.QtMultimedia import QMediaPlayer
        session = self.wait_for_sender()
        player = self.window.player = QMediaPlayer(self.window)
        self.window.playback.show()
        self.window._render("receiving")
        session.open_web_viewer = lambda: "http://127.0.0.1:6123/sample-only/"
        self.window.browser_opener = lambda _: False
        button = self.viewer_button()
        button.click()
        self.assertIs(self.window.player, player)
        self.assertTrue(self.window.playback.isVisible())
        self.window.browser_opener = lambda _: True
        button.click()
        self.assertIsNone(self.window.player)
        self.assertFalse(self.window.playback.isVisible())
        self.set_status(200)
        self.assertIsNone(self.window.player)
        self.assertEqual(self.window.phase, "receiving")

    def test_web_setup_error_after_start_preserves_native_pairing(self):
        wifi = Interface("Wi-Fi", "192.0.2.24", 24)
        self.window.interface_provider = lambda: [wifi]
        self.window.browser_opener = lambda _: self.fail("A viewer URL was unavailable")
        with patch("screenrelay.Session", LocalSession), patch.object(
                LocalSession, "open_web_viewer", side_effect=ReceiverError("Viewer unavailable.")):
            self.viewer_button().click()
            self.finish_start()
        self.assertEqual(self.window.phase, "waiting")
        self.assertTrue(self.window.pairing.isVisible())
        self.assertIn("Viewer unavailable.", self.window.note.text())

    def test_no_private_network_opens_no_viewer(self):
        self.window.browser_opener = lambda _: self.fail("No private network was selected")
        self.viewer_button().click()
        self.run_network_check()
        self.assertEqual(self.window.phase, "off")
        self.assertIn("Private", self.window.note.text())

    def test_guide_opens_for_current_playback_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            classic = Path(folder, "Guide.html")
            native = Path(folder, "native-setup.html")
            classic.touch()
            native.touch()
            self.window.guide_path = classic
            with patch("screenrelay.QDesktopServices.openUrl", return_value=False):
                self.window.guide.click()
                self.assertTrue(self.opened, "Setup guide must use the injected browser opener")
                self.assertEqual(Path(self.opened[-1].toLocalFile()), classic)
                self.assertEqual(self.opened[-1].fragment(), "guide")
                session = self.wait_for_sender()
                session.open_web_viewer = lambda: "http://127.0.0.1:6123/sample-only/"
                self.viewer_button().click()
                self.window.guide.click()
                self.assertEqual(Path(self.opened[-1].toLocalFile()), native)
                native.unlink()
                self.window.guide.click()
                self.assertEqual(Path(self.opened[-1].toLocalFile()), classic)


if __name__ == "__main__":
    unittest.main()
