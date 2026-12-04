"""Win32 over ctypes: the DLLs, the structures and the function prototypes.

This is the only module that loads a DLL. Each DLL loads on first use (`api.user32`), with
its prototypes applied, so every cua.win module imports on any OS and its pure logic is unit
tested on a Mac; using a DLL off Windows raises BackendError. Tests fake a DLL with the
`fake_dll` fixture (tests/win/conftest.py), which sets it in vars(api): monkeypatch.setattr and
hasattr go through __getattr__ and so load the real DLL, or raise BackendError off Windows.

Types are fixed-width: on macOS ctypes.wintypes.DWORD is 8 bytes and c_long is 64-bit, while
on Windows both are 4. WCHAR is c_wchar, which is 2 bytes only on Windows.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from ctypes import POINTER, Structure, Union
from typing import Any, TypeVar

from ..core.backend import BackendError

BOOL = ctypes.c_int32
INT = ctypes.c_int32
UINT = ctypes.c_uint32
BYTE = ctypes.c_uint8
WORD = ctypes.c_uint16
DWORD = ctypes.c_uint32
LONG = ctypes.c_int32
HRESULT = LONG
ULONG = ctypes.c_uint32
ULONG_PTR = ctypes.c_size_t
LONG_PTR = ctypes.c_ssize_t
WPARAM = ULONG_PTR
LPARAM = LONG_PTR
LRESULT = LONG_PTR
ATOM = WORD
COLORREF = DWORD
WCHAR = ctypes.c_wchar
LPCWSTR = ctypes.c_wchar_p  # also takes a ctypes.create_unicode_buffer to be written to
LPVOID = ctypes.c_void_p
HANDLE = ctypes.c_void_p
HWND = HINSTANCE = HMODULE = HMENU = HICON = HCURSOR = HBRUSH = HDC = HGDIOBJ = HANDLE
HMONITOR = HBITMAP = HDESK = HANDLE

# stdcall callbacks; the same as CFUNCTYPE on x64 and ARM64, which lets this module import
# where WINFUNCTYPE does not exist
WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = WINFUNCTYPE(LRESULT, HWND, UINT, WPARAM, LPARAM)
WNDENUMPROC = WINFUNCTYPE(BOOL, HWND, LPARAM)
FILETIME = ctypes.c_uint64  # two DWORDs, the low one first: the same bytes


class POINT(Structure):
    _fields_ = [("x", LONG), ("y", LONG)]


class RECT(Structure):
    _fields_ = [("left", LONG), ("top", LONG), ("right", LONG), ("bottom", LONG)]


class SIZE(Structure):
    _fields_ = [("cx", LONG), ("cy", LONG)]


class GUID(Structure):
    _fields_ = [("Data1", DWORD), ("Data2", WORD), ("Data3", WORD), ("Data4", BYTE * 8)]


class MOUSEINPUT(Structure):
    _fields_ = [("dx", LONG), ("dy", LONG), ("mouseData", DWORD), ("dwFlags", DWORD),
                ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(Structure):
    _fields_ = [("wVk", WORD), ("wScan", WORD), ("dwFlags", DWORD), ("time", DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(Structure):
    _fields_ = [("uMsg", DWORD), ("wParamL", WORD), ("wParamH", WORD)]


class _INPUTUNION(Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", DWORD), ("u", _INPUTUNION)]


class MONITORINFOEXW(Structure):
    _fields_ = [("cbSize", DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", DWORD),
                ("szDevice", WCHAR * 32)]


MONITORENUMPROC = WINFUNCTYPE(BOOL, HMONITOR, HDC, POINTER(RECT), LPARAM)


class LUID(Structure):
    _fields_ = [("LowPart", DWORD), ("HighPart", LONG)]


class DISPLAYCONFIG_RATIONAL(Structure):
    _fields_ = [("Numerator", UINT), ("Denominator", UINT)]


class DISPLAYCONFIG_PATH_SOURCE_INFO(Structure):
    _fields_ = [("adapterId", LUID), ("id", UINT), ("modeInfoIdx", UINT), ("statusFlags", UINT)]


class DISPLAYCONFIG_PATH_TARGET_INFO(Structure):
    _fields_ = [("adapterId", LUID), ("id", UINT), ("modeInfoIdx", UINT),
                ("outputTechnology", UINT), ("rotation", UINT), ("scaling", UINT),
                ("refreshRate", DISPLAYCONFIG_RATIONAL), ("scanLineOrdering", UINT),
                ("targetAvailable", BOOL), ("statusFlags", UINT)]


class DISPLAYCONFIG_PATH_INFO(Structure):
    _fields_ = [("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
                ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO), ("flags", UINT)]


class DISPLAYCONFIG_MODE_INFO(Structure):
    # the union of a target, source or desktop image mode is never read: 48 raw bytes, aligned
    # to 8 as its 64-bit pixel rate is
    _fields_ = [("infoType", UINT), ("id", UINT), ("adapterId", LUID),
                ("mode", ctypes.c_uint64 * 6)]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(Structure):
    _fields_ = [("type", UINT), ("size", UINT), ("adapterId", LUID), ("id", UINT)]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("viewGdiDeviceName", WCHAR * 32)]


class DISPLAYCONFIG_TARGET_DEVICE_NAME(Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("flags", UINT),
                ("outputTechnology", UINT), ("edidManufactureId", WORD),
                ("edidProductCodeId", WORD), ("connectorInstance", UINT),
                ("monitorFriendlyDeviceName", WCHAR * 64), ("monitorDevicePath", WCHAR * 128)]


class SID_AND_ATTRIBUTES(Structure):
    _fields_ = [("Sid", LPVOID), ("Attributes", DWORD)]


class TOKEN_MANDATORY_LABEL(Structure):
    _fields_ = [("Label", SID_AND_ATTRIBUTES)]


class BITMAPINFOHEADER(Structure):
    _fields_ = [("biSize", DWORD), ("biWidth", LONG), ("biHeight", LONG), ("biPlanes", WORD),
                ("biBitCount", WORD), ("biCompression", DWORD), ("biSizeImage", DWORD),
                ("biXPelsPerMeter", LONG), ("biYPelsPerMeter", LONG), ("biClrUsed", DWORD),
                ("biClrImportant", DWORD)]


class CURSORINFO(Structure):
    _fields_ = [("cbSize", DWORD), ("flags", DWORD), ("hCursor", HCURSOR),
                ("ptScreenPos", POINT)]


class ICONINFO(Structure):
    _fields_ = [("fIcon", BOOL), ("xHotspot", DWORD), ("yHotspot", DWORD),
                ("hbmMask", HANDLE), ("hbmColor", HANDLE)]


class PROCESSENTRY32W(Structure):
    _fields_ = [("dwSize", DWORD), ("cntUsage", DWORD), ("th32ProcessID", DWORD),
                ("th32DefaultHeapID", ULONG_PTR), ("th32ModuleID", DWORD),
                ("cntThreads", DWORD), ("th32ParentProcessID", DWORD),
                ("pcPriClassBase", LONG), ("dwFlags", DWORD), ("szExeFile", WCHAR * 260)]


class SHELLEXECUTEINFOW(Structure):
    # the x64 (and ARM64) layout, naturally aligned: 112 bytes, hProcess at 104 (shellapi.h packs
    # it to 1 byte only for 32-bit Windows)
    _fields_ = [("cbSize", DWORD), ("fMask", ULONG), ("hwnd", HWND), ("lpVerb", LPCWSTR),
                ("lpFile", LPCWSTR), ("lpParameters", LPCWSTR), ("lpDirectory", LPCWSTR),
                ("nShow", INT), ("hInstApp", HINSTANCE), ("lpIDList", LPVOID),
                ("lpClass", LPCWSTR), ("hkeyClass", HANDLE), ("dwHotKey", DWORD),
                ("hIconOrMonitor", HANDLE), ("hProcess", HANDLE)]


class NOTIFYICONDATAW(Structure):
    # the x64 (and ARM64) layout, naturally aligned: 976 bytes (shellapi.h packs it to 1 byte
    # only for 32-bit Windows); uVersion shares its place with uTimeout
    _fields_ = [("cbSize", DWORD), ("hWnd", HWND), ("uID", UINT), ("uFlags", UINT),
                ("uCallbackMessage", UINT), ("hIcon", HICON), ("szTip", WCHAR * 128),
                ("dwState", DWORD), ("dwStateMask", DWORD), ("szInfo", WCHAR * 256),
                ("uVersion", UINT), ("szInfoTitle", WCHAR * 64), ("dwInfoFlags", DWORD),
                ("guidItem", GUID), ("hBalloonIcon", HICON)]


class BLENDFUNCTION(Structure):
    _fields_ = [("BlendOp", BYTE), ("BlendFlags", BYTE), ("SourceConstantAlpha", BYTE),
                ("AlphaFormat", BYTE)]


class MSG(Structure):
    _fields_ = [("hwnd", HWND), ("message", UINT), ("wParam", WPARAM), ("lParam", LPARAM),
                ("time", DWORD), ("pt", POINT), ("lPrivate", DWORD)]


class WNDCLASSEXW(Structure):
    _fields_ = [("cbSize", UINT), ("style", UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", INT), ("cbWndExtra", INT), ("hInstance", HINSTANCE),
                ("hIcon", HICON), ("hCursor", HCURSOR), ("hbrBackground", HBRUSH),
                ("lpszMenuName", LPCWSTR), ("lpszClassName", LPCWSTR), ("hIconSm", HICON)]


class _REASON_DETAILED(Structure):
    _fields_ = [("LocalizedReasonModule", HMODULE), ("LocalizedReasonId", ULONG),
                ("ReasonStringCount", ULONG), ("ReasonStrings", LPVOID)]


class _REASON_UNION(Union):
    _fields_ = [("Detailed", _REASON_DETAILED), ("SimpleReasonString", LPCWSTR)]


class REASON_CONTEXT(Structure):
    _fields_ = [("Version", ULONG), ("Flags", DWORD), ("Reason", _REASON_UNION)]


# DLL -> function -> (restype, *argtypes). A DLL listed here loads on first use of api.<dll>.
_PROTOTYPES: dict[str, dict[str, tuple[Any, ...]]] = {
    "user32": {
        "SetProcessDpiAwarenessContext": (BOOL, HANDLE),
        "GetThreadDpiAwarenessContext": (HANDLE,),
        "AreDpiAwarenessContextsEqual": (BOOL, HANDLE, HANDLE),
        "RegisterClassExW": (ATOM, POINTER(WNDCLASSEXW)),
        "UnregisterClassW": (BOOL, LPCWSTR, HINSTANCE),
        "CreateWindowExW": (HWND, DWORD, LPCWSTR, LPCWSTR, DWORD, INT, INT, INT, INT, HWND,
                            HMENU, HINSTANCE, LPVOID),
        "DestroyWindow": (BOOL, HWND),
        "DefWindowProcW": (LRESULT, HWND, UINT, WPARAM, LPARAM),
        "GetMessageW": (BOOL, POINTER(MSG), HWND, UINT, UINT),
        "TranslateMessage": (BOOL, POINTER(MSG)),
        "DispatchMessageW": (LRESULT, POINTER(MSG)),
        "PostMessageW": (BOOL, HWND, UINT, WPARAM, LPARAM),
        "SendMessageW": (LRESULT, HWND, UINT, WPARAM, LPARAM),
        "PostQuitMessage": (None, INT),
        "ShowWindow": (BOOL, HWND, INT),
        "ShowWindowAsync": (BOOL, HWND, INT),
        "IsHungAppWindow": (BOOL, HWND),
        "UpdateWindow": (BOOL, HWND),
        "SetForegroundWindow": (BOOL, HWND),
        "GetForegroundWindow": (HWND,),
        "GetShellWindow": (HWND,),
        "IsWindow": (BOOL, HWND),
        "IsWindowVisible": (BOOL, HWND),
        "IsIconic": (BOOL, HWND),
        "GetWindow": (HWND, HWND, UINT),
        "EnumWindows": (BOOL, WNDENUMPROC, LPARAM),
        "EnumChildWindows": (BOOL, HWND, WNDENUMPROC, LPARAM),
        "GetClassNameW": (INT, HWND, LPCWSTR, INT),
        "GetWindowLongW": (LONG, HWND, INT),
        "AttachThreadInput": (BOOL, DWORD, DWORD, BOOL),
        "FindWindowExW": (HWND, HWND, HWND, LPCWSTR, LPCWSTR),
        "GetWindowThreadProcessId": (DWORD, HWND, POINTER(DWORD)),
        "GetWindowRect": (BOOL, HWND, POINTER(RECT)),
        "GetClientRect": (BOOL, HWND, POINTER(RECT)),
        "ClientToScreen": (BOOL, HWND, POINTER(POINT)),
        "SetWindowPos": (BOOL, HWND, HWND, INT, INT, INT, INT, UINT),
        "SetWindowTextW": (BOOL, HWND, LPCWSTR),
        "GetWindowTextW": (INT, HWND, LPCWSTR, INT),
        "GetWindowTextLengthW": (INT, HWND),
        "MessageBoxW": (INT, HWND, LPCWSTR, LPCWSTR, UINT),
        "LoadCursorW": (HCURSOR, HINSTANCE, LPVOID),  # LPVOID: takes MAKEINTRESOURCE ids
        "GetSystemMetrics": (INT, INT),
        "SystemParametersInfoW": (BOOL, UINT, UINT, LPVOID, UINT),
        "GetAsyncKeyState": (ctypes.c_int16, INT),
        "SendInput": (UINT, UINT, POINTER(INPUT), INT),
        "GetCursorPos": (BOOL, POINTER(POINT)),
        "SetCursorPos": (BOOL, INT, INT),
        "WindowFromPoint": (HWND, POINT),
        "GetAncestor": (HWND, HWND, UINT),
        "GetDC": (HDC, HWND),
        "ReleaseDC": (INT, HWND, HDC),
        "EnumDisplayMonitors": (BOOL, HDC, POINTER(RECT), MONITORENUMPROC, LPARAM),
        "GetMonitorInfoW": (BOOL, HMONITOR, POINTER(MONITORINFOEXW)),
        "MonitorFromRect": (HMONITOR, POINTER(RECT), DWORD),
        "GetDisplayConfigBufferSizes": (LONG, UINT, POINTER(UINT), POINTER(UINT)),
        "QueryDisplayConfig": (LONG, UINT, POINTER(UINT), POINTER(DISPLAYCONFIG_PATH_INFO),
                               POINTER(UINT), POINTER(DISPLAYCONFIG_MODE_INFO), LPVOID),
        # LPVOID: a DISPLAYCONFIG_*_DEVICE_NAME, which starts with its header
        "DisplayConfigGetDeviceInfo": (LONG, LPVOID),
        "GetCursorInfo": (BOOL, POINTER(CURSORINFO)),
        "GetIconInfo": (BOOL, HICON, POINTER(ICONINFO)),
        "DrawIconEx": (BOOL, HDC, INT, INT, HICON, INT, INT, UINT, HBRUSH, UINT),
        "OpenInputDesktop": (HDESK, DWORD, BOOL, DWORD),
        "GetUserObjectInformationW": (BOOL, HANDLE, INT, LPVOID, DWORD, POINTER(DWORD)),
        "CloseDesktop": (BOOL, HDESK),
        "OpenClipboard": (BOOL, HWND),
        "CloseClipboard": (BOOL,),
        "EmptyClipboard": (BOOL,),
        "GetClipboardData": (HANDLE, UINT),
        "SetClipboardData": (HANDLE, UINT, HANDLE),
        "IsClipboardFormatAvailable": (BOOL, UINT),
        "WaitForInputIdle": (DWORD, HANDLE, DWORD),
        "RegisterHotKey": (BOOL, HWND, INT, UINT, UINT),
        "UnregisterHotKey": (BOOL, HWND, INT),
        "CreateIconIndirect": (HICON, POINTER(ICONINFO)),
        "DestroyIcon": (BOOL, HICON),
        "CreatePopupMenu": (HMENU,),
        "AppendMenuW": (BOOL, HMENU, UINT, ULONG_PTR, LPCWSTR),
        # with TPM_RETURNCMD it returns the chosen item's id, 0 for none
        "TrackPopupMenu": (BOOL, HMENU, UINT, INT, INT, INT, HWND, LPVOID),
        "DestroyMenu": (BOOL, HMENU),
        "RegisterWindowMessageW": (UINT, LPCWSTR),
        "ChangeWindowMessageFilterEx": (BOOL, HWND, UINT, DWORD, LPVOID),
        "UpdateLayeredWindow": (BOOL, HWND, HDC, POINTER(POINT), POINTER(SIZE), HDC,
                                POINTER(POINT), COLORREF, POINTER(BLENDFUNCTION), DWORD),
        "SetWindowDisplayAffinity": (BOOL, HWND, DWORD),
        "GetWindowDisplayAffinity": (BOOL, HWND, POINTER(DWORD)),
        "SetTimer": (ULONG_PTR, HWND, ULONG_PTR, UINT, LPVOID),
        "KillTimer": (BOOL, HWND, ULONG_PTR),
    },
    "gdi32": {
        "CreateSolidBrush": (HBRUSH, COLORREF),
        "GetStockObject": (HGDIOBJ, INT),
        "DeleteObject": (BOOL, HGDIOBJ),
        "GetPixel": (COLORREF, HDC, INT, INT),
        "CreateCompatibleDC": (HDC, HDC),
        "DeleteDC": (BOOL, HDC),
        # a BITMAPINFO without its colour table, which a 32 bpp BI_RGB bitmap does not have
        "CreateDIBSection": (HBITMAP, HDC, POINTER(BITMAPINFOHEADER), UINT, POINTER(LPVOID),
                             HANDLE, DWORD),
        "SelectObject": (HGDIOBJ, HDC, HGDIOBJ),
        "BitBlt": (BOOL, HDC, INT, INT, INT, INT, HDC, INT, INT, DWORD),
        "CreateBitmap": (HBITMAP, INT, INT, UINT, UINT, LPVOID),
        "GdiFlush": (BOOL,),
    },
    "kernel32": {
        "GetModuleHandleW": (HMODULE, LPCWSTR),
        "GetCurrentThreadId": (DWORD,),
        "OpenProcess": (HANDLE, DWORD, BOOL, DWORD),
        "CloseHandle": (BOOL, HANDLE),
        "GlobalAlloc": (HANDLE, UINT, ctypes.c_size_t),
        "GlobalLock": (LPVOID, HANDLE),
        "GlobalUnlock": (BOOL, HANDLE),
        "GlobalFree": (HANDLE, HANDLE),
        "GlobalSize": (ctypes.c_size_t, HANDLE),
        "PowerCreateRequest": (HANDLE, POINTER(REASON_CONTEXT)),
        "PowerSetRequest": (BOOL, HANDLE, INT),
        "PowerClearRequest": (BOOL, HANDLE, INT),
        "SetThreadExecutionState": (DWORD, DWORD),
        "GetProcessTimes": (BOOL, HANDLE, POINTER(FILETIME), POINTER(FILETIME),
                            POINTER(FILETIME), POINTER(FILETIME)),
        "QueryFullProcessImageNameW": (BOOL, HANDLE, DWORD, LPCWSTR, POINTER(DWORD)),
        "CreateToolhelp32Snapshot": (HANDLE, DWORD, DWORD),
        "Process32FirstW": (BOOL, HANDLE, POINTER(PROCESSENTRY32W)),
        "Process32NextW": (BOOL, HANDLE, POINTER(PROCESSENTRY32W)),
        # LPCWSTR: the buffer it writes the path to; LPVOID: where the file name starts (NULL)
        "SearchPathW": (DWORD, LPCWSTR, LPCWSTR, LPCWSTR, DWORD, LPCWSTR, LPVOID),
        "GetProcessId": (DWORD, HANDLE),
        "GetExitCodeProcess": (BOOL, HANDLE, POINTER(DWORD)),
    },
    "shell32": {
        "ShellExecuteExW": (BOOL, POINTER(SHELLEXECUTEINFOW)),
        "Shell_NotifyIconW": (BOOL, DWORD, POINTER(NOTIFYICONDATAW)),
    },
    "dwmapi": {
        "DwmSetWindowAttribute": (HRESULT, HWND, DWORD, LPVOID, DWORD),
        "DwmGetWindowAttribute": (HRESULT, HWND, DWORD, LPVOID, DWORD),
        "DwmFlush": (HRESULT,),
    },
    "shcore": {
        "GetDpiForMonitor": (HRESULT, HMONITOR, INT, POINTER(UINT), POINTER(UINT)),
    },
    "advapi32": {
        "OpenProcessToken": (BOOL, HANDLE, DWORD, POINTER(HANDLE)),
        # LPVOID: the structure the information class asks for (a TOKEN_MANDATORY_LABEL)
        "GetTokenInformation": (BOOL, HANDLE, INT, LPVOID, DWORD, POINTER(DWORD)),
        "GetSidSubAuthorityCount": (POINTER(BYTE), LPVOID),
        "GetSidSubAuthority": (POINTER(DWORD), LPVOID, DWORD),
    },
    "version": {
        "GetFileVersionInfoSizeW": (DWORD, LPCWSTR, POINTER(DWORD)),
        "GetFileVersionInfoW": (BOOL, LPCWSTR, DWORD, DWORD, LPVOID),
        "VerQueryValueW": (BOOL, LPVOID, LPCWSTR, POINTER(LPVOID), POINTER(UINT)),
    },
    "ole32": {
        "CoInitializeEx": (HRESULT, LPVOID, DWORD),
        "CoIncrementMTAUsage": (HRESULT, POINTER(HANDLE)),  # its cookie is a handle
        "CoUninitialize": (None,),
    },
}


def __getattr__(name: str) -> Any:
    if name not in _PROTOTYPES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    if sys.platform != "win32":
        raise BackendError("The Windows API is only available on Windows.")
    dll = ctypes.WinDLL(name, use_last_error=True)
    for function, (restype, *argtypes) in _PROTOTYPES[name].items():
        f = getattr(dll, function)
        f.restype, f.argtypes = restype, argtypes
    globals()[name] = dll  # later lookups find it without __getattr__
    return dll


T = TypeVar("T")


def check(ok: T, what: str) -> T:
    """Pass a call's result through; if it is falsy (the call failed), raise BackendError
    naming the call and the Windows error it set."""
    if ok:
        return ok
    raise error(what)


def checked(function: Callable[..., T], *args: Any) -> T:
    """function(*args) through check, the Windows error cleared first: a call that fails
    without setting one (most of GDI) is not reported with an earlier call's error."""
    ctypes.set_last_error(0)
    return check(function(*args), function.__name__)


def error(what: str, code: int | None = None) -> BackendError:
    """BackendError naming a call that failed and the Windows error it set: code, else the error
    of this thread's last call (a call made on another thread passes the error it read there)."""
    if code is None:
        code = ctypes.get_last_error()
    if not code:
        return BackendError(f"{what} failed")
    return BackendError(f"{what} failed: {ctypes.FormatError(code).strip()} (error {code})")
