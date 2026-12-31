"""Open and close the real Windows launcher only on a new, non-input desktop."""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
def bind(dll, name, result, *types):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, types
    return fn
def need(value):
    if not value:
        raise c.WinError(c.get_last_error())
    return value

open_input = bind(user, "OpenInputDesktop", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
create_desktop = bind(user, "CreateDesktopW", w.HANDLE, w.LPCWSTR, w.LPCWSTR, c.c_void_p, w.DWORD, w.DWORD, c.c_void_p)
close_desktop = bind(user, "CloseDesktop", w.BOOL, w.HANDLE)
object_info = bind(user, "GetUserObjectInformationW", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD))
window_thread = bind(user, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
window_text = bind(user, "GetWindowTextW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
visible = bind(user, "IsWindowVisible", w.BOOL, w.HWND)
post = bind(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
visit_type = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
enumerate_windows = bind(user, "EnumDesktopWindows", w.BOOL, w.HANDLE, visit_type, w.LPARAM)
wait = bind(kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
exit_code = bind(kernel, "GetExitCodeProcess", w.BOOL, w.HANDLE, c.POINTER(w.DWORD))
terminate = bind(kernel, "TerminateProcess", w.BOOL, w.HANDLE, w.UINT)
close = bind(kernel, "CloseHandle", w.BOOL, w.HANDLE)

class Startup(c.Structure):
    _fields_ = [("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                ("position_size_and_flags", w.DWORD * 8), ("show", w.WORD), ("reserved_size", w.WORD),
                ("reserved_data", c.c_void_p), ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE)]
class Process(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]
create = bind(kernel, "CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, c.c_void_p, c.c_void_p, w.BOOL,
              w.DWORD, c.c_void_p, w.LPCWSTR, c.POINTER(Startup), c.POINTER(Process))

def name(handle):
    buf, size = c.create_unicode_buffer(260), w.DWORD()
    need(object_info(handle, 2, buf, c.sizeof(buf), c.byref(size)))
    return buf.value

def run(folder, render_script=None):
    exe = (folder / "Screen Relay.exe").resolve(strict=True)
    label = "ScreenRelayQA-" + uuid.uuid4().hex
    active = need(open_input(0, False, 0x41))
    desktop = None
    pi = Process()
    try:
        desktop = need(create_desktop(label, None, None, 0, 0x01ff & ~0x0100, None))
        assert name(active) != label and name(desktop) == label, "Cannot establish isolated desktop"
        si = Startup(size=c.sizeof(Startup), desktop=label)
        env = dict(os.environ)
        env.update(QT_QPA_PLATFORM="windows", PATH=str(Path(os.environ["SystemRoot"]) / "System32"))
        block = c.create_unicode_buffer("\0".join(k+"="+v for k,v in sorted(env.items())) + "\0")
        if render_script:
            runtime = exe.parent / "runtime/pythonw.exe"
            command = c.create_unicode_buffer(subprocess.list2cmdline([str(runtime), "-I", "-B", str(render_script.resolve())]))
            need(create(str(runtime), command, None, None, False, 0x400, block, str(exe.parent), c.byref(si), c.byref(pi)))
            assert wait(pi.process, 20000) == 0, "Isolated rendering timed out"
            code = w.DWORD()
            need(exit_code(pi.process, c.byref(code)))
            assert code.value == 0, "Isolated render script failed"
            print("PASS packaged Qt render on isolated native desktop")
            return
        need(create(str(exe), None, None, None, False, 0x400, block, str(exe.parent), c.byref(si), c.byref(pi)))
        found = []
        @visit_type
        def inspect(hwnd, _):
            pid, text = w.DWORD(), c.create_unicode_buffer(200)
            window_thread(hwnd, c.byref(pid))
            if pid.value == pi.pid and visible(hwnd):
                window_text(hwnd, text, len(text))
                # EnumDesktopWindows already confines these handles to the verified desktop.
                if text.value == "Screen Relay":
                    found.append(hwnd)
            return True
        end = time.monotonic() + 15
        while not found and time.monotonic() < end and wait(pi.process, 0) == 258:
            enumerate_windows(desktop, inspect, 0)
            time.sleep(.06)
        assert found, "Launcher did not display Screen Relay on its assigned isolated desktop"
        need(post(found[0], 0x10, 0, 0))  # WM_CLOSE to the verified window only
        assert wait(pi.process, 10000) == 0, "Launcher did not exit after closing its window"
        code = w.DWORD()
        need(exit_code(pi.process, c.byref(code)))
        assert code.value == 0, "Launcher exited with code " + str(code.value)
        print("PASS native launcher opened and closed on a verified non-input desktop")
    finally:
        if pi.process:
            if wait(pi.process, 0) == 258:
                terminate(pi.process, 1)
                wait(pi.process, 3000)
            close(pi.process)
            close(pi.thread)
        if desktop:
            close_desktop(desktop)
        close_desktop(active)

if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv)>2 else None)
