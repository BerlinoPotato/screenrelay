"""Start a Windows child inside an anonymous kill-on-close job, atomically."""
import ctypes as c
from ctypes import wintypes as w
from contextlib import ExitStack
from pathlib import Path
import subprocess


class _Limits(c.Structure):
    _fields_ = [("processTime", c.c_int64), ("jobTime", c.c_int64), ("flags", w.DWORD),
                ("minWorkingSet", c.c_size_t), ("maxWorkingSet", c.c_size_t),
                ("processLimit", w.DWORD), ("affinity", c.c_size_t),
                ("priority", w.DWORD), ("scheduling", w.DWORD)]


class _ExtendedLimits(c.Structure):
    _fields_ = [("basic", _Limits), ("io", c.c_uint64 * 6),
                ("memory", c.c_size_t * 4)]


class _StartupInfo(c.Structure):
    _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR),
                ("title", w.LPWSTR), ("x", w.DWORD), ("y", w.DWORD), ("width", w.DWORD),
                ("height", w.DWORD), ("widthChars", w.DWORD), ("heightChars", w.DWORD),
                ("fill", w.DWORD), ("flags", w.DWORD), ("show", w.WORD),
                ("reservedLength", w.WORD), ("reservedData", c.c_void_p),
                ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE)]


class _StartupInfoEx(c.Structure):
    _fields_ = [("startup", _StartupInfo), ("attributes", c.c_void_p)]


class _ProcessInfo(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE),
                ("pid", w.DWORD), ("tid", w.DWORD)]


_kernel = c.WinDLL("kernel32", use_last_error=True)


def _function(name, result, *args):
    f = getattr(_kernel, name)
    f.argtypes = args
    f.restype = result
    return f


_create_job = _function("CreateJobObjectW", w.HANDLE, c.c_void_p, w.LPCWSTR)
_set_job = _function("SetInformationJobObject", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD)
_init_list = _function("InitializeProcThreadAttributeList", w.BOOL, c.c_void_p, w.DWORD,
                       w.DWORD, c.POINTER(c.c_size_t))
_set_attr = _function("UpdateProcThreadAttribute", w.BOOL, c.c_void_p, w.DWORD, c.c_size_t,
                      c.c_void_p, c.c_size_t, c.c_void_p, c.c_void_p)
_delete_list = _function("DeleteProcThreadAttributeList", None, c.c_void_p)
_create_process = _function("CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, c.c_void_p,
                            c.c_void_p, w.BOOL, w.DWORD, c.c_void_p, w.LPCWSTR,
                            c.POINTER(_StartupInfoEx), c.POINTER(_ProcessInfo))
_close = _function("CloseHandle", w.BOOL, w.HANDLE)
_wait = _function("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)


def _checked(result):
    if not result:
        raise c.WinError(c.get_last_error())
    return result


class OwnedProcess:
    def __init__(self, executable: Path, config: Path, env: dict[str, str]):
        self.pid = None
        self.handle = None
        self.job = None
        with ExitStack() as cleanup:
            job = _checked(_create_job(None, None))
            cleanup.callback(_close, job)
            limits = _ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            _checked(_set_job(job, 9, c.byref(limits), c.sizeof(limits)))
            length = c.c_size_t()
            _init_list(None, 1, 0, c.byref(length))
            attrs = c.create_string_buffer(length.value)
            with ExitStack() as scratch:
                _checked(_init_list(attrs, 1, 0, c.byref(length)))
                scratch.callback(_delete_list, attrs)
                job_handle = w.HANDLE(job)
                # PROC_THREAD_ATTRIBUTE_JOB_LIST assigns ownership before the first instruction.
                _checked(_set_attr(attrs, 0, 0x2000D, c.byref(job_handle), c.sizeof(job_handle), None, None))
                si = _StartupInfoEx()
                si.startup.cb = c.sizeof(si)
                si.attributes = c.addressof(attrs)
                pi = _ProcessInfo()
                command = c.create_unicode_buffer(subprocess.list2cmdline([str(executable), str(config)]))
                block = c.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in
                      sorted(env.items(), key=lambda item: item[0].upper())) + "\0")
                flags = subprocess.CREATE_NO_WINDOW | 0x80000 | 0x400  # extended startup, Unicode env
                _checked(_create_process(str(executable), command, None, None, False, flags,
                                         block, str(executable.parent), c.byref(si), c.byref(pi)))
                _close(pi.thread)
                self.handle, self.pid, self.job = pi.process, pi.pid, job
            cleanup.pop_all()

    def running(self):
        return self.handle is not None and _wait(self.handle, 0) == 258

    def close(self):
        if self.job is not None:
            _close(self.job)
            self.job = None
            _wait(self.handle, 3000)
            _close(self.handle)
            self.handle = None
