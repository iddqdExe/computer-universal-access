"""Monitors via EnumDisplayMonitors (global coordinates are physical pixels).

The process is Per-Monitor V2 aware, so a monitor's rectangle is in physical pixels and its
scale is 1.0. The Windows scale setting (150 %) only goes into the name, for the agent to read.
"""

from __future__ import annotations

import re
from ctypes import byref, sizeof

from ..core.geometry import Display, Rect, assign_indexes
from . import api

MONITORINFOF_PRIMARY = 0x1
MDT_EFFECTIVE_DPI = 0
DEFAULT_DPI = 96  # 100 %
QDC_ONLY_ACTIVE_PATHS = 0x2
DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2
ERROR_SUCCESS, ERROR_INSUFFICIENT_BUFFER = 0, 122
_QUERY_ATTEMPTS = 3  # the layout may change between asking for the sizes and for the paths


def display_from(device: str, rect: tuple[int, int, int, int], primary: bool,
                 friendly: str | None, scale_percent: int) -> Display:
    """A Display (index 0: assign_indexes numbers them) from a monitor's GDI device name
    (\\\\.\\DISPLAY2), its rcMonitor as (left, top, right, bottom), its own name if Windows
    knows it and the Windows scale."""
    left, top, right, bottom = rect
    number = re.search(r"(\d+)$", device)
    name = friendly or (f"Display {number.group(1)}" if number else device)
    return Display(0, device, f"{name} ({scale_percent}%)",
                   Rect(left, top, right - left, bottom - top), 1.0, primary)


def list_displays() -> list[Display]:
    names = _friendly_names()
    result = []
    for monitor in _monitors():
        info = api.MONITORINFOEXW(cbSize=sizeof(api.MONITORINFOEXW))
        dpi, dpi_y = api.UINT(), api.UINT()  # the same on both axes
        if not api.user32.GetMonitorInfoW(monitor, byref(info)):
            continue  # the monitor went away after it was listed
        if api.shcore.GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, byref(dpi), byref(dpi_y)):
            continue  # likewise (E_INVALIDARG)
        r = info.rcMonitor
        result.append(display_from(info.szDevice, (r.left, r.top, r.right, r.bottom),
                                   bool(info.dwFlags & MONITORINFOF_PRIMARY),
                                   names.get(info.szDevice), dpi.value * 100 // DEFAULT_DPI))
    return assign_indexes(result)


def _monitors() -> list[int]:
    found: list[int] = []

    def collect(monitor: int, dc: int, rect: object, data: int) -> int:
        found.append(monitor)
        return 1

    api.checked(api.user32.EnumDisplayMonitors, None, None, api.MONITORENUMPROC(collect), 0)
    return found


def _friendly_names() -> dict[str, str]:
    """GDI device name (\\\\.\\DISPLAY1) -> the monitor's own name (DELL U2720Q) from its EDID;
    a monitor Windows cannot name (no EDID, a remote session) is left out."""
    names: dict[str, str] = {}
    for path in _active_paths():
        source = api.DISPLAYCONFIG_SOURCE_DEVICE_NAME()
        source.header = api.DISPLAYCONFIG_DEVICE_INFO_HEADER(
            DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME, sizeof(source),
            path.sourceInfo.adapterId, path.sourceInfo.id)
        target = api.DISPLAYCONFIG_TARGET_DEVICE_NAME()
        target.header = api.DISPLAYCONFIG_DEVICE_INFO_HEADER(
            DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME, sizeof(target),
            path.targetInfo.adapterId, path.targetInfo.id)
        get = api.user32.DisplayConfigGetDeviceInfo
        if (get(byref(source)) == ERROR_SUCCESS and get(byref(target)) == ERROR_SUCCESS
                and target.monitorFriendlyDeviceName):
            # a cloned source shows on several monitors: it takes the first one's name
            names.setdefault(source.viewGdiDeviceName, target.monitorFriendlyDeviceName)
    return names


def _active_paths() -> list[api.DISPLAYCONFIG_PATH_INFO]:
    """The active paths from a source (a GDI device) to a target (a monitor); [] if Windows
    does not tell."""
    user32 = api.user32
    for _ in range(_QUERY_ATTEMPTS):
        path_count, mode_count = api.UINT(), api.UINT()
        if user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, byref(path_count),
                                              byref(mode_count)) != ERROR_SUCCESS:
            return []
        paths = (api.DISPLAYCONFIG_PATH_INFO * path_count.value)()
        modes = (api.DISPLAYCONFIG_MODE_INFO * mode_count.value)()
        status = user32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, byref(path_count), paths,
                                           byref(mode_count), modes, None)
        if status == ERROR_SUCCESS:
            return paths[:path_count.value]
        if status != ERROR_INSUFFICIENT_BUFFER:
            return []
    return []
