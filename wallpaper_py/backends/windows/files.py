"""
Show a file in File Explorer, selected: the shell's
SHOpenFolderAndSelectItems, through ctypes.
"""

import sys

assert sys.platform == "win32"  # pylint: disable=wrong-import-position

# pylint: disable=wrong-import-position,wrong-import-order
import ctypes
from ctypes import wintypes
from pathlib import Path

from wallpaper_py.core.model import WallpaperError

COINIT_APARTMENTTHREADED = 0x2

_ole32 = ctypes.WinDLL("ole32")
_ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_ole32.CoInitializeEx.restype = ctypes.c_long  # an HRESULT, checked here
_ole32.CoUninitialize.argtypes = []
_ole32.CoUninitialize.restype = None

_shell32 = ctypes.WinDLL("shell32")
_shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
_shell32.ILCreateFromPathW.restype = ctypes.c_void_p
_shell32.ILFree.argtypes = [ctypes.c_void_p]
_shell32.ILFree.restype = None
_shell32.SHOpenFolderAndSelectItems.argtypes = [
    ctypes.c_void_p,
    wintypes.UINT,
    ctypes.c_void_p,
    wintypes.DWORD,
]
_shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long


def show_in_folder(path: Path) -> None:
    """
    Opens the file's folder in File Explorer with the file selected; a
    window already on that folder is used. On any thread: COM is set up for
    the call, in a single-threaded apartment as the shell wants (it may
    wait a moment for Explorer, so not on the main thread).

    Raises:
        WallpaperError: the file isn't there, or Explorer refused.
    """
    started = _ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    try:
        item = _shell32.ILCreateFromPathW(str(path))
        if not item:
            raise WallpaperError(f"{path} isn't there")
        try:
            result = _shell32.SHOpenFolderAndSelectItems(item, 0, None, 0)
        finally:
            _shell32.ILFree(item)
        if result < 0:
            code = result & 0xFFFFFFFF
            why = ctypes.FormatError(code).strip()
            raise WallpaperError(f"Explorer can't show it: {why} (0x{code:08X})")
    finally:
        if started >= 0:  # S_OK or S_FALSE: either is undone once
            _ole32.CoUninitialize()
