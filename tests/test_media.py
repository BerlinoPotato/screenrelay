"""Exercise the controller with two synthetic broadcasts and capture diagnostics privately."""
import hashlib
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".build"
HIDDEN = subprocess.CREATE_NO_WINDOW


def run_broadcasts(first="video"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(ROOT / "app"))
    from PySide6.QtMultimedia import QAudioBufferOutput, QMediaPlayer
    from PySide6.QtWidgets import QApplication
    from screenrelay import Interface, ReceiverWindow

    ffmpeg = next((BUILD / "tools-ffmpeg").rglob("ffmpeg.exe"))
    clip = BUILD / "received-sample.mp4"
    app = QApplication([])
    w = ReceiverWindow(BUILD / "mediamtx-1.23.0" / "mediamtx.exe",
                       lambda: [Interface("Test LAN", "127.0.0.1", 8)], lambda: None, port=0,
                       browser_opener=lambda _: False)

    def until(condition, timeout=12):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if condition():
                return
            time.sleep(.008)
        raise AssertionError(f"Timed out in phase {w.phase}")

    def publish(key, tracks=(), server_url=None):
        return subprocess.Popen(
            [ffmpeg, "-nostdin", "-loglevel", "error", "-re", "-stream_loop", "-1", "-i", clip,
             *tracks, "-c", "copy", "-f", "flv", (server_url or w.session.server_url) + "/" + key],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=HIDDEN)

    sender = None
    results = []
    opened = []
    w.show()
    try:
        with patch("secrets.randbelow", return_value=29):
            w.power.click()
            until(lambda: w.phase == "waiting")
            if first == "admission":
                old_path = urlsplit(w.session.server_url).path
                old_key = w.key_field.text()
                w.power.click()
                w.power.click()
                until(lambda: w.phase == "waiting")
                current = urlsplit(w.session.server_url)
                assert current.path != old_path and old_key == w.key_field.text() == "0029"
                stale_url = current._replace(path=old_path).geturl()
                for target, attempted_key in ((stale_url, old_key), (w.session.server_url, "0030")):
                    attempt = publish(attempted_key, server_url=target)
                    try:
                        until(lambda: attempt.poll() is not None, timeout=7)
                        assert attempt.returncode != 0 and w.session.probe() == 404
                    finally:
                        if attempt.poll() is None:
                            attempt.terminate()
                            attempt.wait(3)
        key = w.key_field.text()
        for kind in (first, "video"):
            audio_only = kind in ("audio-only", "decoder-errors")
            tracks = ["-vn"] if audio_only else []
            sender = publish(key, tracks)
            until(lambda: w.player is not None)
            if audio_only:
                if kind == "decoder-errors":
                    for _ in range(2):
                        until(lambda: w.player is not None)
                        w.player.errorOccurred.emit(QMediaPlayer.Error.FormatError, "Test codec error")
                until(lambda: w.phase == "unplayable")
                assert "stop" in w.note.text().lower() and "broadcast" in w.note.text().lower()
                settled = time.monotonic() + 1.5
                while time.monotonic() < settled:
                    app.processEvents()
                    assert w.phase == "unplayable" and w.player is None
                    time.sleep(.02)
            else:
                sound = QAudioBufferOutput(w.player)
                sounds = []
                audio_times = []
                video_times = []
                def observe_audio(buf):
                    if buf.isValid():
                        sounds.append(any(bytes(buf.constData())))
                        audio_times.append(time.monotonic())
                sound.audioBufferReceived.connect(observe_audio)
                w.player.setAudioBufferOutput(sound)
                pictures = []
                def observe(frame):
                    if frame.isValid():
                        image = frame.toImage()
                        pictures.append(hashlib.sha256(image.constBits()).digest())
                        video_times.append(time.monotonic())
                w.sink.videoFrameChanged.connect(observe)
                until(lambda: w.phase == "receiving" and len(set(pictures)) >= 15 and any(sounds))
                assert w.playback.isVisible() and w.playback.width() < w.playback.height()
                if kind == "admission":
                    incumbent = w.player
                    for target, attempted_key in ((stale_url, old_key), (w.session.server_url, "0030"),
                                                  (w.session.server_url, key)):
                        attempt = publish(attempted_key, server_url=target)
                        try:
                            until(lambda: attempt.poll() is not None, timeout=7)
                            assert attempt.returncode != 0
                        finally:
                            if attempt.poll() is None:
                                attempt.terminate()
                                attempt.wait(3)
                        pictures.clear()
                        sounds.clear()
                        until(lambda: len(set(pictures)) >= 8 and any(sounds), timeout=3)
                        assert w.phase == "receiving" and w.player is incumbent
                    for times in (audio_times, video_times):
                        assert max(b - a for a, b in zip(times, times[1:])) < 1.5
                else:
                    results.append(len(set(pictures)))
                if kind == "web-viewer":
                    incumbent = w.player
                    w.viewer.click()
                    assert w.player is incumbent and w.playback.isVisible()
                    w.browser_opener = lambda url: opened.append(url.toString()) or True
                    w.viewer.click()
                    assert opened and w.player is None and not w.playback.isVisible()
                    url = urlsplit(opened[-1])
                    assert url.hostname == "127.0.0.1" and url.path == "/" and url.fragment
                    origin = f"{url.scheme}://{url.netloc}"
                    web = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
                    join = Request(origin + "/join", method="POST",
                                   headers={"Origin": origin, "X-Screen-Relay-Invite": url.fragment})
                    with web.open(join, timeout=3) as response:
                        page = json.load(response)["page"]
                    assert re.fullmatch(r"/watch/[0-9]+/", page)
                    viewer = origin + page
                    with web.open(viewer + "state", timeout=3) as response:
                        assert json.load(response)["sharing"]
            sender.terminate()
            sender.wait(timeout=4)
            sender = None
            until(lambda: w.phase == "waiting" and not w.playback.isVisible() and w.player is None)
            assert w.key_field.text() == key
            if kind == "web-viewer":
                assert not w.pairing.isVisible()
                request = Request(viewer + "stop", method="POST",
                                  headers={"Origin": origin, "X-Screen-Relay": "stop"})
                with web.open(request, timeout=3) as response:
                    assert response.status == 204
                until(lambda: w.phase == "off")
                w.power.click()
                until(lambda: w.phase == "waiting")
                assert w.pairing.isVisible()
                key = w.session.key
        return results
    finally:
        if sender is not None and sender.poll() is None:
            sender.terminate()
            sender.wait(timeout=4)
        w.close()
        app.processEvents()


