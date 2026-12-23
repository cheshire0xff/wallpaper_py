"""
The processes on a test's virtual desktop, to end what is left of them
(tests/virtual_app.py): also those the app started itself, detached, and one
that has only just begun and shows nowhere else yet.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
from pathlib import Path

from wallpaper_py.core import paths

if sys.platform == "win32":
    # Windows shows nobody a process's environment, and its parent may be gone.
    # But a job object holds a process and all that it starts, directly or not.
    import ctypes
    from ctypes import wintypes
    from functools import cache

    BASIC_PROCESS_ID_LIST = 3

    class _ProcessIds(ctypes.Structure):
        """JOBOBJECT_BASIC_PROCESS_ID_LIST."""

        _fields_ = [
            ("assigned", wintypes.DWORD),
            ("listed", wintypes.DWORD),
            ("ids", ctypes.c_size_t * 1000),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.GetCurrentProcess.argtypes = []
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    _kernel32.QueryInformationJobObject.restype = wintypes.BOOL

    @cache
    def _job() -> int:
        """A job object, which this process joins for good."""
        job = _kernel32.CreateJobObjectW(None, None)
        if not _kernel32.AssignProcessToJobObject(job, _kernel32.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
        return int(job)

    def processes_on(folder: Path) -> set[int]:
        """Everything started from this process since the first call."""
        del folder  # there is one virtual desktop at a time
        found = _ProcessIds()
        if not _kernel32.QueryInformationJobObject(
            _job(),
            BASIC_PROCESS_ID_LIST,
            ctypes.byref(found),
            ctypes.sizeof(found),
            None,
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return set(found.ids[: found.listed]) - {os.getpid()}

    def interrupt(process: int) -> None:
        """Ends it: Windows can't send a Ctrl+C to one without our console."""
        os.kill(process, signal.SIGTERM)

    def kill(process: int) -> None:
        os.kill(process, signal.SIGTERM)

else:

    def processes_on(folder: Path) -> set[int]:
        """Those with `folder` in their environment."""
        mark = f"{paths.VIRTUAL_VARIABLE}={folder}".encode()
        found = set()
        for environment in Path("/proc").glob("[0-9]*/environ"):
            with contextlib.suppress(OSError):  # just ended, or another user's
                if mark in environment.read_bytes().split(b"\0"):
                    found.add(int(environment.parent.name))
        return found

    def interrupt(process: int) -> None:
        """A Ctrl+C."""
        os.kill(process, signal.SIGINT)

    def kill(process: int) -> None:
        os.kill(process, signal.SIGKILL)  # pylint: disable=no-member
