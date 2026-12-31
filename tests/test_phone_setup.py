"""Exercise session setup on loopback, using an isolated browser and memory-only copy."""
from contextlib import closing, redirect_stderr
from http.client import HTTPConnection
import io
from pathlib import Path
import socket
import sys
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from receiver import Interface, Session


def request(url, path=None, source="127.0.0.1"):
    parts = urlsplit(url)
    with closing(HTTPConnection(parts.hostname, parts.port, timeout=2,
                                source_address=(source, 0))) as connection:
        connection.request("GET", parts.path if path is None else path)
        response = connection.getresponse()
        return response.status, response.headers, response.read().decode("utf-8")


class PhoneSetupTests(unittest.TestCase):
    def session(self, port=0, **options):
        engine = ROOT / ".build" / "mediamtx-1.23.0" / "mediamtx.exe"
        session = Session(engine, Interface("Test", "127.0.0.1", 32), port, **options)
        self.addCleanup(session.close)
        return session

    def setup_link(self, session):
        self.assertTrue(getattr(session, "setup_url", None), "Expected a private phone setup link")
        return session.setup_url

    def test_new_destinations_and_independent_setup_links_when_pin_repeats(self):
        with patch("secrets.randbelow", return_value=27):
            first = self.session()
            self.assertTrue(first.key == "0027", "PIN must preserve both leading zeroes")
            old_route = urlsplit(first.server_url).path
            old_setup = urlsplit(self.setup_link(first))
            self.assertEqual(request(first.setup_url)[0], 200)
            first.close()
            second = self.session(setup_port=old_setup.port)
        self.assertTrue(second.key == "0027")
        route = urlsplit(second.server_url).path
        setup_url = self.setup_link(second)
        setup = urlsplit(setup_url)
        self.assertEqual(setup.scheme, "http")
        self.assertEqual(setup.hostname, "127.0.0.1")
        self.assertTrue(route != old_route and setup.path != old_setup.path)
        self.assertEqual(setup.port, old_setup.port)
        token = route.rsplit("/", 1)[-1]
        self.assertGreaterEqual(len(token), 20)
        self.assertGreaterEqual(len(setup.path.rsplit("/", 1)[-1]), 20)
        self.assertFalse(token in setup.path)
        self.assertEqual(request(old_setup.geturl())[0], 404)

    def test_only_the_exact_local_setup_link_serves_credentials_and_disables_caching(self):
        session = self.session()
        url = self.setup_link(session)
        status, headers, page = request(url)
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/html"))
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")
        self.assertTrue(session.server_url in page and session.key in page)
        captured = io.StringIO()
        with redirect_stderr(captured):
            for path in ("/", urlsplit(url).path + "?expired", urlsplit(session.server_url).path):
                status, _, body = request(url, path)
                self.assertEqual(status, 404)
                self.assertFalse(session.server_url in body or session.key in body)
            status, _, body = request(url, source="127.0.0.2")
            self.assertEqual(status, 403)
            self.assertFalse(session.server_url in body or session.key in body)
        self.assertFalse(captured.getvalue(), "Requests must stay out of stderr")
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.2", urlsplit(url).port), timeout=.3)

    def test_an_unfinished_request_cannot_block_stop_or_serve_a_stale_page(self):
        session = self.session()
        url = urlsplit(self.setup_link(session))
        with socket.create_connection(("127.0.0.1", url.port), timeout=2) as pending:
            pending.sendall(f"GET {url.path} HTTP/1.1\r\n".encode("ascii"))
            self.assertEqual(request(session.setup_url)[0], 200)
            started = time.monotonic()
            session.close()
            self.assertLess(time.monotonic() - started, 1.5)
            try:
                pending.sendall(b"Host: 127.0.0.1\r\n\r\n")
                self.assertFalse(pending.recv(1024), "Stopped helper served an in-flight request")
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                pass
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", url.port), timeout=.4)
        replacement = self.session(setup_port=url.port)
        self.assertEqual(request(self.setup_link(replacement))[0], 200)

    def test_occupied_setup_port_keeps_the_media_receiver_available(self):
        with socket.socket() as owner:
            owner.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            owner.bind(("127.0.0.1", 0))
            owner.listen()
            session = self.session(setup_port=owner.getsockname()[1])
            self.assertIsNone(session.setup_url)
            ready_by = time.monotonic() + 5
            while time.monotonic() < ready_by and session.probe() != 404:
                time.sleep(.03)
            self.assertEqual(session.probe(), 404)
            with socket.create_connection(owner.getsockname(), timeout=.5):
                pass

    def test_setup_cannot_claim_the_media_port_while_the_engine_starts(self):
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        session = self.session(port=port, setup_port=port)
        self.assertTrue(session.setup_url is None, "The media listener has priority")
        ready_by = time.monotonic() + 5
        while time.monotonic() < ready_by and session.probe() != 404:
            time.sleep(.03)
        self.assertEqual(session.probe(), 404)

    def test_phone_copy_and_manual_selection_fit_a_small_screen(self):
        from playwright.sync_api import sync_playwright

        with patch("secrets.randbelow", return_value=27):
            session = self.session()
        _, _, html = request(self.setup_link(session))
        with sync_playwright() as pw:
            edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
            browser = pw.chromium.launch(executable_path=edge, headless=True,
                                         args=["--disable-background-networking", "--mute-audio"])
            try:
                page = browser.new_page(viewport={"width": 320, "height": 700}, offline=True)
                page.set_content(html)
                page.evaluate("""() => {
                    window.copiedValue = '';
                    Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {
                        writeText: async value => {window.copiedValue = value;}
                    }});
                    document.execCommand = () => { throw new Error('System clipboard disabled'); };
                }""")
                steps = page.locator("ol li").all_text_contents()
                self.assertEqual(len(steps), 3)
                self.assertTrue("0027" in steps[1] and "Start Broadcast" in steps[2])
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                for label, expected in (("Server URL", session.server_url), ("Stream key", "0027")):
                    field = page.get_by_label(label, exact=True)
                    self.assertTrue(field.input_value() == expected)
                    button = page.get_by_role("button", name="Copy " + label[0].lower() + label[1:], exact=True)
                    button.focus()
                    button.press("Enter")
                    self.assertTrue(page.evaluate("window.copiedValue") == expected)
                page.evaluate("""() => {
                    Object.defineProperty(navigator, 'clipboard', {value: undefined});
                    document.execCommand = (command) => {
                        const field = document.activeElement;
                        if (command !== 'copy') return false;
                        window.copiedValue = field.value.slice(field.selectionStart, field.selectionEnd);
                        return true;
                    };
                }""")
                page.get_by_role("button", name="Copy server URL", exact=True).click()
                self.assertTrue(page.evaluate("window.copiedValue") == session.server_url)
                page.evaluate("document.execCommand = () => false")
                page.get_by_role("button", name="Copy server URL", exact=True).click()
                self.assertTrue(page.get_by_label("Server URL", exact=True).evaluate(
                    "el => el === document.activeElement && el.selectionStart === 0 && el.selectionEnd === el.value.length"))
                self.assertIn("Copy", page.get_by_role("status").inner_text())
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