class MediaTests(unittest.TestCase):
    def check_broadcasts(self, first, expected_count):
        result = subprocess.run([sys.executable, __file__, "--broadcasts", first], capture_output=True,
                                timeout=50, creationflags=HIDDEN)
        # Failure messages are deliberately bounded to states rather than raw multimedia logs.
        if result.returncode:
            # The last line of a state timeout carries no media URL or stream key.
            timeout_detail = next((line for line in result.stderr.decode(errors="replace").splitlines()
                                   if line.startswith("AssertionError: Timed out in phase ")), "")
            self.fail(f"The quiet {first} worker failed. {timeout_detail}")
        frames = json.loads(result.stdout)
        self.assertEqual(len(frames), expected_count)
        self.assertTrue(all(count >= 15 for count in frames))
        self.assertFalse(b"rtsp://" in result.stderr, "The decoder printed a private playback URL")
        self.assertFalse(b"rtmp://" in result.stderr, "The decoder printed a private publish URL")

    def test_decodes_audio_video_twice_without_logging_private_urls(self):
        self.check_broadcasts("video", 2)

    def test_audio_only_sender_reports_missing_picture_then_reconnects(self):
        self.check_broadcasts("audio-only", 1)

    def test_repeated_decoder_errors_stop_retrying_then_reconnect(self):
        self.check_broadcasts("decoder-errors", 1)

    def test_rotated_and_wrong_keys_and_second_publisher_preserve_incumbent(self):
        self.check_broadcasts("admission", 1)

    def test_native_broadcast_moves_to_browser_and_restarts_after_viewer_stop(self):
        self.check_broadcasts("web-viewer", 2)


if __name__ == "__main__":
    if "--broadcasts" in sys.argv:
        print(json.dumps(run_broadcasts(sys.argv[-1])))
    else:
        unittest.main()
