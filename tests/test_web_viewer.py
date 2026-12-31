"""Exercise native pairing and the Windows loopback viewer with real session processes."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(os.getenv("SCREENRELAY_TEST_BUILD", ROOT / ".build"))
sys.path.insert(0, str(ROOT / "app"))
from receiver import Interface, ReceiverError, Session


def request(url, method="GET", headers=None):
    parts = urlsplit(url)
    with closing(HTTPConnection(parts.hostname, parts.port, timeout=4)) as connection:
        connection.request(method, parts.path, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.headers, response.read()


class WebViewerTests(unittest.TestCase):
    def session(self, **kwargs):
        with patch("secrets.randbelow", return_value=27):
            session = Session(BUILD / "mediamtx-1.23.0" / "mediamtx.exe",
                              Interface("Test", "127.0.0.1", 32), 0, **kwargs)
        self.addCleanup(session.close)
        return session

    def open(self, session):
        self.assertTrue(callable(getattr(session, "open_web_viewer", None)),
                        "Session must support opening the browser viewer")
        return session.open_web_viewer()

    def test_setup_link_negotiates_native_pairing_without_changing_phone_page(self):
        session = self.session()
        status, headers, data = request(session.setup_url, headers={"Accept": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertEqual(json.loads(data), {"version": 1, "name": socket.gethostname(),
                         "serverURL": session.server_url, "streamKey": "0027"})
        status, headers, data = request(session.setup_url, headers={"Accept": "text/html,*/*;q=0.8"})
        self.assertEqual((status, headers.get_content_type()), (200, "text/html"))
        self.assertIn(b"pocketScreen", data)
        self.assertEqual(request(session.setup_url + "old", headers={"Accept":"application/json"})[0], 404)

    def test_viewer_readiness_controls_and_teardown(self):
        session = self.session()
        url = self.open(session)
        parts = urlsplit(url)
        self.assertEqual(parts.hostname, "127.0.0.1")
        status, headers, html = request(url)
        self.assertEqual(status, 200)
        self.assertTrue(b"Connect your device" not in html)
        self.assertTrue(session.setup_url.encode() not in html)
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertEqual(parts.path, "/", "A browser launch URL must contain no invitation credential")
        origin = "http://" + parts.netloc
        login = origin + "/join"
        self.assertEqual(request(login, "POST", {"Origin": origin})[0], 403)
        self.assertEqual(request(login, "POST", {"X-Screen-Relay-Invite": parts.fragment})[0], 403)
        def claim(invitation):
            return request(login, "POST", {"Origin": origin, "X-Screen-Relay-Invite": invitation})
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(claim, [parts.fragment, parts.fragment]))
        self.assertEqual(sorted(reply[0] for reply in replies), [200, 403],
                         "Only one concurrent request may spend an invitation")
        status, headers, data = next(reply for reply in replies if reply[0] == 200)
        self.assertEqual(status, 200)
        cookie = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        assets = urljoin(url, json.loads(data)["page"])
        for resource in ("", "qr.svg", "state", "media/index.m3u8"):
            self.assertEqual(request(assets + resource)[0], 403)
        self.assertIn(b"Connect your device", request(assets, headers=cookie)[2])
        self.assertEqual(request(assets + "hls.min.js", headers=cookie)[0], 200)
        self.assertEqual(request(assets + "qr.svg", headers=cookie)[1].get_content_type(), "image/svg+xml")
        self.assertEqual(request(assets + "stop", headers=cookie)[0], 405)
        self.assertEqual(request(url, headers={"Host": "example.invalid"})[0], 403)
        self.assertEqual(request(url, headers={"Origin": "https://example.invalid"})[0], 403)
        self.assertEqual(request(url, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(request(assets + "stop", "POST")[0], 403)
        self.assertFalse(session.viewer_stop_requested)
        self.assertEqual(request(assets + "stop", "POST", {**cookie, "Origin": origin,
                         "X-Screen-Relay": "stop"})[0], 204)
        self.assertTrue(session.viewer_stop_requested)
        session.close()
        with self.assertRaises(OSError):
            socket.create_connection((parts.hostname, parts.port), .5)
        with self.assertRaises(ReceiverError):
            session.open_web_viewer()

    def test_new_open_invalidates_previous_invitation_and_unused_invitation_expires(self):
        session = self.session()
        first = urlsplit(self.open(session))
        second = urlsplit(self.open(session))
        self.assertTrue(first.fragment != second.fragment)
        self.assertEqual(first.netloc, second.netloc)
        origin = "http://" + second.netloc
        def redeem(fragment):
            return request(origin + "/join", "POST", {"Origin": origin,
                           "X-Screen-Relay-Invite": fragment})[0]
        self.assertEqual(redeem(first.fragment), 403)
        with patch("web_viewer.time.monotonic", return_value=time.monotonic() + 121):
            self.assertEqual(redeem(second.fragment), 403)
        self.assertEqual(redeem(urlsplit(self.open(session)).fragment), 200)

    def test_viewer_failure_preserves_legacy_receiver(self):
        with socket.socket() as owner:
            owner.bind(("127.0.0.1", 0))
            owner.listen()
            session = self.session(setup_port=owner.getsockname()[1])
            self.assertIsNone(session.setup_url)
            with self.assertRaises(ReceiverError):
                self.open(session)
            deadline = time.monotonic() + 4
            while session.probe() != 404 and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertEqual(session.probe(), 404)

    def test_browser_recovers_from_a_failed_state_request_and_reports_controller_loss(self):
        from playwright.sync_api import sync_playwright

        session = self.session()
        url = self.open(session)
        edge = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
        with tempfile.TemporaryDirectory() as profile, sync_playwright() as playwright:
            browser = playwright.chromium.launch_persistent_context(profile, executable_path=str(edge),
                        headless=True, args=["--mute-audio", "--disable-background-networking"])
            try:
                page = browser.new_page()
                page.route("**/state", lambda route: route.abort(), times=1)
                page.goto(url)
                page.get_by_text("Reconnecting to the receiver", exact=True).wait_for(timeout=2000)
                self.assertTrue(page.get_by_role("button", name="Stop receiver").is_visible())
                page.get_by_text("Waiting for a broadcast", exact=True).wait_for(timeout=6000)
                self.assertTrue(page.get_by_text("Connect your device", exact=True).is_visible())
                page.reload()
                self.assertTrue(page.get_by_text("Connect your device", exact=True).is_visible())
                cdp = page.context.new_cdp_session(page)
                history = cdp.send("Page.getNavigationHistory")["entries"]
                self.assertTrue(all(not urlsplit(entry["url"]).fragment for entry in history))
                self.assertTrue(all(urlsplit(url).fragment not in entry["url"] for entry in history))
                self.assertRegex(urlsplit(page.url).path, r"^/watch/[0-9]+/$")
                pairing = session.setup_url
                cookie = next(c["value"] for c in browser.cookies() if c["name"] == "ScreenRelayView")
                parts = urlsplit(url)
                origin = "http://" + parts.netloc
                self.assertEqual(request(origin + "/join", "POST", {"Origin": origin,
                         "X-Screen-Relay-Invite": parts.fragment})[0], 403)
                session.close()
                page.get_by_text("Receiver offline", exact=True).wait_for(timeout=10000)
                self.assertFalse(page.get_by_text("Connect your device", exact=True).is_visible())
            finally:
                browser.close()
            with closing(sqlite3.connect(Path(profile) / "Default/History")) as db:
                urls = [row[0] for row in db.execute("SELECT url FROM urls")]
                self.assertTrue(urls)
                self.assertTrue(all(pairing not in saved and cookie not in saved for saved in urls))

    def test_edge_plays_both_orientations_and_returns_to_pairing(self):
        edge = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
        self.check_browser(edge)

    def test_chrome_plays_both_orientations_and_returns_to_pairing(self):
        chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
        if not chrome.is_file():
            self.skipTest("Google Chrome is not installed")
        self.check_browser(chrome)

    def check_browser(self, executable):
        from playwright.sync_api import sync_playwright

        session = self.session()
        url = self.open(session)
        ffmpeg = next((BUILD / "tools-ffmpeg").rglob("ffmpeg.exe"))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(executable), headless=True,
                         args=["--mute-audio", "--disable-background-networking"])
            try:
                page = browser.new_page(viewport={"width": 720, "height": 650})
                page.add_init_script("""Object.defineProperty(navigator, 'clipboard',
                    {value: {writeText: async text => {window.copied = text}}});""")
                page.goto(url)
                details = page.get_by_text("Using pocketScreen?", exact=True)
                details.wait_for()
                details.click()
                self.assertTrue(page.get_by_text("Apple Camera", exact=True).is_visible())
                page.get_by_text("Connect manually", exact=True).click()
                for label, expected in [("Copy key", "0027"), ("Copy link", session.setup_url)]:
                    page.get_by_role("button", name=label, exact=True).click()
                    self.assertTrue(page.evaluate("window.copied") == expected)
                page.close()
                page = browser.new_page()
                page.goto(self.open(session))
                publisher = subprocess.Popen([ffmpeg, "-nostdin", "-loglevel", "error", "-re",
                    "-stream_loop", "-1", "-i", BUILD / "received-sample.mp4", "-c", "copy",
                    "-f", "flv", session.server_url + "/" + session.key], stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                try:
                    page.wait_for_function("""() => {
                        const video = document.querySelector('video');
                        return video.videoHeight > video.videoWidth && video.getVideoPlaybackQuality().totalVideoFrames > 5
                            && video.webkitAudioDecodedByteCount > 0 && !video.paused;
                    }""", timeout=40000)
                    self.assertEqual(page.locator("video").evaluate(
                        "v => [v.muted, getComputedStyle(v).objectFit]"), [True, "contain"])
                    page.get_by_role("button", name="Enable sound").click()
                    self.assertFalse(page.locator("video").evaluate("v => v.muted"))
                    page.get_by_role("button", name="Mute").click()
                    self.assertTrue(page.locator("video").evaluate("v => v.muted"))
                    page.get_by_role("button", name="Full screen").click()
                    page.wait_for_function("!!document.fullscreenElement")
                    page.evaluate("document.exitFullscreen()")
                finally:
                    publisher.terminate()
                    publisher.wait(4)
                page.get_by_text("Connect your device", exact=True).wait_for(timeout=12000)
                landscape = subprocess.Popen([ffmpeg, "-nostdin", "-loglevel", "error", "-re",
                    "-stream_loop", "-1", "-i", BUILD / "received-sample.mp4", "-vf", "transpose=1",
                    "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-g", "15",
                    "-c:a", "copy", "-f", "flv", session.server_url + "/" + session.key],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                try:
                    page.wait_for_function("""() => {
                        const v = document.querySelector('video');
                        return v.videoWidth > v.videoHeight && v.videoHeight > 0 && !v.paused;
                    }""", timeout=24000)
                finally:
                    landscape.terminate()
                    landscape.wait(4)
                page.get_by_role("button", name="Stop receiver").click()
                page.get_by_text("Receiver stopped", exact=True).wait_for(timeout=4000)
                self.assertTrue(session.viewer_stop_requested)
            finally:
                browser.close()
