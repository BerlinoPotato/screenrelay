"""Screen Relay for Windows."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
from pathlib import Path
import socket
import sys
import time

import PySide6
from PySide6.QtCore import QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer, QPlaybackOptions, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QButtonGroup, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from qrcodegen import QrCode
from receiver import Interface, ReceiverError, Session, discover_interfaces

VERSION = "0.4.1"
PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def app_icon():
    canvas = QPixmap(64, 64)
    canvas.fill(Qt.GlobalColor.transparent)
    paint = QPainter(canvas)
    paint.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint.setPen(QPen(QColor("#416779"), 3))
    paint.setBrush(QColor("#e7efef"))
    paint.drawRoundedRect(4, 24, 38, 28, 4, 4)
    paint.setBrush(QColor("#f9fcfc"))
    paint.drawRoundedRect(21, 12, 38, 28, 4, 4)
    paint.end()
    return QIcon(canvas)


class PlaybackWindow(QWidget):
    closed = Signal()

    def __init__(self, owner):
        super().__init__(None)
        self.owner = owner
        self.setObjectName("playback")
        self.setWindowTitle("Playback")
        self.setAccessibleName("Broadcast picture")
        self.setWindowIcon(owner.windowIcon())
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.frame = QVideoFrame()
        self.fit_signature = None
        self.paint_options = QVideoFrame.PaintOptions()
        self.paint_options.aspectRatioMode = Qt.AspectRatioMode.KeepAspectRatio
        self.paint_options.backgroundColor = QColor("#101c22")

    def present(self, frame):
        if not frame.isValid():
            return
        self.frame = QVideoFrame(frame)
        fmt = frame.surfaceFormat()
        size = fmt.viewport().size()
        if not size.isValid():
            size = frame.size()
        if (fmt.rotation().value + frame.rotation().value) % 180 == 90:
            size.transpose()
        if size.isEmpty():
            return
        first = not self.isVisible()
        screen = self.owner.screen() if first else self.screen()
        area = screen.availableGeometry()
        signature = (size, area)
        if first or self.fit_signature != signature:
            self.fit_signature = signature
            if first:
                self.winId()
                self.windowHandle().setScreen(screen)
            borders = self.windowHandle().frameMargins()
            available = QSize(max(1, area.width() - borders.left() - borders.right()),
                              max(1, area.height() - borders.top() - borders.bottom()))
            bound = QSize(max(1, int(available.width() * .91)), max(1, int(available.height() * .90)))
            client = size.scaled(bound, Qt.AspectRatioMode.KeepAspectRatio)
            anchor = area.center() if first else self.frameGeometry().center()
            if self.isMaximized():
                self.showNormal()
            self.resize(client)
            outer = QSize(client.width() + borders.left() + borders.right(),
                          client.height() + borders.top() + borders.bottom())
            x = max(area.left(), min(anchor.x() - outer.width() // 2, area.right() - outer.width() + 1))
            y = max(area.top(), min(anchor.y() - outer.height() // 2, area.bottom() - outer.height() + 1))
            self.move(x, y)
        if first:
            self.show()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.frame.isValid():
            self.frame.paint(painter, QRectF(self.rect()), self.paint_options)
        else:
            painter.fillRect(self.rect(), self.paint_options.backgroundColor)
        painter.end()

    def clear(self):
        self.hide()
        self.frame = QVideoFrame()
        self.fit_signature = None

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)


class PairingPanel(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAccessibleName("Connection instructions")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumHeight(70)
        body = QWidget()
        self.row = QBoxLayout(QBoxLayout.Direction.LeftToRight, body)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(12)
        self.qr = QLabel()
        self.qr.setObjectName("setupQr")
        self.qr.setAccessibleName("Scan the connection code with Camera")
        self.row.addWidget(self.qr, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.steps = QLabel()
        self.steps.setObjectName("setupSteps")
        self.steps.setWordWrap(True)
        font = self.steps.font()
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() + 1)
            self.steps.setFont(font)
        self.steps.setTextFormat(Qt.TextFormat.RichText)
        self.steps.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.steps.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.row.addWidget(self.steps, 1)
        self.setWidget(body)
        self.viewport().setAutoFillBackground(False)
        body.setAutoFillBackground(False)

    def set_session(self, session):
        if session.setup_url:
            code = QrCode.encode_text(session.setup_url, QrCode.Ecc.MEDIUM)
            modules = code.get_size()
            # Four white modules on every side; never interpolate a module edge.
            cell = max(1, 185 // (modules + 8))
            side = (modules + 8) * cell
            pixmap = QPixmap(side, side)
            pixmap.fill(Qt.GlobalColor.white)
            painter = QPainter(pixmap)
            for y in range(modules):
                for x in range(modules):
                    if code.get_module(x, y):
                        painter.fillRect((x + 4) * cell, (y + 4) * cell, cell, cell, Qt.GlobalColor.black)
            painter.end()
            self.qr.setPixmap(pixmap)
            self.qr.setFixedSize(pixmap.size())
            first = "On the same Wi-Fi as the laptop, scan this code with <b>Camera</b>."
            second = "Open the link. Tap <b>Copy</b> beside <b>Server URL</b>."
            enter_details = "Paste the URL and enter"
        else:
            first = "QR setup is unavailable. Connect your iPhone or iPad to the same Wi-Fi as the laptop."
            second = "Copy the <b>Server URL</b> above to transfer it to your device, or enter it by hand."
            enter_details = "Enter the URL and use"
        self.qr.setVisible(bool(session.setup_url))
        steps = (first, second,
                 f"In <b>pocketScreen</b>, choose <b>RTMP</b>. {enter_details} "
                 f"<b>{session.key}</b> as the stream key.",
                 "Choose <b>App audio</b>. Start sharing, then tap <b>Start Broadcast</b>.")
        paragraphs = "".join(f'<p style="margin:0 0 6px 16px;text-indent:-16px">{idx}. {step}</p>'
                             for idx, step in enumerate(steps, 1))
        self.steps.setText('<p style="margin:0 0 8px"><b>On your iPhone or iPad</b></p>' + paragraphs)
        self.verticalScrollBar().setValue(0)

    def clear(self):
        self.qr.clear()
        self.steps.clear()

    def preferred_height(self, width):
        direction = QBoxLayout.Direction.TopToBottom if width < 350 else QBoxLayout.Direction.LeftToRight
        self.row.setDirection(direction)
        return self.row.heightForWidth(width)

    def resizeEvent(self, event):
        # Measure at full width. An existing scrollbar can wrap the final line
        # and otherwise keep itself visible even after the panel has enough room.
        if self.preferred_height(self.width()) <= self.height():
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        else:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        super().resizeEvent(event)


class ReceiverWindow(QWidget):
    def __init__(self, engine_path=None, interface_provider=discover_interfaces,
                 audio_output_factory=QAudioOutput, port=1935, guide_path=None, copy_to_clipboard=None,
                 browser_opener=None):
        super().__init__()
        self.engine_path = Path(engine_path or PACKAGE_ROOT / "engine" / "mediamtx.exe")
        self.guide_path = Path(guide_path or PACKAGE_ROOT / "Guide.html")
        self.interface_provider = interface_provider
        self.audio_output_factory = audio_output_factory
        self.copy_to_clipboard = copy_to_clipboard or (lambda text: QApplication.clipboard().setText(text))
        self.browser_opener = browser_opener or QDesktopServices.openUrl
        self.port = port
        self.phase = "off"
        self.viewer_requested = self.viewer_active = False
        self.session = None
        self.player = self.sink = self.audio_output = self.media_devices = None
        self.workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="receiver")
        self.network_future = self.probe_future = None
        self.selected = None
        self.choices = []
        self.next_probe = self.next_scan = self.retry_player = 0
        self.started = self.last_probe_ok = 0
        self.disposed = False
        self.setWindowTitle("Screen Relay")
        self.setWindowIcon(app_icon())
        self.setObjectName("receiver")
        self._build_ui()
        self.playback = PlaybackWindow(self)
        self.playback.closed.connect(self.stop)
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self._tick)
        self._render("off", "Start on your private Wi-Fi.")
        QApplication.instance().aboutToQuit.connect(self.shutdown)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 19, 22, 13)
        layout.setSpacing(12)
        row = QHBoxLayout()
        labels = QVBoxLayout()
        labels.setSpacing(3)
        self.host = QLabel(socket.gethostname())
        self.host.setTextFormat(Qt.TextFormat.PlainText)
        font = self.host.font()
        font.setPointSizeF(max(15, font.pointSizeF() + 5))
        font.setWeight(QFont.Weight.DemiBold)
        self.host.setFont(font)
        labels.addWidget(self.host)
        state = QHBoxLayout()
        state.setSpacing(6)
        self.dot = QLabel("●")
        self.dot.setAccessibleName("")
        self.status = QLabel()
        self.status.setObjectName("status")
        state.addWidget(self.dot)
        state.addWidget(self.status, 1)
        labels.addLayout(state)
        row.addLayout(labels, 1)
        self.power = QPushButton()
        self.power.setObjectName("power")
        self.power.setMinimumHeight(34)
        self.power.clicked.connect(self._toggle)
        row.addWidget(self.power)
        layout.addLayout(row)
        self.note = QLabel()
        self.note.setObjectName("note")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.networks = QGroupBox("Private networks")
        self.network_layout = QVBoxLayout(self.networks)
        self.network_group = QButtonGroup(self)
        self.network_group.idClicked.connect(self._choose)
        layout.addWidget(self.networks)
        self.fields = QWidget()
        form = QFormLayout(self.fields)
        form.setContentsMargins(0, 1, 0, 2)
        form.setVerticalSpacing(7)
        for caption, name in (("Server URL", "url_field"), ("Stream key", "key_field")):
            field = QLineEdit()
            field.setReadOnly(True)
            field.setAccessibleName(caption)
            field.setObjectName(name)
            field.setFont(QFont("Consolas", 10))
            setattr(self, name, field)
            line = QHBoxLayout()
            line.setSpacing(6)
            line.addWidget(field)
            copy = QPushButton("Copy")
            copy.setAccessibleName("Copy " + caption.lower())
            copy.setMinimumHeight(26)
            copy.setFixedWidth(max(53, copy.fontMetrics().horizontalAdvance("Copy") + 18))
            copy.clicked.connect(lambda checked=False, f=field, c=caption: self._copy_field(f, c))
            line.addWidget(copy)
            form.addRow(caption, line)
        self.key_field.setFont(QFont("Consolas", 13))
        layout.addWidget(self.fields)
        self.pairing = PairingPanel()
        layout.addWidget(self.pairing, 1)
        foot = QHBoxLayout()
        self.viewer = QPushButton("Open web viewer")
        self.viewer.clicked.connect(self._open_viewer)
        foot.addWidget(self.viewer)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setObjectName("copyFeedback")
        foot.addWidget(self.feedback)
        foot.addStretch()
        self.guide = QPushButton("Setup guide")
        self.guide.setFlat(True)
        self.guide.setObjectName("guide")
        self.guide.clicked.connect(self._open_guide)
        foot.addWidget(self.guide)
        layout.addLayout(foot)
        self.setMinimumWidth(320)
        self.resize(440, self.sizeHint().height())
        prefs = QApplication.styleHints()
        prefs.accessibility().contrastPreferenceChanged.connect(self._style)
        prefs.colorSchemeChanged.connect(self._style)
        self._style()

    def _style(self, *_):
        prefs = QApplication.styleHints()
        if (prefs.accessibility().contrastPreference() == Qt.ContrastPreference.HighContrast
                or prefs.colorScheme() == Qt.ColorScheme.Dark):
            self.setStyleSheet("")
            return
        self.setStyleSheet("""
            QWidget#receiver { background: #fbfcfc; color: #253840; }
            QPushButton#power { color: white; background: #295465; border: 1px solid #295465;
                                border-radius: 5px; padding: 5px 15px; }
            QPushButton#power:hover { background: #214858; }
            QPushButton#power:pressed { background: #193a47; }
            QPushButton#power:focus { border: 1px solid #96cad7; }
            QPushButton#power:disabled { background: #687e88; }
            QLineEdit { background: #f2f6f6; color: #213e49; border: 1px solid #bdcdcf;
                        border-radius: 4px; padding: 4px 7px; }
            QLineEdit:focus { border: 1px solid #497381; }
            QLabel#note, QLabel#status { color: #4b616b; }
            QPushButton#guide { color: #365d6c; padding: 3px; }
        """)

    def _open_guide(self):
        path = self.guide_path
        if self.viewer_active:
            path = next((candidate for candidate in (path.with_name("safari-setup.html"),
                         path.with_name("native-setup.html")) if candidate.is_file()), path)
        dest = QUrl.fromLocalFile(str(path.resolve()))
        if path == self.guide_path:
            dest.setFragment("guide")
        if not path.is_file() or not self.browser_opener(dest):
            self.note.setText(f"Open {path.name} from the extracted Screen Relay folder.")
            self.note.show()

    def _open_viewer(self):
        if self.phase in ("off", "choice"):
            self.viewer_requested = True
            self._toggle()
            return
        self.viewer_requested = False
        try:
            url = self.session.open_web_viewer()
            launch_url = QUrl(url)
            if launch_url.path() == "/" and launch_url.hasFragment():
                launch_url.setPath("/safari")
            if not self.browser_opener(launch_url):
                raise ReceiverError("Windows could not open the default browser. Check your default browser and retry.")
        except ReceiverError as exc:
            self._render(self.phase, str(exc))
            return
        self.viewer_active = True
        self._release_player()
        self.first_frame_deadline = self.decode_attempts = 0
        self._render("waiting" if self.phase == "waiting" else "receiving")

    def _copy_field(self, field, caption):
        if self.session is not None and field.text() and self.fields.isVisible():
            self.copy_to_clipboard(field.text())
            self.feedback.setText(f"{caption} copied.")

    def _render(self, phase, detail=""):
        self.phase = phase
        labels = {"off": "Off", "checking": "Checking private networks", "choice": "Choose a network",
                  "starting": "Starting receiver", "waiting": "Waiting for a broadcast",
                  "opening": "Opening broadcast", "receiving": "Receiving",
                  "unplayable": "Playback unavailable"}
        self.status.setText(labels[phase])
        self.power.setText("Start receiver" if phase in ("off", "choice") else "Stop receiver")
        self.power.setEnabled(phase != "choice" or self.selected is not None)
        self.viewer.setEnabled(phase not in ("checking", "starting") and self.power.isEnabled())
        show_pairing = phase == "waiting" and not self.viewer_active
        self.fields.setVisible(phase in ("waiting", "opening") and not self.viewer_active)
        self.pairing.setVisible(show_pairing)
        self.feedback.clear()
        self.networks.setVisible(phase == "choice")
        if not detail and phase == "waiting" and self.viewer_active:
            detail = "Pair your device in the web viewer."
        self.note.setText(detail)
        self.note.setVisible(bool(detail))
        palette = self.dot.palette()
        palette.setColor(QPalette.ColorRole.WindowText, self.palette().highlight().color()
                         if phase not in ("off", "choice") else self.palette().mid().color())
        self.dot.setPalette(palette)
        self.layout().activate()
        height = self.minimumSizeHint().height()
        if show_pairing:
            margins = self.layout().contentsMargins()
            width = self.width() - margins.left() - margins.right()
            height += max(0, self.pairing.preferred_height(width) - self.pairing.minimumHeight())
        screen = self.screen().availableGeometry()
        frame_extra = self.frameGeometry().height() - self.height()
        self.resize(self.width(), min(height, screen.height() - frame_extra))
        if self.isVisible() and self.frameGeometry().bottom() > screen.bottom():
            self.move(self.x(), max(screen.top(), screen.bottom() - self.frameGeometry().height() + 1))

    def _toggle(self):
        if self.phase not in ("off", "choice"):
            self.stop()
            return
        if self.phase == "off":
            self.selected = None
        self.network_future = self.workers.submit(self.interface_provider)
        self._render("checking")
        self.timer.start()

    def _offer(self, interfaces):
        for button in self.network_group.buttons():
            self.network_group.removeButton(button)
            self.network_layout.removeWidget(button)
            button.setParent(None)
            button.deleteLater()
        self.choices = list(interfaces)
        self.selected = None
        for index, interface in enumerate(self.choices):
            choice = QRadioButton(f"{interface.name} ({interface.address})", self.networks)
            self.network_group.addButton(choice, index)
            self.network_layout.addWidget(choice)
        self._render("choice")
        self.timer.stop()

    def _choose(self, index):
        self.selected = self.choices[index]
        self.power.setEnabled(True)
        self.viewer.setEnabled(True)

    def _networks_ready(self, interfaces):
        if self.session is not None:
            if self.session.interface not in interfaces:
                self.stop("The private network changed. Check Wi-Fi, then start the receiver again.")
            return
        if not interfaces:
            self.stop("Connect to your trusted Wi-Fi or Ethernet and set its Windows network profile to Private, then retry.")
        elif self.selected is not None and self.selected in interfaces:
            self._launch(self.selected)
        elif len(interfaces) == 1 and self.selected is None:
            self._launch(interfaces[0])
        else:
            self._offer(interfaces)

    def _launch(self, interface):
        try:
            self.session = Session(self.engine_path, interface, self.port)
        except ReceiverError as exc:
            self.stop(str(exc))
            return
        self.started = self.last_probe_ok = time.monotonic()
        self.next_scan = self.started + 3
        self.next_probe = self.retry_player = 0
        self.first_frame_deadline = self.decode_attempts = 0
        self._render("starting")

    def _tick(self):
        now = time.monotonic()
        if self.network_future is not None and self.network_future.done():
            future, self.network_future = self.network_future, None
            try:
                self._networks_ready(future.result())
            except ReceiverError as exc:
                self.stop(str(exc))
            except Exception:
                self.stop("Windows could not confirm a private network. Check Network settings, then retry.")
        s = self.session
        if s is None:
            return
        if s.viewer_stop_requested:
            self.stop()
            return
        if not s.process.running():
            self.stop("The receiver closed unexpectedly. Check the port and extracted files, then retry.")
            return
        if self.phase == "opening" and self.first_frame_deadline and now >= self.first_frame_deadline:
            self._unplayable()
        if now >= self.next_scan and self.network_future is None:
            self.next_scan = now + 3
            self.network_future = self.workers.submit(self.interface_provider)
        if self.probe_future is not None and self.probe_future.done():
            status = self.probe_future.result()
            self.probe_future = None
            if status in (200, 404):
                self.last_probe_ok = now
                if self.phase == "starting":
                    self.url_field.setText(s.server_url)
                    self.url_field.setCursorPosition(0)
                    self.key_field.setText(s.key)
                    self.pairing.set_session(s)
                    self._render("waiting")
                    if self.viewer_requested:
                        self._open_viewer()
                if status == 404 and not (self.viewer_active and getattr(s, "safari_receiving", False)):
                    self.first_frame_deadline = self.decode_attempts = 0
                    if self.player is not None:
                        self._release_player()
                    if self.phase != "waiting":
                        self._render("waiting")
                elif self.viewer_active:
                    if self.phase != "receiving":
                        self._render("receiving")
                elif self.phase != "unplayable" and self.player is None and now >= self.retry_player:
                    self._open_player()
                    if self.session is not s:
                        return
            elif status is not None or now - self.last_probe_ok > 7:
                self.stop("Local playback is unavailable. Check the receiver files and start again.")
                return
        if self.probe_future is None and now >= self.next_probe:
            self.next_probe = now + .45
            self.probe_future = self.workers.submit(s.probe)

    def _open_player(self):
        self.decode_attempts += 1
        if not self.first_frame_deadline:
            self.first_frame_deadline = time.monotonic() + 8
        self._render("opening")
        player = self.player = QMediaPlayer(self)
        # FFmpeg's native av_dump_format prints the whole input URL to stderr.
        # Configure the exact library shipped with this Qt backend before assigning a source.
        try:
            avutil = ctypes.CDLL(str(Path(PySide6.__file__).with_name("avutil-61.dll")))
            avutil.av_log_set_level.argtypes = [ctypes.c_int]
            avutil.av_log_set_level.restype = None
            avutil.av_log_set_level(-8)  # AV_LOG_QUIET
        except (OSError, AttributeError):
            self.stop("Playback files are missing. Extract the complete Screen Relay folder and retry.")
            return
        options = QPlaybackOptions()
        options.setPlaybackIntent(QPlaybackOptions.PlaybackIntent.LowLatencyStreaming)
        options.setProbeSize(40960)
        player.setPlaybackOptions(options)
        self.sink = QVideoSink(player)
        self.sink.videoFrameChanged.connect(lambda frame: self._frame(player, frame))
        player.setVideoSink(self.sink)
        self.audio_output = self.audio_output_factory()
        if self.audio_output is not None:
            self.audio_output.setParent(player)
            player.setAudioOutput(self.audio_output)
            self.media_devices = QMediaDevices(player)
            self.media_devices.audioOutputsChanged.connect(self._refresh_speaker)
        player.errorOccurred.connect(lambda *_: self._player_ended(player))
        player.mediaStatusChanged.connect(lambda state: self._media_status(player, state))
        player.setSource(QUrl(self.session.playback_url))
        player.play()

    def _refresh_speaker(self):
        if self.audio_output is not None:
            self.audio_output.setDevice(QMediaDevices.defaultAudioOutput())

    def _frame(self, player, frame):
        if player is self.player and frame.isValid():
            self.playback.present(frame)
            if self.phase != "receiving":
                self.first_frame_deadline = self.decode_attempts = 0
                self._render("receiving")

    def _media_status(self, player, state):
        if state in (QMediaPlayer.MediaStatus.EndOfMedia, QMediaPlayer.MediaStatus.InvalidMedia):
            self._player_ended(player)

    def _player_ended(self, player):
        if self.player is player:
            if self.decode_attempts >= 2:
                self._unplayable()
            else:
                self._release_player()
                self.retry_player = time.monotonic() + .75
                self._render("opening")

    def _unplayable(self):
        self._release_player()
        self._render("unplayable", "The sender is connected, but no playable picture arrived. "
                     "Stop the broadcast. When the laptop is waiting, start it again in pocketScreen.")

    def _release_player(self):
        player, self.player = self.player, None
        if player is not None:
            player.stop()
            player.setVideoSink(None)
            player.setAudioOutput(None)
            player.deleteLater()
        self.sink = self.audio_output = self.media_devices = None
        self.playback.clear()

    def stop(self, detail="Start on your private Wi-Fi."):
        self.timer.stop()
        for future in (self.network_future, self.probe_future):
            if future is not None:
                future.cancel()
        self.network_future = self.probe_future = None
        session, self.session = self.session, None
        if session is not None:
            session.close()
        self._release_player()
        self.viewer_requested = self.viewer_active = False
        self.selected = None
        self.url_field.clear()
        self.key_field.clear()
        self.pairing.clear()
        self._render("off", detail)

    def shutdown(self):
        if not self.disposed:
            self.stop()
            self.workers.shutdown(wait=False, cancel_futures=True)
            self.disposed = True

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Screen Relay")
    app.setApplicationVersion(VERSION)
    window = ReceiverWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
