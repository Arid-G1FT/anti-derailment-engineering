"""Open the local, packaged owner window. No recorded answer is accepted."""
import ctypes
from hashlib import sha256
from pathlib import Path
import stat
import sys


# Only the dedicated Windows build binds a module. Source installs fail closed.
_MODULE = "unbuilt-owner-review"


def _entry():
    if sys.platform != "win32" or len(_MODULE) != 64:
        return None
    try:
        path = Path(__file__).absolute().with_name("owner-review.node")
        if str(path).startswith("\\\\") or path.resolve(strict=True) != path:
            return None
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= 2_000_000
                or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return None
        with path.open("rb") as stream:
            if sha256(stream.read(2_000_001)).hexdigest() != _MODULE:
                return None
            module = ctypes.CDLL(str(path), winmode=0x800)  # System32 dependencies only.
            review = module.ade_review_connected
            review.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.c_wchar_p, ctypes.c_size_t,
                               ctypes.c_void_p, ctypes.c_ulonglong, ctypes.c_void_p, ctypes.c_void_p]
            review.restype = ctypes.c_int
            return review
    except (AttributeError, OSError, ValueError, RuntimeError, ctypes.ArgumentError):
        return None


def available():
    return _entry() is not None


def request_review(display, prompt, *, cancelled=None, until=None, process=None, pipe=None):
    if (not all(type(x) is int and 0 < x < 2**64 for x in (cancelled, until, process, pipe))
            or not all(type(s) is str for s in (display, prompt))):
        return False
    try:
        length, count = (len(s.encode("utf-16-le")) // 2 for s in (display, prompt))
        if not (0 < length <= 3200 and 0 < count <= 200):
            return False
        review = _entry()
        return review is not None and review(display, length, prompt, count, cancelled, until, process, pipe) == 1
    except (OSError, ValueError, RuntimeError, ctypes.ArgumentError):
        return False
