"""Assemble the approved x64 runtime from pinned, locally available dependencies."""
import argparse
import filecmp
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / ".build" / "portable-runtime"
VERSION = "0.4.2"
RELEASE = ROOT / "release" / f"Screen Relay {VERSION}"
PYTHON = Path(sys.base_prefix)
SITE = PYTHON / "Lib" / "site-packages"
PYSIDE = SITE / "PySide6"
ENGINE_HASH = "337b20b0c3c348dc96f7762734da7a71d1d37e4dfe4dcf291a88ffb467c193f7"
BASE_INDEX = ROOT / ".build" / "portable-files.json"
prepared = set()


def put(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.is_file() or not filecmp.cmp(source, dest, shallow=False):
        shutil.copy2(source, dest)
    if dest.is_relative_to(BASE):
        prepared.add(dest.relative_to(BASE).as_posix())


def copy_files(source, dest, patterns):
    for pattern in patterns:
        files = list(source.glob(pattern))
        if not files:
            raise FileNotFoundError(str(source / pattern))
        for file in files:
            if file.is_file():
                put(file, dest / file.relative_to(source))


def prepare():
    if sys.version_info[:3] != (3, 15, 2) or importlib.metadata.version("PySide6") != "6.12.1":
        raise RuntimeError("Build requires x64 CPython 3.15.2 and PySide6 6.12.1")
    runtime = BASE / "runtime"
    qt = runtime / "packages" / "PySide6"
    shiboken = runtime / "packages" / "shiboken6"
    notices = BASE / "Notices"
    copy_files(PYTHON, runtime, ["python.exe", "pythonw.exe", "python3.dll", "python315.dll", "vcruntime140*.dll"])
    copy_files(PYTHON / "DLLs", runtime / "DLLs", [
        "select.pyd", "unicodedata.pyd", "pyexpat.pyd", "_ctypes.pyd", "libffi*.dll", "zlib*.dll",
        "_socket.pyd", "_hashlib.pyd", "_ssl.pyd", "libcrypto*.dll", "libssl*.dll", "_bz2.pyd",
        "_lzma.pyd", "_queue.pyd", "_overlapped.pyd", "_asyncio.pyd", "_uuid.pyd", "_decimal.pyd",
        "_elementtree.pyd",
    ])
    lib = PYTHON / "Lib"
    exclude = {"site-packages", "test", "tests", "tkinter", "idlelib", "turtledemo", "ensurepip", "__pycache__"}
    with zipfile.ZipFile(runtime / "python315.zip", "w", zipfile.ZIP_STORED) as z:
        for folder, dirs, files in os.walk(lib):
            dirs[:] = sorted(d for d in dirs if d not in exclude)
            for name in sorted(files):
                f = Path(folder) / name
                if name.endswith(".py"):
                    z.write(f, f.relative_to(lib))
    (runtime / "python315._pth").write_text("python315.zip\n.\nDLLs\npackages\n../app\n", encoding="ascii")
    copy_files(SITE / "shiboken6", shiboken, ["*.py", "Shiboken.pyd", "shiboken6.abi3.dll"])
    modules = ["Core", "Gui", "Widgets", "Network", "Multimedia", "MultimediaWidgets", "OpenGL", "OpenGLWidgets"]
    copy_files(PYSIDE, qt, ["*.py", "pyside6.abi3.dll", "msvcp140*.dll", "concrt140.dll",
                           "avcodec-*.dll", "avformat-*.dll", "avutil-*.dll", "swresample-*.dll", "swscale-*.dll",
                           "plugins/multimedia/ffmpegmediaplugin.dll", "plugins/platforms/qwindows.dll",
                           "plugins/platforms/qoffscreen.dll", "plugins/styles/qmodernwindowsstyle.dll",
                           "support/**/*.py", "opengl32sw.dll"] +
                          ["Qt" + m + ".pyd" for m in modules] + ["Qt6" + m + ".dll" for m in modules])
    # These are loaded by both the bindings and platform plugins.
    copy_files(PYSIDE, runtime, ["msvcp140*.dll", "concrt140.dll"])
    engine_source = ROOT / ".build/mediamtx-1.23.0"
    engine = engine_source / "mediamtx.exe"
    if hashlib.sha256(engine.read_bytes()).hexdigest() != ENGINE_HASH:
        raise RuntimeError("The pinned MediaMTX Windows executable does not match its digest")
    put(engine, BASE / "engine/mediamtx.exe")
    put(engine_source / "LICENSE", notices / "MediaMTX-LICENSE.txt")
    put(PYTHON / "LICENSE.txt", notices / "Python-LICENSE.txt")
    copy_files(ROOT / ".build/legal", notices, ["LGPL-3.0-only.txt", "LGPL-2.1-or-later.txt", "GPL-3.0-only.txt"])
    for dist in ("PySide6-Essentials", "PySide6-Addons", "shiboken6"):
        package = importlib.metadata.distribution(dist)
        for f in package.files:
            name = str(f)
            if name.endswith("/METADATA") or "/licenses/" in name or ("/sboms/" in name and name.endswith(".spdx.json")):
                put(package.locate_file(f), notices / dist / Path(name.split("/", 1)[1]))
    put(ROOT / "tools/third-party.txt", notices / "Components.txt")
    copy_files(ROOT / "tools/notices", notices, ["Hls-js-LICENSE.txt", "Apache-2.0.txt"])
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([csc, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/r:System.Windows.Forms.dll",
                    "/out:" + str(BASE / "Screen Relay.exe"), "/win32manifest:" + str(ROOT / "tools/launcher.manifest"),
                    ROOT / "tools/Launcher.cs"], check=True)
    prepared.update(("runtime/python315.zip", "runtime/python315._pth", "Screen Relay.exe"))
    BASE_INDEX.write_text(json.dumps(sorted(prepared), indent=2), encoding="utf-8")
    print("Prepared portable runtime", flush=True)


def assemble(archive):
    if not (ROOT / "app/screenrelay.py").is_file():
        raise FileNotFoundError("Controller source is missing")
    contents = {}
    for relative in json.loads(BASE_INDEX.read_text(encoding="utf-8")):
        src = (BASE / relative).resolve()
        if not src.is_relative_to(BASE.resolve()):
            raise ValueError("Invalid runtime manifest path")
        contents[Path(relative)] = src
    app = ROOT / "app"
    for src in [*app.glob("*.py"), app / "receiver.yml", app / "viewer.yml", app / "viewer.html", app / "viewer.js",
                app / "safari-viewer.html", app / "safari-viewer.js", app / "safari-bridge.html"]:
        contents[Path("app") / src.name] = src
    for guide in ("Guide.html", "native-setup.html", "safari-setup.html"):
        contents[Path(guide)] = ROOT / "docs" / guide
    for relative, src in contents.items():
        put(src, RELEASE / relative)
    if archive:
        dest = RELEASE.parent / f"ScreenRelay-{VERSION}-windows-x64.zip"
        partial = dest.with_suffix(".tmp")
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for relative in sorted(contents):
                z.write(RELEASE / relative, Path(RELEASE.name) / relative)
        partial.replace(dest)
        print(dest, dest.stat().st_size, "bytes; SHA256", hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--assemble", action="store_true")
    parser.add_argument("--archive", action="store_true")
    args = parser.parse_args()
    if args.prepare or not args.assemble:
        prepare()
    if args.assemble or not args.prepare:
        assemble(args.archive)
