"""Which Claude Code sessions run on this machine, and which are at work.

Claude Code keeps a small file per running process with its state. A process
that was killed leaves its file behind, so the process itself is checked.
"""

import json
import os
import sys

from . import paths


def _alive_windows(pid):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)  # query limited information
    if not handle:
        return ctypes.get_last_error() == 5  # access denied: it is there
    code = wintypes.DWORD()
    kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return code.value == 259  # still active


def alive(pid):
    """Whether a process runs. Never os.kill on Windows: it would end it."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            return _alive_windows(pid)
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except Exception:
        return False


def sessions(env=None):
    """The state files of all running sessions."""
    found = []
    for path in (paths.claude_dir(env) / "sessions").glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("sessionId"), str) \
                and alive(data.get("pid")):
            found.append(data)
    return found


def busy_sessions(env=None):
    return [s for s in sessions(env) if s.get("status") == "busy"]
