"""Exercise the receiver's pairing controls without a real network or clipboard."""
from concurrent.futures import Future
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QFont, QFontDatabase, QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea
from screenrelay import ReceiverWindow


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
        self.window = ReceiverWindow(interface_provider=lambda: [], audio_output_factory=lambda: None,
                                     copy_to_clipboard=self.copies.append)
        self.window.show()
        self.qt.processEvents()
        self.addCleanup(self.window.close)

    def wait_for_sender(self, pin="0042", link="http://192.0.2.24:6000/p/sample-only"):
        session = SimpleNamespace(
            server_url="rtmp://192.0.2.24:1935/live/example", key=pin, setup_url=link,
            process=SimpleNamespace(running=lambda: True), close=lambda: None)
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


if __name__ == "__main__":
    unittest.main()
