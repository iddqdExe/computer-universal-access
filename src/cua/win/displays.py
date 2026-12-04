"""Monitors via EnumDisplayMonitors (global coordinates are physical pixels).

The process is Per-Monitor V2 aware, so a monitor's rectangle is in physical pixels and its
scale is 1.0. The Windows scale setting (150 %) only goes into the name, for the agent to read.
While the screen is locked no display is listed, as macOS lists none while it sleeps.
"""

from __future__ import annotations

from ctypes import byref, sizeof

from ..core.geometry import Display, Rect, assign_indexes
from . import api, integrity

MONITORINFOF_PRIMARY = 0x1
MDT_EFFECTIVE_DPI = 0
DEFAULT_DPI = 96  # 100 %
QDC_ONLY_ACTIVE_PATHS = 0x2
DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2
ERROR_SUCCESS, ERROR_INSUFFICIENT_BUFFER = 0, 122
# DISPLAYCONFIG_OUTPUT_TECHNOLOGY_INTERNAL, _DISPLAYPORT_EMBEDDED and _UDI_EMBEDDED: a laptop's
# or tablet's own panel
INTERNAL_OUTPUTS = frozenset({0x80000000, 11, 13})
_QUERY_ATTEMPTS = 3  # the layout may change between asking for the sizes and for the paths


def display_from(device: str, rect: tuple[int, int, int, int], primary: bool,
                 name: str | None, scale_percent: int) -> Display:
    """A Display (index 0: assign_indexes numbers them) from a monitor's GDI device name
    (\\\\.\\DISPLAY2), its rcMonitor as (left, top, right, bottom), its name if Windows
    knows one (monitor_name) and the Windows scale.

    A monitor without a name is a "Display" with no number: the agent would take one for the
    display's index, which counts from the primary display."""
    left, top, right, bottom = rect
    return Display(0, device, f"{name or 'Display'} ({scale_percent}%)",
                   Rect(left, top, right - left, bottom - top), 1.0, primary)


def monitor_name(friendly: str, output_technology: int) -> str | None:
    """A monitor's own name from its EDID (DELL U2720Q), else "Built-in display" for a laptop's
    panel; None if neither."""
    if friendly:
        return friendly
    return "Built-in display" if output_technology in INTERNAL_OUTPUTS else None


def list_displays() -> list[Display]:
    if integrity.desktop_locked(integrity.input_desktop_name()):
        return []
    names = _monitor_names()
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


def _monitor_names() -> dict[str, str]:
    """GDI device name (\\\\.\\DISPLAY1) -> the monitor's name (monitor_name); a monitor
    without one (an external one without EDID, a remote session) is left out."""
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
        if get(byref(source)) != ERROR_SUCCESS or get(byref(target)) != ERROR_SUCCESS:
            continue
        name = monitor_name(target.monitorFriendlyDeviceName, target.outputTechnology)
        if name:
            # a cloned source shows on several monitors: it takes the first one's name
            names.setdefault(source.viewGdiDeviceName, name)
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
