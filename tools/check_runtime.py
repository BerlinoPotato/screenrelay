"""Check a portable folder independently of Python and Qt on the build machine."""
from pathlib import Path
import os
import subprocess
import sys

folder = Path(sys.argv[1]).resolve()
assert (folder / "Screen Relay.exe").is_file(), "Windows launcher missing"
env = {key: os.environ[key] for key in ("SystemRoot", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE") if key in os.environ}
env.update(PATH=str(Path(env["SystemRoot"]) / "System32"), QT_QPA_PLATFORM="offscreen", QT_MEDIA_BACKEND="ffmpeg")
code = """
from pathlib import Path
import ctypes
import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QMediaPlayer, QAudioBufferOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
import screenrelay
root = Path(sys.executable).resolve().parent.parent
assert screenrelay.VERSION == '0.4.0', 'Packaged application version is stale'
for asset in ("viewer.yml", "viewer.html", "viewer.js", "web_viewer.py", "safari-viewer.html", "safari-bridge.html", "safari-viewer.js", "safari_pairing.py"):
    assert (root / "app" / asset).is_file(), f"Missing viewer asset {asset}"
for guide in ("Guide.html", "native-setup.html"):
    assert (root / guide).is_file(), f"Missing guide {guide}"
from qrcodegen import QrCode
assert QrCode.encode_text('sample setup address', QrCode.Ecc.MEDIUM).get_size() >= 21
import phone_setup
assert all(Path(p).is_relative_to(root) for p in sys.path), sys.path
app = QApplication([])
player = QMediaPlayer()
view = QVideoWidget()
player.setVideoOutput(view)
assert player.isAvailable()
assert app.platformName() == 'offscreen'
assert callable(screenrelay.main)
k=ctypes.WinDLL('kernel32',use_last_error=True)
k.GetModuleHandleW.argtypes=[ctypes.c_wchar_p]
k.GetModuleHandleW.restype=ctypes.c_void_p
k.GetModuleFileNameW.argtypes=[ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong]
for module in ('Qt6Core.dll','Qt6Gui.dll','Qt6Multimedia.dll','ffmpegmediaplugin.dll','avcodec-63.dll','qoffscreen.dll'):
    handle=k.GetModuleHandleW(module)
    buf=ctypes.create_unicode_buffer(32768)
    assert handle and k.GetModuleFileNameW(handle,buf,len(buf)), module
    assert Path(buf.value).resolve().is_relative_to(root.resolve()), module
print('PASS isolated Python imports, package-local loaded Qt and FFmpeg DLLs, platform and app entry')
"""
subprocess.run([folder / "runtime/python.exe", "-I", "-B", "-c", code], cwd=Path(env["TEMP"]), env=env, check=True)
engine = subprocess.check_output([folder / "engine/mediamtx.exe", "--version"], cwd=folder, env=env, text=True).strip()
assert engine == "v1.23.0", engine
print("PASS packaged MediaMTX", engine)
