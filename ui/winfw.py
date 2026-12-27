# -*- coding: utf-8 -*-
"""Win32 窗口小工具：无边框窗口进任务栏、显示器工作区、HWND 获取。"""

from __future__ import annotations

import ctypes

_TASKBAR_LIST = None
_TASKBAR_TABS = set()


def add_taskbar_tab(hwnd):
    """Explicitly add an overrideredirect window to the taskbar."""
    global _TASKBAR_LIST
    if not hwnd or hwnd in _TASKBAR_TABS:
        return
    try:
        from ctypes import wintypes, POINTER, byref

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong),
                        ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort),
                        ("Data4", ctypes.c_ubyte * 8)]

        def guid(s):
            g = GUID()
            ctypes.windll.ole32.CLSIDFromString(s, byref(g))
            return g

        clsid = guid("{56FDF344-FD6D-11d0-958A-006097C9A090}")
        iid = guid("{56FDF342-FD6D-11d0-958A-006097C9A090}")
        ctypes.windll.ole32.CoInitialize(None)
        if _TASKBAR_LIST is None:
            ptr = ctypes.c_void_p()
            hr = ctypes.windll.ole32.CoCreateInstance(
                byref(clsid), None, 1, byref(iid), byref(ptr))
            if hr != 0 or not ptr:
                return
            vt = ctypes.cast(ptr, POINTER(ctypes.c_void_p))[0]
            vt = ctypes.cast(vt, POINTER(ctypes.c_void_p))
            add = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                                     wintypes.HWND)(vt[4])
            init = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vt[3])
            init(ptr)
            _TASKBAR_LIST = (ptr, add)
        ptr, add = _TASKBAR_LIST
        if add(ptr, hwnd) == 0:
            _TASKBAR_TABS.add(hwnd)
    except Exception:
        pass


def hwnd_appwindow(root):
    """Try to give an overrideredirect window a taskbar button."""
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        GWL_EXSTYLE = -20
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = (style | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        ctypes.windll.user32.SetWindowPos(
            hwnd, 0, 0, 0, 0, 0,
            0x0002 | 0x0001 | 0x0004 | 0x0020)  # NOMOVE|NOSIZE|NOZORDER|FRAMECHANGED
        return hwnd
    except Exception:
        return None


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def monitor_work_area(hwnd=None):
    """Work area (excluding taskbar) and DPI of the monitor holding hwnd/cursor."""
    u = ctypes.windll.user32
    try:
        u.MonitorFromPoint.argtypes = [_POINT, ctypes.c_ulong]
        u.MonitorFromPoint.restype = ctypes.c_void_p
        u.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        u.MonitorFromWindow.restype = ctypes.c_void_p
        u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
    except Exception:
        pass
    if hwnd:
        mon = u.MonitorFromWindow(ctypes.c_void_p(hwnd), 2)
    else:
        pt = _POINT()
        u.GetCursorPos(ctypes.byref(pt))
        mon = u.MonitorFromPoint(pt, 2)
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if mon and u.GetMonitorInfoW(mon, ctypes.byref(mi)):
        work = mi.rcWork
    else:
        work = _RECT(0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1))
    dpi = 96
    try:
        dx, dy = ctypes.c_uint(), ctypes.c_uint()
        fn = ctypes.windll.shcore.GetDpiForMonitor
        fn.argtypes = [ctypes.c_void_p, ctypes.c_int,
                       ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
        fn(mon, 0, ctypes.byref(dx), ctypes.byref(dy))
        dpi = dx.value or 96
    except Exception:
        try:
            dpi = u.GetDpiForSystem()
        except Exception:
            pass
    return work, dpi


def hwnd_of(root):
    try:
        h = ctypes.windll.user32.GetParent(root.winfo_id())
        return h or root.winfo_id()
    except Exception:
        return 0
